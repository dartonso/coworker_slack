"""Gitea (code and pull requests): every HTTP call to Gitea lives here."""
import base64
import re
from urllib.parse import quote

import httpx

from core import config
from core.http import MAX_OPEN, SourceUnavailable, cached, get

MAX_FILE = 20000           # characters of one file a worker may read or write
MAX_CHANGE_FILES = 5       # files one change may touch
DATA_TTL = 300

PR_PATTERNS = [
    re.compile(r"/(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)/pulls/(?P<num>\d+)"),
    re.compile(r"\b(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)\s*(?:#|PR\s*#?|pull\s*)(?P<num>\d+)", re.I),
]


def find_pr_refs(text):
    refs = []
    for p in PR_PATTERNS:
        for m in p.finditer(text or ""):
            ref = (f"{m['owner']}/{m['repo']}", int(m["num"]))
            if ref not in refs:
                refs.append(ref)
    return refs


def check_change_files(files, require_content=True):
    """A change touches 1 to MAX_CHANGE_FILES files inside the repo."""
    if not files or len(files) > MAX_CHANGE_FILES:
        raise ValueError(f"a change must touch 1 to {MAX_CHANGE_FILES} files")
    for f in files:
        if ".." in f["path"] or f["path"].startswith(("/", ".git/")):
            raise ValueError(f"{f['path']} is not a file this change may touch")
        if require_content and (not f["content"].strip() or len(f["content"]) > MAX_FILE):
            raise ValueError(f"{f['path']}: content is empty or too large")


def _headers():
    return {"Authorization": f"token {config.GITEA_TOKEN}"}


def _api(path):
    return f"{config.GITEA_URL}/api/v1{path}"


def pr_url(repo, number):
    return f"{config.GITEA_URL}/{repo}/pulls/{number}"


# ── reads ───────────────────────────────────────────────────────────────────

def get_pr(repo, number):
    def fetch():
        pr = get(_api(f"/repos/{repo}/pulls/{number}"), _headers()).json()
        reviews = get(_api(f"/repos/{repo}/pulls/{number}/reviews"), _headers()).json()
        approvals = [r["user"]["login"] for r in reviews if r.get("state") == "APPROVED" and r.get("user")]
        return {
            "repo": repo, "number": number, "title": pr["title"], "body": pr.get("body") or "",
            "state": "merged" if pr.get("merged") else pr["state"], "author": pr["user"]["login"],
            "head_sha": pr["head"]["sha"], "head_branch": pr["head"]["ref"], "url": pr_url(repo, number),
            "approvals": approvals, "base_branch": pr["base"]["ref"], "mergeable": pr.get("mergeable"),
        }
    return cached(("pr", repo, number), fetch)


def get_pr_diff(repo, number, max_bytes=20000):
    text = get(_api(f"/repos/{repo}/pulls/{number}.diff"), _headers()).text
    return text[:max_bytes], len(text) > max_bytes


def diff_paths(diff):
    return re.findall(r"^\+\+\+ b/(.+)$", diff, re.M)


def get_file(repo, path, ref):
    """File content and blob sha at a ref, or None if it does not exist there."""
    try:
        r = httpx.get(_api(f"/repos/{repo}/contents/{quote(path)}"), headers=_headers(), params={"ref": ref}, timeout=10)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"Gitea unreachable: {e}") from e
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise SourceUnavailable(f"Gitea: HTTP {r.status_code} reading {path}")
    j = r.json()
    return {"path": path, "content": base64.b64decode(j["content"]).decode("utf-8", "replace"), "sha": j["sha"]}


def find_pr_by_head(repo, branch):
    r = get(_api(f"/repos/{repo}/pulls"), _headers(), params={"state": "all", "limit": 50})
    for p in r.json():
        if p["head"]["ref"] == branch:
            return p["number"]
    return None


def list_repos():
    r = get(_api("/repos/search"), _headers(), params={"limit": 50}).json()
    return [{"repo": x["full_name"], "description": x.get("description") or ""} for x in r.get("data", [])]


def get_repo(repo):
    return {"repo": repo, "default_branch": get(_api(f"/repos/{repo}"), _headers()).json()["default_branch"]}


def repo_tree(repo, ref):
    r = get(_api(f"/repos/{repo}/git/trees/{quote(ref)}"), _headers(),
            params={"recursive": "true", "per_page": 1000}).json()
    return [t["path"] for t in r.get("tree", []) if t["type"] == "blob"]


# ── writes ──────────────────────────────────────────────────────────────────

def _write(path, body):
    try:
        r = httpx.post(_api(path), headers=_headers(), json=body, timeout=30)
    except httpx.TimeoutException as e:
        raise SourceUnavailable(f"Gitea request timed out: {e}") from e
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"Gitea unreachable: {e}") from e
    if r.status_code in (401, 403):
        raise SourceUnavailable("Gitea refused the write (HTTP %s). The Gitea token needs write access: run "
                                "`.venv/bin/python scripts/provision.py gitea` and restart the app." % r.status_code)
    if r.status_code >= 400:
        raise SourceUnavailable(f"Gitea refused the write: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def _file_ops(files):
    ops = []
    for f in files:
        op = {"operation": "update" if f.get("sha") else "create", "path": f["path"],
              "content": base64.b64encode(f["content"].encode()).decode()}
        if f.get("sha"):
            op["sha"] = f["sha"]
        ops.append(op)
    return ops


def commit_files(repo, base_branch, new_branch, files, message):
    """One commit on a new branch cut from base_branch. files: [{path, content, sha|None}]."""
    return _write(f"/repos/{repo}/contents", {"branch": base_branch, "new_branch": new_branch,
                                              "message": message, "files": _file_ops(files)})


def commit_to_branch(repo, branch, files, message):
    """One commit on an existing branch (only on the coworker's own branches, or after an approval)."""
    return _write(f"/repos/{repo}/contents", {"branch": branch, "message": message, "files": _file_ops(files)})


def merge_pr(repo, number, message):
    try:
        r = httpx.post(_api(f"/repos/{repo}/pulls/{number}/merge"), headers=_headers(),
                       json={"Do": "merge", "merge_message_field": message}, timeout=30)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"Gitea unreachable: {e}") from e
    if r.status_code >= 400:
        raise SourceUnavailable(f"Gitea refused the merge: HTTP {r.status_code} {r.text[:200]}")


def create_pr(repo, head, base, title, body):
    return _write(f"/repos/{repo}/pulls", {"head": head, "base": base, "title": title, "body": body})["number"]


# ── search and open (used by tools/knowledge) ───────────────────────────────

STOPWORDS = set("the and for you are can how what where who which with this that would could should able please "
                "about from into have has does did will not any all our your their its was were been being coworker "
                "solve fix help know".split())


def search_code(q):
    """Pull requests and issues in Gitea."""
    out = []
    for kind in ("pulls", "issues"):
        r = get(_api("/repos/issues/search"), _headers(), params={"q": q, "type": kind, "limit": 4}).json()
        out += [{"title": f"{x['repository']['full_name']}#{x['number']} {x['title']} ({x['state']})",
                 "url": x["html_url"], "snippet": (x.get("body") or "")[:300]} for x in r]
    return out


def _repo_readmes():
    """Every repo's README (cached), so searches also cover what each service is and does."""
    def fetch():
        out = []
        for r in list_repos():
            f = get_file(r["repo"], "README.md", "")
            out.append({**r, "readme": f["content"] if f else ""})
        return out
    return cached(("readmes",), fetch, ttl=600)


def search_repos(q):
    """Repos whose name, description or README mention the query words, best match first."""
    q = re.sub(r"https?://\S+", " ", q.lower())
    words = [w for w in re.findall(r"[\w-]{3,}", q) if w not in STOPWORDS]
    if not words:
        return []
    hits = []
    for r in _repo_readmes():
        text = f"{r['repo']} {r['description']} {r['readme']}".lower()
        score = sum(w in text for w in words)
        if score * 2 >= len(words):   # at least half the words
            hits.append((score, {"title": f"{r['repo']} README", "url": f"{config.GITEA_URL}/{r['repo']}",
                                 "snippet": re.sub(r"\s+", " ", r["readme"])[:300]}))
    return [h for _, h in sorted(hits, key=lambda h: -h[0])[:3]]


def read_issue(repo, n):
    i = get(_api(f"/repos/{repo}/issues/{n}"), _headers()).json()
    cs = get(_api(f"/repos/{repo}/issues/{n}/comments"), _headers()).json()
    return {"kind": "gitea_issue", "repo": repo, "number": n, "url": i["html_url"], "title": i["title"],
            "state": i["state"], "author": i["user"]["login"], "body": (i.get("body") or "")[:MAX_OPEN],
            "comments": [f"{c['user']['login']}: {c['body'][:500]}" for c in cs][-10:]}


def read_pr(repo, n):
    diff, _ = get_pr_diff(repo, n, 200000)
    cs = get(_api(f"/repos/{repo}/issues/{n}/comments"), _headers()).json()
    return {"kind": "gitea_pr", **get_pr(repo, n), "files": diff_paths(diff),
            "comments": [f"{c['user']['login']}: {c['body'][:500]}" for c in cs][-10:]}


def read_path(repo, rest):
    """A file or folder URL: /src/branch/<branch>/<path> (branch names may contain '/')."""
    m = re.match(r"src/(?:branch|commit|tag)/(.+)", rest)
    if not m:
        return None
    parts = m[1].split("/")
    for i in range(1, len(parts)):
        ref, path = "/".join(parts[:i]), "/".join(parts[i:])
        f = get_file(repo, path, ref)
        if f:
            return {"kind": "gitea_file", "repo": repo, "ref": ref, "path": path,
                    "url": f"{config.GITEA_URL}/{repo}/{rest}", "content": f["content"][:MAX_OPEN]}
    return None


def read_repo(repo):
    r = get(_api(f"/repos/{repo}"), _headers()).json()
    readme = get_file(repo, "README.md", r["default_branch"])
    return {"kind": "gitea_repo", "repo": repo, "url": f"{config.GITEA_URL}/{repo}", "description": r.get("description"),
            "default_branch": r["default_branch"], "readme": (readme or {}).get("content", "")[:MAX_OPEN],
            "files": repo_tree(repo, r["default_branch"])[:100]}


# ── dataset (used by tools/analysis) ────────────────────────────────────────

def prs_dataset():
    """Every pull request in every Gitea repo, as flat rows."""
    def fetch():
        rows = []
        for repo in list_repos():
            for p in get(_api(f"/repos/{repo['repo']}/pulls"), _headers(), params={"state": "all", "limit": 50}).json():
                rows.append({"id": f"{repo['repo']}#{p['number']}", "repo": repo["repo"], "title": p["title"],
                             "state": "merged" if p.get("merged") else p["state"], "author": p["user"]["login"],
                             "month": p["created_at"][:7], "url": p["html_url"]})
        return {"rows": rows}
    return cached(("dataset", "prs"), fetch, ttl=DATA_TTL)
