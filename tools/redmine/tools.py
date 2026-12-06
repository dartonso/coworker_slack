"""MCP tools over Redmine: list projects and create tickets (idempotent, linked to the feature card)."""
from core import store
from core.config import card_url
from core.http import SourceUnavailable
from tools.redmine import client as redmine
from tools.registry import mcp_tool


@mcp_tool
def list_ticket_projects() -> dict:
    """Redmine projects (identifier, name, description) a ticket can be filed in."""
    return redmine.list_projects()


@mcp_tool
def create_ticket(action_key: str, feature_id: str, tracker: str, subject: str, description: str,
                  project: str = "eng", pr_repo: str = "", pr_number: int = 0, actor: str = "") -> dict:
    """Create a Redmine issue from a confirmed draft. Idempotent per action_key; links the issue to the card."""
    projects = redmine.list_projects().get("projects", [])
    if projects and project not in {p["identifier"] for p in projects}:
        raise ValueError(f"no Redmine project {project!r}; use one of {', '.join(p['identifier'] for p in projects)}")
    action = store.get_action(action_key)
    if action and action["state"] == "done":
        return {"issue_id": int(action["external_id"]), "url": redmine.issue_url(action["external_id"]),
                "created": False, "card_url": card_url(feature_id) if feature_id else ""}
    if not action:
        store.put_action(action_key, "ticket", "creating", feature_id or None, requested_by=actor or None)
    ref = f"mck-ref: {action_key}"
    if action and action["state"] in {"creating", "pending_reconciliation"}:
        found = redmine.find_issue_by_ref(project, ref)
        if found:
            return _finish_ticket(action_key, feature_id, found, subject, actor, created=False)
    store.update_action(action_key, state="creating")
    try:
        issue_id = redmine.create_issue(project, tracker, subject, f"{description}\n\n---\n{ref}", author=actor or None)
    except SourceUnavailable as e:
        state = "pending_reconciliation" if "timed out" in str(e).lower() else "failed"
        store.update_action(action_key, state=state, result=str(e)[:300])
        raise
    return _finish_ticket(action_key, feature_id, issue_id, subject, actor, created=True)


def _finish_ticket(action_key, feature_id, issue_id, subject, actor, created):
    store.update_action(action_key, state="done", external_id=str(issue_id), result="created")
    if feature_id:
        store.link_source(feature_id, "ticket", str(issue_id), redmine.issue_url(issue_id), subject, "context")
        store.add_activity(feature_id, f"Redmine #{issue_id} created: {subject}", redmine.issue_url(issue_id),
                           actor or None)
    return {"issue_id": issue_id, "url": redmine.issue_url(issue_id), "created": created,
            "card_url": card_url(feature_id) if feature_id else ""}
