"""Orchestrator tools for code: read repos and PRs, review, write a change, open / push / merge PRs.

Host rules enforced here: a new PR always goes on a new coworker/ branch; pushing to anyone else's branch and
merging return an approval link instead of acting (tools/approvals).
"""
from main_agent.context import I, REPO, S, Run, obj
from tools.approvals.agent_tools import ask_for_approval
from tools.gitea import workers

TOOLS = [
    {"name": "list_repos", "description": "Repositories in Gitea with descriptions.", "input_schema": obj({})},
    {"name": "list_repo_files", "description": "Default branch and file paths of a repo (optionally at a branch).",
     "input_schema": obj({"repo": REPO, "ref": S}, ["repo"])},
    {"name": "read_repo_files", "description": "Read up to 5 files at a branch or commit.",
     "input_schema": obj({"repo": REPO, "ref": S, "paths": {"type": "array", "items": S}})},
    {"name": "get_pull_request", "description": "A pull request's metadata: title, description, author, state, head "
     "and base branch, whether it merges cleanly, approvals, files changed.",
     "input_schema": obj({"repo": REPO, "number": I})},
    {"name": "review_pull_request", "description": "Review a pull request (a worker reads the whole diff). If the PR "
     "belongs to a feature with agreed requirements, it is checked against them and saved on the card; otherwise it "
     "gets a general code review. Returns a summary and the problems found.",
     "input_schema": obj({"repo": REPO, "number": I, "feature_id": S}, ["repo", "number"])},
    {"name": "write_code_change", "description": "A worker writes a code change: give it the task (what to fix or "
     "build, with the facts from the thread), the repo, the branch to start from, and up to 5 file paths it should "
     "read and may change (new files allowed, e.g. tests). Returns a change_id and what it did. Nothing is pushed yet.",
     "input_schema": obj({"repo": REPO, "base_branch": S, "task": S, "paths": {"type": "array", "items": S}})},
    {"name": "open_pull_request", "description": "Open a pull request from a change made with write_code_change. It "
     "goes on a new coworker/ branch into the change's base branch; nobody's existing branch is touched.",
     "input_schema": obj({"change_id": S, "feature_id": S}, ["change_id"])},
    {"name": "push_to_pull_request", "description": "Push a change made with write_code_change onto an existing PR's "
     "branch. On the coworker's own PRs (coworker/ branches) it is pushed right away. On anyone else's branch it is "
     "critical: it returns an approval link instead, and nothing changes until someone signs in and approves.",
     "input_schema": obj({"repo": REPO, "number": I, "change_id": S})},
    {"name": "merge_pull_request", "description": "Merge a pull request. Always critical: returns an approval link; "
     "the merge only happens after someone signs in and approves. Mention merge conflicts or failed reviews first.",
     "input_schema": obj({"repo": REPO, "number": I})},
]


async def list_repos(run: Run):
    return await run.tools.call("list_repos")


async def list_repo_files(run: Run, repo, ref=""):
    return await run.tools.call("list_repo_files", repo=repo, ref=ref)


async def read_repo_files(run: Run, repo, ref, paths):
    return await run.tools.call("read_repo_files", repo=repo, ref=ref, paths=paths)


async def get_pull_request(run: Run, repo, number):
    d = await run.tools.call("get_pull_request_diff", repo=repo, number=int(number), max_bytes=2000)
    return {**d["pr"], "files": d["paths"]}


async def review_pull_request(run: Run, repo, number, feature_id=""):
    return await workers.review(run, repo, int(number), feature_id)


async def write_code_change(run: Run, repo, base_branch, task, paths):
    return await workers.write_change(run, repo, base_branch, task, paths)


def _change(run, change_id):
    ch = run.changes.get(change_id)
    if not ch:
        raise ValueError(f"no change {change_id!r} in this run; call write_code_change first")
    return ch


async def open_pull_request(run: Run, change_id, feature_id=""):
    msg, ch = run.msg, _change(run, change_id)
    body = (f"{ch['description']}\n\n- Requested by @{msg.user}: {msg.link()}\n\n"
            "_Drafted by @coworker. Not run or tested; please review before merging._")
    r = await run.tools.call("open_pull_request", action_key=f"pr:{msg.post_id}:{change_id}", repo=ch["repo"],
                             base_branch=ch["base_branch"], files=ch["files"], title=ch["title"], body=body,
                             actor=msg.user, feature_id=feature_id)
    return {**r, "repo": ch["repo"], "into": ch["base_branch"]}


async def push_to_pull_request(run: Run, repo, number, change_id):
    ch, num = _change(run, change_id), int(number)
    pr = (await run.tools.call("get_pull_request_diff", repo=repo, number=num, max_bytes=1000))["pr"]
    if ch["base_branch"] != pr["head_branch"]:
        raise ValueError(f"that change was written against {ch['base_branch']}, but {repo}#{num} is on "
                         f"{pr['head_branch']}; write it against the PR's branch")
    if pr["head_branch"].startswith("coworker/"):
        r = await run.tools.call("push_to_own_pull_request", repo=repo, number=num, files=ch["files"],
                                 message=ch["title"])
        return {**r, "approval_needed": False}
    return await ask_for_approval(run, "push_to_pr", repo, num, files=ch["files"], message=ch["title"])


async def merge_pull_request(run: Run, repo, number):
    return await ask_for_approval(run, "merge_pr", repo, int(number))
