"""Orchestrator tools: search everything, read one link."""
from main_agent.context import S, Run, obj

TOOLS = [
    {"name": "search_all_sources", "description": "Search docs (BookStack), tickets (Redmine), PRs, issues and "
     "READMEs (Gitea) and chat (Mattermost) at once. Use short keyword queries; call again with other words if "
     "results are thin.", "input_schema": obj({"query": S})},
    {"name": "read_link", "description": "Read one thing in full by its link or id: a Redmine ticket (URL or #N, with "
     "comments), a Gitea PR, issue, file or repo (URL, owner/repo#N or owner/repo), a BookStack book or page, or a "
     "Mattermost message with its whole thread. Use it for every link or id in the thread before searching.",
     "input_schema": obj({"ref": S})},
]


async def search_all_sources(run: Run, query):
    return await run.tools.call("search_all_sources", query=query)


async def read_link(run: Run, ref):
    return await run.tools.call("read_link", ref=ref)
