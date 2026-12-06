"""Haiku workers for code: review a PR (general or against a feature's requirements), double-check claimed
problems, and write a change. Prompts are in prompts/."""
import hashlib
import logging

from core import config, observe
from core.llm import ModelNotConfigured
from main_agent.context import Run, prompt

log = logging.getLogger("gitea.workers")
VERDICTS = {"supported", "conflicts", "insufficient_evidence"}


async def review(run: Run, repo, num, feature_id=""):
    msg = run.msg
    if not feature_id:
        f = (await run.tools.call("find_feature", text="", pr_repo=repo, pr_number=num, thread_root_id=""))["feature"]
        feature_id = f["id"] if f else ""
    d = await run.tools.call("get_pull_request_diff", repo=repo, number=num)
    pr = d["pr"]
    merge = {"merges_cleanly": pr.get("mergeable") is not False, "base_branch": pr.get("base_branch"),
             "head_branch": pr.get("head_branch"), "author": pr.get("author")}
    if feature_id:
        ctx = await run.tools.call("get_feature", feature_id=feature_id)
        observe.note(feature_id=feature_id)
        if ctx["criteria"]:
            rv = await review_against_requirements(run, ctx["feature"], ctx, repo, num, requested_by=msg.user,
                                                   thread_url=msg.link())
            return {**merge, "kind": f"checked against the feature's requirements (v{ctx['version']})",
                    "summary": rv["summary"], "verdict": rv["verdict"], "stale": rv["stale"],
                    "problems": [f"{f['criterion']}: {f['explanation']}" for f in rv["findings"]
                                 if f["verdict"] == "conflicts"],
                    "unclear": [f["criterion"] for f in rv["findings"] if f["verdict"] == "insufficient_evidence"],
                    "notes": rv.get("notes"), "card_url": rv["card_url"]}
    user = (f"PR {repo}#{num}: {pr['title']}\nDescription:\n{pr['body']}\n\n"
            f"Diff{' (TRUNCATED)' if d['truncated'] else ''}:\n```diff\n{d['diff']}\n```\n\n"
            + "".join(f"Full file at the PR head, {p}:\n```\n{b}\n```\n\n" for p, b in d["head_files"].items()))
    out = await run.llm.structured(config.MODEL_FAST, prompt(__file__, "review-code"), user, "code_review",
                                   CODE_REVIEW_SCHEMA, max_tokens=1500)
    problems = [f"{p['path']}: {p['problem']}" for p in out["problems"]]
    rejected = await verify_claims(run.llm, user, problems)
    problems = [p for i, p in enumerate(problems) if i not in rejected]
    return {**merge, "kind": "general code review (no agreed requirements to check against)",
            "summary": out["summary"] if problems else "Nothing wrong found in the change.",
            "problems": problems}


async def verify_claims(llm, evidence, claims):
    """Second pass: a separate call tries to refute each claimed problem. Returns the indexes it rejects."""
    if not claims:
        return set()
    listed = "\n".join(f"{i}. {c}" for i, c in enumerate(claims))
    try:
        out = await llm.structured(config.MODEL_FAST, prompt(__file__, "verify-finding"),
                                   f"{evidence}\n\nClaimed problems:\n{listed}", "verify", VERIFY_SCHEMA, max_tokens=800)
    except ModelNotConfigured:
        raise
    except Exception as e:  # noqa: BLE001 - an unchecked finding is kept, not lost
        log.info("verification failed: %s", e)
        return set()
    return {i for i in out.get("rejected", []) if isinstance(i, int) and 0 <= i < len(claims)}


async def review_against_requirements(run: Run, feature, ctx, repo, num, requested_by="", thread_url=""):
    d = await run.tools.call("get_pull_request_diff", repo=repo, number=num)
    await run.tools.call("link_feature_source", feature_id=feature["id"], kind="pr", native_id=f"{repo}#{num}",
                         url=d["pr"]["url"], title=d["pr"]["title"])
    criteria = "\n".join(f"- id {c['id']} (v{c['version']}): {c['text']}" for c in ctx["criteria"])
    docs = "\n\n".join(f"### {x['title']} (role: {x['role']})\n{x['text'][:1500]}" for x in ctx["docs"]) or "none"
    user = (f"Feature: {feature['name']} — definition v{ctx['version']}\nActive requirements:\n{criteria}\n\n"
            f"Documents:\n{docs}\n\nPR {repo}#{num}: {d['pr']['title']}\nDescription:\n{d['pr']['body']}\n\n"
            f"Diff{' (TRUNCATED)' if d['truncated'] else ''}:\n```diff\n{d['diff']}\n```\n\n"
            + "".join(f"Full file at the PR head, {pth}:\n```\n{body}\n```\n\n"
                      for pth, body in d.get("head_files", {}).items()))
    out = await run.llm.structured(config.MODEL_FAST, prompt(__file__, "review-pr"), user, "review", REVIEW_SCHEMA,
                                   max_tokens=2000)
    findings, notes = check_findings(out, ctx["criteria"], d["paths"], d["truncated"])
    conflicts = [f for f in findings if f["verdict"] == "conflicts"]
    rejected = await verify_claims(run.llm, user, [f"{f['criterion']}: {f['explanation']}" for f in conflicts])
    for i in rejected:
        conflicts[i]["verdict"] = "insufficient_evidence"
        conflicts[i]["explanation"] += " (A second check could not confirm this, so it is not reported as a conflict.)"
    r = await run.tools.call("save_pull_request_review", feature_id=feature["id"], repo=repo, pr_number=num,
                             commit_sha=d["pr"]["head_sha"], definition_version=ctx["version"],
                             verdict=overall(findings), summary=out.get("summary", ""), findings=findings, notes=notes,
                             requested_by=requested_by, thread_url=thread_url)
    return {**r["review"], "stale": r["stale"], "card_url": r["card_url"]}


async def write_change(run: Run, repo, base_branch, task, paths):
    files = (await run.tools.call("read_repo_files", repo=repo, ref=base_branch, paths=paths[:5]))["files"]
    user = (f"Repository {repo}, branch {base_branch}.\n\nTask:\n{task}\n\n"
            + "".join(f"File {f['path']}" + (f":\n```\n{f['content']}\n```\n\n" if f["exists"]
                                             else " (does not exist yet)\n\n") for f in files))
    out = await run.llm.structured(config.MODEL_FAST, prompt(__file__, "write-change"), user, "change", FIX_SCHEMA,
                                   max_tokens=6000)
    if out.get("status") != "fixed":
        return {"done": False, "reason": out.get("explanation", "no reason given")}
    before = {f["path"]: f["content"] for f in files}
    changes = [c for c in out.get("files", []) if c.get("content", "").strip() and c["content"] != before.get(c["path"])]
    if not changes:
        return {"done": False, "reason": "the change didn't alter any file"}
    seed = f"{run.msg.post_id}:{len(run.changes)}"
    change_id = f"change-{hashlib.sha1(seed.encode()).hexdigest()[:8]}"
    run.changes[change_id] = {"repo": repo, "base_branch": base_branch, "files": changes,
                              "title": out["title"], "description": out["description"]}
    return {"done": True, "change_id": change_id, "explanation": out["explanation"],
            "limitations": out.get("limitations", ""), "files": [c["path"] for c in changes]}


def check_findings(out, criteria, paths, truncated):
    """Keep one finding per active criterion; downgrade claims without evidence in the diff."""
    by_id = {}
    for f in out.get("findings", []):
        try:
            cid = int(f.get("criterion_id"))
        except (TypeError, ValueError):
            continue
        if cid in {c["id"] for c in criteria} and cid not in by_id:
            by_id[cid] = f
    findings, notes = [], [out.get("notes", "").strip()]
    for c in criteria:
        f = by_id.get(c["id"])
        if not f:
            findings.append({"criterion_id": c["id"], "criterion": c["text"], "version": c["version"],
                             "verdict": "insufficient_evidence", "explanation": "The model gave no finding.",
                             "evidence": []})
            continue
        evidence = [e for e in f.get("evidence", []) if e.get("path") in paths]
        verdict = f.get("verdict") if f.get("verdict") in VERDICTS else "insufficient_evidence"
        explanation = f.get("explanation", "")
        if verdict == "supported" and not evidence:
            verdict = "insufficient_evidence"
            explanation += " (No diff evidence cited, so this is not verified.)"
        findings.append({"criterion_id": c["id"], "criterion": c["text"], "version": c["version"],
                         "verdict": verdict, "explanation": explanation, "evidence": evidence})
    if truncated:
        notes.append("The diff was truncated; parts of the change were not reviewed.")
    return findings, " ".join(n for n in notes if n)


def overall(findings):
    verdicts = {f["verdict"] for f in findings}
    for v in ("conflicts", "insufficient_evidence"):
        if v in verdicts:
            return v
    return "supported"


REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "findings": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "criterion_id": {"type": "integer"},
                "verdict": {"type": "string", "enum": ["supported", "conflicts", "insufficient_evidence"]},
                "explanation": {"type": "string"},
                "evidence": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "hunk": {"type": "string"}},
                    "required": ["path", "hunk"]}},
            },
            "required": ["criterion_id", "verdict", "explanation", "evidence"]}},
        "notes": {"type": "string"},
    },
    "required": ["summary", "findings", "notes"],
}

CODE_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One or two plain sentences, like a colleague in chat."},
        "problems": {"type": "array", "items": {
            "type": "object", "properties": {"path": {"type": "string"}, "problem": {"type": "string"}},
            "required": ["path", "problem"]}},
    },
    "required": ["summary", "problems"],
}

FIX_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["fixed", "cannot_fix"]},
        "explanation": {"type": "string"},
        "title": {"type": "string"},
        "description": {"type": "string"},
        "limitations": {"type": "string", "description": "Requirements this change does not cover, or empty."},
        "files": {"type": "array", "items": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}},
    },
    "required": ["status", "explanation", "title", "description", "limitations", "files"],
}

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {"rejected": {"type": "array", "items": {"type": "integer"},
                                "description": "Numbers of claimed problems that the code does not support."}},
    "required": ["rejected"],
}
