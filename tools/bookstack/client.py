"""BookStack (docs): every HTTP call to BookStack lives here."""
import hashlib
import re
from html import escape as html_escape

import httpx

from core import config
from core.http import MAX_OPEN, SourceUnavailable, cached, forget, get


def _headers():
    return {"Authorization": f"Token {config.BOOKSTACK_TOKEN_ID}:{config.BOOKSTACK_TOKEN_SECRET}"}


def page_url(slug_book, slug_page):
    return f"{config.BOOKSTACK_URL}/books/{slug_book}/page/{slug_page}"


def get_page(page_id):
    def fetch():
        p = get(f"{config.BOOKSTACK_URL}/api/pages/{page_id}", _headers()).json()
        text = p.get("markdown") or re.sub(r"<[^>]+>", " ", p.get("html") or "")
        book_slug = p.get("book_slug") or get(f"{config.BOOKSTACK_URL}/api/books/{p['book_id']}", _headers()).json()["slug"]
        return {"id": p["id"], "name": p["name"], "updated_at": p["updated_at"], "text": text.strip(),
                "url": page_url(book_slug, p["slug"]),
                "fingerprint": hashlib.sha256(text.encode()).hexdigest()[:12]}
    return cached(("page", page_id), fetch)


def list_books():
    def fetch():
        r = get(f"{config.BOOKSTACK_URL}/api/books", _headers(), params={"count": 200}).json()["data"]
        return [{"id": b["id"], "slug": b["slug"], "name": b["name"]} for b in r]
    return cached(("books",), fetch, ttl=600)


def page_id(ref):
    """A page id from its id or its link (/books/<book>/page/<page>)."""
    if str(ref).isdigit():
        return int(ref)
    m = re.search(r"/books/([^/?#]+)/page/([^/?#]+)", str(ref))
    book = next((b for b in list_books() if m and b["slug"] == m[1]), None)
    if not book:
        raise ValueError(f"not a BookStack page link: {ref!r}")
    p = get(f"{config.BOOKSTACK_URL}/api/pages", _headers(),
            params={"filter[slug]": m[2], "filter[book_id]": book["id"]}).json()["data"]
    if not p:
        raise ValueError(f"BookStack has no page {m[2]!r} in {m[1]!r}")
    return p[0]["id"]


def _write(method, path, body):
    try:
        r = httpx.request(method, f"{config.BOOKSTACK_URL}/api/{path}", headers=_headers(), json=body, timeout=20)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"BookStack unreachable: {e}") from e
    if r.status_code >= 400:
        raise SourceUnavailable(f"BookStack refused the change: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def create_page(book_slug, name, markdown):
    book = next((b for b in list_books() if b["slug"] == book_slug), None)
    if not book:
        raise ValueError(f"no BookStack book {book_slug!r}; use one of {', '.join(b['slug'] for b in list_books())}")
    p = _write("POST", "pages", {"book_id": book["id"], "name": name[:250], "markdown": markdown})
    return {"id": p["id"], "name": p["name"], "url": page_url(book_slug, p["slug"])}


def update_page(pid, markdown, mode="append", name=""):
    """append adds a section at the end; replace sets the whole page. BookStack keeps every revision."""
    p = get(f"{config.BOOKSTACK_URL}/api/pages/{pid}", _headers()).json()
    if mode == "append":
        if not p.get("markdown") and p.get("html"):   # an HTML page: append as HTML
            body = {"html": p["html"] + "".join(f"<p>{html_escape(x)}</p>" for x in markdown.split("\n\n"))}
        else:
            body = {"markdown": (p.get("markdown") or "").rstrip() + "\n\n" + markdown.strip()}
    elif mode == "replace":
        body = {"markdown": markdown}
    else:
        raise ValueError("mode must be append or replace")
    body["name"] = name[:250] or p["name"]
    out = _write("PUT", f"pages/{pid}", body)
    forget(("page", pid))
    book_slug = next((b["slug"] for b in list_books() if b["id"] == out["book_id"]), "")
    return {"id": out["id"], "name": out["name"], "url": page_url(book_slug, out["slug"])}


# ── search and open (used by tools/knowledge) ───────────────────────────────

def _plain(html, n=300):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()[:n]


def search_docs(q):
    """BookStack pages matching q; the top two come with their text so an answer can quote the actual policy."""
    hits = get(f"{config.BOOKSTACK_URL}/api/search", _headers(), params={"query": q, "count": 8}).json()["data"]
    out = [{"id": x["id"], "title": x["name"], "url": x.get("url", ""),
            "snippet": _plain((x.get("preview_html") or {}).get("content"))} for x in hits if x["type"] == "page"][:4]
    for d in out[:2]:
        page = get_page(d["id"])
        d["text"] = page.get("text", "")[:2500]
        d["url"] = page.get("url") or d["url"]
    return out


def read_book_or_page(book, page):
    b = get(f"{config.BOOKSTACK_URL}/api/books", _headers(), params={"filter[slug]": book}).json()["data"]
    if not b:
        raise SourceUnavailable(f"BookStack has no book {book!r}")
    if not page:
        contents = get(f"{config.BOOKSTACK_URL}/api/books/{b[0]['id']}", _headers()).json().get("contents", [])
        return {"kind": "bookstack_book", "name": b[0]["name"], "url": f"{config.BOOKSTACK_URL}/books/{book}",
                "description": b[0].get("description", ""), "pages": [c["name"] for c in contents][:50]}
    p = get(f"{config.BOOKSTACK_URL}/api/pages", _headers(),
            params={"filter[slug]": page, "filter[book_id]": b[0]["id"]}).json()["data"]
    if not p:
        raise SourceUnavailable(f"BookStack has no page {page!r} in {book!r}")
    full = get_page(p[0]["id"])
    return {"kind": "bookstack_page", "name": full["name"], "url": full["url"], "updated_at": full["updated_at"],
            "text": full["text"][:MAX_OPEN]}
