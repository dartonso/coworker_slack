"""MCP tools for critical actions: ask a person to approve, then carry out exactly once after they do.

Approval kinds (stored with each approval, so never rename them): merge_pr, push_to_pr.
"""
from core import config, store
from core.http import SourceUnavailable
from tools.gitea import client as gitea
from tools.registry import mcp_tool

KINDS = {"merge_pr": "Merge", "push_to_pr": "Push to"}


@mcp_tool
def request_approval(kind: str, repo: str, number: int, requested_by: str, channel_id: str, root_id: str, team: str,
                     files: list[dict] | None = None, message: str = "") -> dict:
    """Ask a person to sign in and approve a critical action. Nothing happens until it is approved.

    kind: merge_pr, or push_to_pr (commit files onto the PR's existing branch). Returns the approval link.
    """
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    pr = gitea.get_pr(repo, number)
    if pr.get("unavailable"):
        raise RuntimeError(f"Gitea unavailable: {pr.get('error')}")
    if pr["state"] != "open":
        raise ValueError(f"{repo}#{number} is {pr['state']}")
    payload = {"repo": repo, "number": number, "pr_title": pr["title"], "head_branch": pr["head_branch"],
               "base_branch": pr.get("base_branch"), "author": pr["author"], "head_sha": pr["head_sha"],
               "mergeable": pr.get("mergeable"), "message": message}
    if kind == "push_to_pr":
        gitea.check_change_files(files or [], require_content=False)
        if any(not f["content"].strip() for f in files):
            raise ValueError("a file in the change is empty")
        payload["files"] = [{"path": f["path"], "content": f["content"]} for f in files]
    title = f"{KINDS[kind]} {repo}#{number}: {pr['title']}"
    a = store.create_approval(kind, title, pr["url"], payload, requested_by, channel_id, root_id, team)
    return {"approval_id": a["id"], "approval_url": f"{config.APP_URL}/approve/{a['id']}", "title": title}


@mcp_tool
def execute_approval(approval_id: str) -> dict:
    """Carry out an approved critical action exactly once. Refuses anything that is not in the approved state."""
    a = store.get_approval(approval_id)
    if not a:
        raise ValueError("no such approval")
    if a["state"] != "approved":
        raise ValueError(f"approval is {a['state']}, not approved")
    p = a["payload"]
    try:
        pr = gitea.get_pr(p["repo"], p["number"])
        if pr.get("head_sha") and pr["head_sha"] != p["head_sha"]:
            raise ValueError("the PR changed after approval was requested; ask again")
        note = f"Approved by @{a['decided_by']} (requested by @{a['requested_by']}) via @coworker."
        if a["kind"] == "merge_pr":
            gitea.merge_pr(p["repo"], p["number"], note)
            result = f"merged {p['repo']}#{p['number']} into {p['base_branch']}"
        else:
            files = [{**f, "sha": (gitea.get_file(p["repo"], f["path"], p["head_branch"]) or {}).get("sha")}
                     for f in p["files"]]
            gitea.commit_to_branch(p["repo"], p["head_branch"], files, f"{p['message'] or 'Update'}\n\n{note}")
            result = f"pushed {len(files)} file(s) to {p['head_branch']} ({p['repo']}#{p['number']})"
    except (ValueError, SourceUnavailable) as e:
        store.decide_approval(approval_id, "failed", a["decided_by"], str(e)[:300])
        raise
    store.decide_approval(approval_id, "executed", a["decided_by"], result)
    f = store.find_feature_by_source("pr", f"{p['repo']}#{p['number']}")
    if f:
        store.add_activity(f["id"], f"{result[0].upper()}{result[1:]} (approved by @{a['decided_by']})",
                           gitea.pr_url(p["repo"], p["number"]), a["decided_by"])
    return {"result": result, "url": gitea.pr_url(p["repo"], p["number"])}
