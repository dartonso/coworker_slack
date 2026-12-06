"""MCP tools over Gitea: read PRs and repos, open PRs on new coworker/ branches, push to the coworker's own PRs."""
import hashlib
import re

from core import store
from core.config import card_url
from core.http import SourceUnavailable
from tools.gitea import client as gitea
from tools.gitea.client import MAX_CHANGE_FILES, MAX_FILE
from tools.registry import mcp_tool


def _live_pr(repo, number):
    pr = gitea.get_pr(repo, number)
    if pr.get("unavailable"):
        raise RuntimeError(f"Gitea unavailable: {pr.get('error')}")
    return pr


@mcp_tool
def get_pull_request_diff(repo: str, number: int, max_bytes: int = 20000) -> dict:
    """PR metadata, head commit SHA and unified diff (truncated to max_bytes, flagged)."""
    pr = _live_pr(repo, number)
    diff, truncated = gitea.get_pr_diff(repo, number, max_bytes)
    paths = gitea.diff_paths(diff)
    head_files = {}
    for path in paths[:3]:
        try:
            f = gitea.get_file(repo, path, pr["head_sha"])
        except SourceUnavailable:
            f = None
        if f:
            head_files[path] = f["content"][:8000]
    return {"pr": pr, "diff": diff, "truncated": truncated, "paths": paths, "head_files": head_files}


@mcp_tool
def read_pull_request_files(repo: str, number: int, paths: list[str]) -> dict:
    """Contents (at the PR's head commit) of up to 3 files that the PR touches."""
    pr = _live_pr(repo, number)
    allowed = set(gitea.diff_paths(gitea.get_pr_diff(repo, number)[0]))
    files = []
    for path in paths[:3]:
        if path not in allowed:
            raise ValueError(f"{path} is not part of {repo}#{number}")
        f = gitea.get_file(repo, path, pr["head_sha"])
        files.append({"path": path, "content": f["content"][:MAX_FILE] if f else "", "sha": f["sha"] if f else None,
                      "exists": bool(f)})
    return {"pr": pr, "files": files}


@mcp_tool
def list_repos() -> dict:
    """Repositories in Gitea, with descriptions."""
    return {"repos": gitea.list_repos()}


@mcp_tool
def list_repo_files(repo: str, ref: str = "") -> dict:
    """The default branch and file paths of a repository (at ref, or the default branch)."""
    info = gitea.get_repo(repo)
    branch = ref or info["default_branch"]
    return {"repo": repo, "default_branch": info["default_branch"], "ref": branch,
            "paths": gitea.repo_tree(repo, branch)[:400]}


@mcp_tool
def read_repo_files(repo: str, ref: str, paths: list[str]) -> dict:
    """Contents of up to 5 files at a branch or commit. Missing files come back with exists=false."""
    files = []
    for path in paths[:MAX_CHANGE_FILES]:
        f = gitea.get_file(repo, path, ref)
        files.append({"path": path, "content": f["content"][:MAX_FILE] if f else "", "exists": bool(f)})
    return {"files": files}


@mcp_tool
def open_pull_request(action_key: str, repo: str, base_branch: str, files: list[dict], title: str, body: str,
                      actor: str = "", feature_id: str = "") -> dict:
    """Commit files to a new coworker/ branch cut from base_branch and open a PR into base_branch.

    Never pushes to an existing branch. files: [{path, content}], 1 to 5 files. Idempotent per action_key.
    If feature_id is given, the PR is linked to that feature's card.
    """
    action = store.get_action(action_key)
    if action and action["state"] == "done":
        n = int(action["external_id"])
        return {"number": n, "url": gitea.pr_url(repo, n), "created": False,
                "card_url": card_url(feature_id) if feature_id else ""}
    gitea.check_change_files(files)
    if not store.get_action(action_key):
        store.put_action(action_key, "change", "creating", feature_id or None, requested_by=actor or None)
    branch = f"coworker/{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:40]}-" \
             f"{hashlib.sha1(action_key.encode()).hexdigest()[:6]}"
    existing = gitea.find_pr_by_head(repo, branch)
    if existing:
        return _finish_pr(action_key, feature_id, repo, existing, title, actor, created=False)
    store.update_action(action_key, state="creating")
    try:
        message = f"{title}\n\nDrafted by @coworker, requested by @{actor or 'unknown'}."
        commit = [{"path": f["path"], "content": f["content"],
                   "sha": (gitea.get_file(repo, f["path"], base_branch) or {}).get("sha")} for f in files]
        try:
            gitea.commit_files(repo, base_branch, branch, commit, message)
        except SourceUnavailable as e:
            if "already exist" not in str(e).lower():
                raise
        number = gitea.create_pr(repo, branch, base_branch, title, body)
    except SourceUnavailable as e:
        state = "pending_reconciliation" if "timed out" in str(e).lower() else "failed"
        store.update_action(action_key, state=state, result=str(e)[:300])
        raise
    return _finish_pr(action_key, feature_id, repo, number, title, actor, created=True)


def _finish_pr(action_key, feature_id, repo, number, title, actor, created):
    store.update_action(action_key, state="done", external_id=str(number), result="created")
    if feature_id:
        store.link_source(feature_id, "pr", f"{repo}#{number}", gitea.pr_url(repo, number), title, "context")
        store.add_activity(feature_id, f"{repo}#{number} opened by the coworker: {title}",
                           gitea.pr_url(repo, number), actor or None)
    return {"number": number, "url": gitea.pr_url(repo, number), "created": created,
            "card_url": card_url(feature_id) if feature_id else ""}


@mcp_tool
def push_to_own_pull_request(repo: str, number: int, files: list[dict], message: str) -> dict:
    """Commit files onto a PR the coworker opened itself (branch coworker/...). Anyone else's branch needs approval."""
    pr = _live_pr(repo, number)
    if not pr["head_branch"].startswith("coworker/"):
        raise ValueError(f"{repo}#{number} is on {pr['author']}'s branch; pushing there needs approval")
    gitea.check_change_files(files, require_content=False)
    commit = [{**f, "sha": (gitea.get_file(repo, f["path"], pr["head_branch"]) or {}).get("sha")} for f in files]
    gitea.commit_to_branch(repo, pr["head_branch"], commit, message)
    return {"pushed": [f["path"] for f in files], "url": pr["url"]}
