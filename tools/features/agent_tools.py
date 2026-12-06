"""Orchestrator tools for Mission Control features: find, read, create, and record what the team agreed.

record_feature_decision is a Haiku worker: it reads the thread and extracts one testable requirement.
"""
from core import config, observe
from main_agent.context import S, Run, obj, prompt, snippet
from tools.gitea import client as gitea

TOOLS = [
    {"name": "find_feature", "description": "Find the Mission Control feature this conversation is about, by name, "
     "PR, or thread. Also returns the names of all known features.",
     "input_schema": obj({"text": S, "pr": {"type": "string", "description": "owner/repo#n, or empty"}})},
    {"name": "get_feature", "description": "Everything known about a feature: agreed requirements "
     "(versioned), linked PRs with live status and latest review, tickets, docs, recent activity, card link.",
     "input_schema": obj({"feature_id": S})},
    {"name": "create_feature", "description": "Start tracking a feature or product request in Mission Control "
     "(creates its card) and link this thread plus an optional repo and PR. `area` groups cards: use an existing area "
     "from the list you were given if one fits (e.g. 'Payments & billing', 'Customer data', 'Identity & access', "
     "'Platform & APIs'), else a short new one.",
     "input_schema": obj({"name": S, "summary": S, "area": S, "repo": S, "pr": S}, ["name", "area"])},
    {"name": "record_feature_decision", "description": "Read this thread, extract what the team agreed as one "
     "testable requirement, and add it as the feature's next definition version. Returns the requirement, or a "
     "question if nothing was clearly agreed.", "input_schema": obj({"feature_id": S})},
]

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["decided", "unresolved"]},
        "requirement": {"type": "string", "description": "One testable sentence; empty if unresolved."},
        "source_post_id": {"type": "string", "description": "Exact id of the post stating the agreement."},
        "supersedes_id": {"type": "integer", "description": "Id of the requirement this replaces, or 0."},
        "question": {"type": "string", "description": "If unresolved: one focused question."},
    },
    "required": ["status", "requirement", "source_post_id", "supersedes_id", "question"],
}


async def find_feature(run: Run, text="", pr=""):
    repo, _, n = (pr or "").partition("#")
    r = await run.tools.call("find_feature", text=text, pr_repo=repo, pr_number=int(n or 0),
                             thread_root_id=run.msg.thread_root)
    if r["feature"]:
        observe.note(feature_id=r["feature"]["id"])
    return r


async def get_feature(run: Run, feature_id):
    observe.note(feature_id=feature_id)
    return await run.tools.call("get_feature", feature_id=feature_id)


async def create_feature(run: Run, name, summary="", area="", repo="", pr=""):
    msg = run.msg
    r = await run.tools.call("create_feature", name=name, summary=summary, actor=msg.user, source_url=msg.link(),
                             area=area)
    fid = r["feature"]["id"]
    observe.note(feature_id=fid)
    refs = gitea.find_pr_refs(pr) if pr else []
    repo = repo or (refs[0][0] if refs else "")
    if repo:
        await run.tools.call("link_feature_source", feature_id=fid, kind="repo", native_id=repo,
                             url=f"{config.GITEA_URL}/{repo}", title=repo)
    for repo_name, n in refs:
        p = gitea.get_pr(repo_name, n)
        await run.tools.call("link_feature_source", feature_id=fid, kind="pr", native_id=f"{repo_name}#{n}",
                             url=gitea.pr_url(repo_name, n), title=p.get("title", ""))
    await run.tools.call("link_feature_source", feature_id=fid, kind="thread", native_id=msg.thread_root,
                         url=msg.link(), title=snippet(msg.thread[0]["text"] if msg.thread else msg.text))
    return {"feature": r["feature"], "created": r["created"], "card_url": r["card_url"]}


async def record_feature_decision(run: Run, feature_id):
    msg = run.msg
    ctx = await run.tools.call("get_feature", feature_id=feature_id)
    observe.note(feature_id=feature_id)
    feature = ctx["feature"]
    thread = "\n".join(f"[{p['id']}] @{p['user']}: {p['text']}" for p in msg.thread[-30:])
    current = "\n".join(f"- id {c['id']} (v{c['version']}): {c['text']}" for c in ctx["criteria"]) or "- none"
    out = await run.llm.structured(
        config.MODEL_FAST, prompt(__file__, "record-decision"),
        f"Feature: {feature['name']} (definition v{ctx['version']})\nActive requirements:\n{current}\n\n"
        f"Thread (oldest first):\n{thread}", "decision", DECISION_SCHEMA, max_tokens=600)
    if out.get("status") != "decided" or not out.get("requirement", "").strip():
        return {"recorded": False, "question": out.get("question") or "What exactly did the team agree on?"}
    by_id = {p["id"]: p for p in msg.thread}
    src = by_id.get(out.get("source_post_id")) or by_id.get(msg.thread_root) or {"id": msg.post_id, "user": msg.user}
    r = await run.tools.call("save_feature_requirement", feature_id=feature_id, requirement=out["requirement"],
                             expected_version=ctx["version"], source_url=msg.link(src["id"]),
                             author=src["user"], supersedes_id=int(out.get("supersedes_id") or 0))
    await run.tools.call("link_feature_source", feature_id=feature_id, kind="thread", native_id=msg.thread_root,
                         url=msg.link(), title=snippet(msg.thread[0]["text"] if msg.thread else msg.text))
    latest = {f"{rv['repo']}#{rv['pr_number']}": rv for rv in ctx.get("latest_reviews", [])}
    stale = [k for k, rv in latest.items() if rv["definition_version"] < r["version"]]
    return {"recorded": True, "version": r["version"], "requirement": out["requirement"],
            "reviews_now_out_of_date": stale, "card_url": r["card_url"]}
