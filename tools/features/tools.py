"""MCP tools over Mission Control's own feature store: cards, linked sources, versioned requirements, reviews."""
from core import store
from core.config import card_url
from tools.bookstack import client as bookstack
from tools.gitea import client as gitea
from tools.redmine import client as redmine
from tools.registry import mcp_tool

SOURCE_KINDS = {"pr", "ticket", "doc", "thread", "repo"}


@mcp_tool
def find_feature(text: str = "", pr_repo: str = "", pr_number: int = 0, thread_root_id: str = "") -> dict:
    """Find the feature a message is about: by name in text, then linked PR, then linked thread."""
    f = store.find_feature_by_name(text) if text else None
    via = "name" if f else None
    if not f and pr_repo and pr_number:
        f, via = store.find_feature_by_source("pr", f"{pr_repo}#{pr_number}"), "pr"
    if not f and thread_root_id:
        f, via = store.find_feature_by_source("thread", thread_root_id), "thread"
    return {"feature": f, "matched_by": via if f else None,
            "known_features": [x["name"] for x in store.list_features()]}


@mcp_tool
def create_feature(name: str, summary: str = "", actor: str = "", source_url: str = "", area: str = "") -> dict:
    """Create a feature card (or return the existing one with that name). area groups cards in Mission Control."""
    f, created = store.create_feature(name, summary, actor or None, source_url or None, area)
    return {"feature": f, "created": created, "card_url": card_url(f["id"])}


@mcp_tool
def link_feature_source(feature_id: str, kind: str, native_id: str, url: str = "", title: str = "",
                        role: str = "context", parent_kind: str = "", parent_native_id: str = "") -> dict:
    """Attach a pr | ticket | doc | thread | repo to a feature. role: requirement | background | context."""
    if kind not in SOURCE_KINDS:
        raise ValueError(f"unknown source kind {kind!r}")
    if not store.get_feature(feature_id):
        raise ValueError(f"unknown feature {feature_id!r}")
    parent_id = None
    if parent_native_id:
        parent = [s for s in store.sources_for(feature_id, parent_kind) if s["native_id"] == parent_native_id]
        parent_id = parent[0]["id"] if parent else None
    s = store.link_source(feature_id, kind, native_id, url or None, title or None, role, parent_id)
    return {"source": s, "card_url": card_url(feature_id)}


@mcp_tool
def get_feature(feature_id: str) -> dict:
    """Active requirements, definition version, linked docs (with fingerprints) and tickets with their PRs."""
    f = store.get_feature(feature_id)
    if not f:
        raise ValueError(f"unknown feature {feature_id!r}")
    docs = []
    for d in store.sources_for(feature_id, "doc"):
        page = bookstack.get_page(d["native_id"])
        docs.append({"title": d["title"] or page.get("name"), "role": d["role"], "url": d["url"],
                     "text": (page.get("text") or "")[:3000], "fingerprint": page.get("fingerprint"),
                     "unavailable": page.get("unavailable", False)})
    tickets = []
    srcs = store.sources_for(feature_id)
    for t in [s for s in srcs if s["kind"] == "ticket"]:
        prs = [s["native_id"] for s in srcs if s["kind"] == "pr" and s["parent_id"] == t["id"]]
        live = redmine.get_issue(t["native_id"])
        tickets.append({"id": t["native_id"], "title": live.get("subject") or t["title"], "url": t["url"], "prs": prs,
                        "tracker": live.get("tracker"), "status": live.get("status"),
                        "assignee": live.get("assignee"), "unavailable": live.get("unavailable", False)})
    pr_status = {}
    for p in [s for s in srcs if s["kind"] == "pr"]:
        repo, _, n = p["native_id"].partition("#")
        live = gitea.get_pr(repo, int(n))
        pr_status[p["native_id"]] = {"title": live.get("title") or p["title"], "url": p["url"],
                                     "state": live.get("state"), "approvals": live.get("approvals", []),
                                     "head_sha": live.get("head_sha"), "unavailable": live.get("unavailable", False)}
    return {
        "feature": f,
        "version": f["version"],
        "criteria": [{"id": c["id"], "version": c["version"], "text": c["text"], "source_url": c["source_url"],
                      "author": c["author"], "is_fixture": bool(c["is_fixture"]), "at": c["created_at"]}
                     for c in store.criteria_for(feature_id, active_only=True)],
        "docs": docs,
        "tickets": tickets,
        "prs": [s["native_id"] for s in srcs if s["kind"] == "pr"],
        "pr_status": pr_status,
        "activity": [{"text": a["text"], "at": a["created_at"], "url": a["url"]} for a in store.activity_for(feature_id, 5)],
        "latest_reviews": _latest_reviews(feature_id),
        "card_url": card_url(feature_id),
    }


def _latest_reviews(feature_id):
    latest = {}
    for r in store.reviews_for(feature_id):
        latest.setdefault(f"{r['repo']}#{r['pr_number']}", r)
    return list(latest.values())


@mcp_tool
def save_feature_requirement(feature_id: str, requirement: str, expected_version: int, source_url: str,
                             author: str, supersedes_id: int = 0) -> dict:
    """Append an agreed requirement, superseding an older one if given; advances the definition version."""
    if not requirement.strip():
        raise ValueError("requirement is empty")
    if supersedes_id and supersedes_id not in {c["id"] for c in store.criteria_for(feature_id, active_only=True)}:
        raise ValueError(f"criterion {supersedes_id} is not an active requirement of {feature_id}")
    c = store.add_criterion(feature_id, requirement, expected_version, source_url, author, supersedes_id or None)
    return {"criterion": c, "version": c["version"], "card_url": card_url(feature_id)}


@mcp_tool
def save_pull_request_review(feature_id: str, repo: str, pr_number: int, commit_sha: str, definition_version: int,
                             verdict: str, summary: str, findings: list[dict], notes: str = "",
                             requested_by: str = "", thread_url: str = "") -> dict:
    """Persist a requirements review. Marks it stale if the PR head or definition moved while reviewing."""
    f = store.get_feature(feature_id)
    head = gitea.get_pr(repo, pr_number).get("head_sha")
    stale = f["version"] != definition_version or (head and head != commit_sha)
    r = store.save_review(feature_id, repo, pr_number, commit_sha, definition_version, verdict, summary,
                          findings, notes or None, requested_by or None, thread_url or None)
    return {"review": r, "stale": bool(stale), "card_url": card_url(feature_id)}
