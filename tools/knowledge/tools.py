"""MCP tools that read across every system at once: search everything, or read one link in full."""
from core.http import SourceUnavailable
from tools.bookstack import client as bookstack
from tools.gitea import client as gitea
from tools.knowledge import client as knowledge
from tools.mattermost import client as mattermost
from tools.redmine import client as redmine
from tools.registry import mcp_tool


@mcp_tool
def search_all_sources(query: str) -> dict:
    """Search the docs (BookStack), tickets (Redmine), pull requests/issues and READMEs (Gitea) and chat
    (Mattermost) at once. Links in the query are opened directly (under "opened").

    A system that is down is listed under "unavailable" instead of failing the whole search.
    """
    out = {"opened": [], "docs": [], "tickets": [], "code": [], "repos": [], "chat": [], "unavailable": []}
    for link in knowledge.find_links(query)[:3]:
        try:
            out["opened"].append(knowledge.read_ref(link))
        except (ValueError, SourceUnavailable) as e:
            out["opened"].append({"ref": link, "error": str(e)[:200]})
    for name, fn in (("docs", bookstack.search_docs), ("tickets", redmine.search_tickets),
                     ("code", gitea.search_code), ("repos", gitea.search_repos), ("chat", mattermost.search_chat)):
        try:
            out[name] = fn(query)
        except SourceUnavailable:
            out["unavailable"].append(name)
    return out


@mcp_tool
def read_link(ref: str) -> dict:
    """Read one thing in full by its link or id: a Redmine ticket (URL or #N, with comments), a Gitea pull request,
    issue, file or repo (URL, owner/repo#N or owner/repo), a BookStack book or page, or a Mattermost message
    (with its whole thread)."""
    return knowledge.read_ref(ref)
