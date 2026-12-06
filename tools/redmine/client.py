"""Redmine (tickets): every HTTP call to Redmine lives here."""
import logging
import re

import httpx

from core import config
from core.http import MAX_OPEN, SourceUnavailable, cached, get

log = logging.getLogger("redmine")
DATA_TTL = 300


def _headers():
    return {"X-Redmine-API-Key": config.REDMINE_API_KEY, "Content-Type": "application/json"}


def issue_url(issue_id):
    return f"{config.REDMINE_URL}/issues/{issue_id}"


def get_issue(issue_id):
    def fetch():
        i = get(f"{config.REDMINE_URL}/issues/{issue_id}.json", _headers()).json()["issue"]
        return {"id": i["id"], "subject": i["subject"], "tracker": i["tracker"]["name"], "status": i["status"]["name"],
                "assignee": (i.get("assigned_to") or {}).get("name"), "project": i["project"]["name"],
                "url": issue_url(i["id"])}
    return cached(("issue", issue_id), fetch)


def list_projects():
    def fetch():
        r = get(f"{config.REDMINE_URL}/projects.json", _headers(), params={"limit": 100}).json()
        return {"projects": [{"identifier": p["identifier"], "name": p["name"],
                              "description": (p.get("description") or "")[:160]} for p in r["projects"]]}
    return cached(("projects",), fetch, ttl=600)


def tracker_id(name):
    trackers = get(f"{config.REDMINE_URL}/trackers.json", _headers()).json()["trackers"]
    for t in trackers:
        if t["name"].lower() == name.lower():
            return t["id"]
    raise SourceUnavailable(f"Redmine has no tracker named {name!r}")


def find_issue_by_ref(project, ref):
    """Find an issue whose description carries our action reference (for reconciliation)."""
    r = get(f"{config.REDMINE_URL}/issues.json", _headers(),
            params={"project_id": project, "status_id": "*", "sort": "id:desc", "limit": 100})
    for i in r.json()["issues"]:
        if ref in (i.get("description") or ""):
            return i["id"]
    return None


def create_issue(project, tracker, subject, description, author=None):
    """Create an issue; with `author` (a Redmine login) it is filed as that person via the admin key's
    X-Redmine-Switch-User. If Redmine has no such user or they cannot add issues there, it is filed as the admin."""
    payload = {"issue": {"project_id": project, "tracker_id": tracker_id(tracker),
                         "subject": subject[:250], "description": description}}

    def post(headers):
        try:
            return httpx.post(f"{config.REDMINE_URL}/issues.json", headers=headers, json=payload, timeout=20)
        except httpx.TimeoutException as e:
            raise SourceUnavailable(f"Redmine request timed out: {e}") from e
        except httpx.HTTPError as e:
            raise SourceUnavailable(f"Redmine unreachable: {e}") from e

    r = post({**_headers(), "X-Redmine-Switch-User": author} if author else _headers())
    if author and r.status_code in (403, 412):   # unknown login / no permission: nothing was created
        log.info("Redmine: cannot file as %s (HTTP %s), filing as the admin", author, r.status_code)
        r = post(_headers())
    if r.status_code >= 400:
        raise SourceUnavailable(f"Redmine refused the issue: HTTP {r.status_code} {r.text[:200]}")
    return r.json()["issue"]["id"]


# ── search and open (used by tools/knowledge) ───────────────────────────────

def search_tickets(q):
    r = get(f"{config.REDMINE_URL}/search.json", _headers(), params={"q": q, "limit": 6}).json()
    # Redmine builds result links from its "host name" setting (default localhost:3000, which is Gitea here),
    # so issue links are rebuilt from our own Redmine address.
    out = []
    for x in r.get("results", []):
        url = issue_url(x["id"]) if x.get("type", "").startswith("issue") else \
            re.sub(r"^https?://[^/]+", config.REDMINE_URL.rstrip("/"), x.get("url", ""))
        out.append({"title": x["title"], "url": url, "snippet": (x.get("description") or "")[:300]})
    return out


def read_issue(n):
    i = get(f"{config.REDMINE_URL}/issues/{n}.json", _headers(), params={"include": "journals"}).json()["issue"]
    notes = [f"{j['user']['name']}: {j['notes']}" for j in i.get("journals", []) if j.get("notes")]
    return {"kind": "redmine_issue", "id": i["id"], "url": issue_url(i["id"]), "project": i["project"]["name"],
            "tracker": i["tracker"]["name"], "status": i["status"]["name"], "subject": i["subject"],
            "author": i["author"]["name"], "assignee": (i.get("assigned_to") or {}).get("name"),
            "created": i["created_on"], "description": (i.get("description") or "")[:MAX_OPEN], "comments": notes[-10:]}


# ── dataset (used by tools/analysis) ────────────────────────────────────────

def tickets_dataset():
    """Every Redmine issue the coworker can see, as flat rows."""
    def fetch():
        rows, offset = [], 0
        while True:
            r = get(f"{config.REDMINE_URL}/issues.json", _headers(),
                    params={"status_id": "*", "limit": 100, "offset": offset, "sort": "id"}).json()
            for i in r["issues"]:
                rows.append({"id": i["id"], "project": i["project"]["name"], "tracker": i["tracker"]["name"],
                             "status": i["status"]["name"], "priority": (i.get("priority") or {}).get("name", ""),
                             "subject": i["subject"], "month": i["created_on"][:7], "url": issue_url(i["id"])})
            offset += 100
            if offset >= r.get("total_count", 0) or not r["issues"]:
                return {"rows": rows}
    return cached(("dataset", "tickets"), fetch, ttl=DATA_TTL)
