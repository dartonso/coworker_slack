"""Mattermost (chat) REST calls made by tools: search, read threads, list channels, post as the coworker.

The live WebSocket listener that receives mentions is a handler: handlers/chat/listener.py.
"""
import time

import httpx

from core import config
from core.http import SourceUnavailable, cached, get

DATA_TTL = 300


def _mm():
    return f"{config.MATTERMOST_URL}/api/v4", {"Authorization": f"Bearer {config.MATTERMOST_BOT_TOKEN}"}


def permalink(team_name, post_id):
    return f"{config.MATTERMOST_URL}/{team_name}/pl/{post_id}"


def list_channels():
    """Every channel the coworker is in (it is added to all of them), with purpose."""
    def fetch():
        base, h = _mm()
        out = []
        for team in get(f"{base}/users/me/teams", h).json():
            for ch in get(f"{base}/users/me/teams/{team['id']}/channels", h).json():
                if ch["type"] in ("O", "P"):
                    out.append({"name": ch["name"], "display_name": ch["display_name"], "team": team["name"],
                                "private": ch["type"] == "P", "purpose": (ch.get("purpose") or "")[:160],
                                "id": ch["id"]})
        return {"channels": out}
    return cached(("channels",), fetch, ttl=600)


def post_message(target, text):
    """Post as the coworker to ~channel-name or a DM to @username. Returns the post's permalink."""
    base, h = _mm()
    target = target.strip()
    if target.startswith("@"):
        me = get(f"{base}/users/me", h).json()["id"]
        r = httpx.get(f"{base}/users/username/{target[1:]}", headers=h, timeout=10)
        if r.status_code != 200:
            raise SourceUnavailable(f"no Mattermost user {target}")
        dm = httpx.post(f"{base}/channels/direct", headers=h, json=[me, r.json()["id"]], timeout=10)
        dm.raise_for_status()
        channel_id = dm.json()["id"]
        team = get(f"{base}/users/me/teams", h).json()[0]["name"]
    else:
        name = target.lstrip("~#")
        match = [c for c in list_channels().get("channels", []) if c["name"] == name or c["display_name"] == name]
        if not match:
            raise SourceUnavailable(f"no channel called {name}")
        channel_id, team = match[0]["id"], match[0]["team"]
    try:
        r = httpx.post(f"{base}/posts", headers=h, json={"channel_id": channel_id, "message": text}, timeout=15)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"Mattermost unreachable: {e}") from e
    if r.status_code >= 400:
        raise SourceUnavailable(f"Mattermost refused the post: HTTP {r.status_code}")
    return {"post_id": r.json()["id"], "url": permalink(team, r.json()["id"])}


# ── search and open (used by tools/knowledge) ───────────────────────────────

def _search_posts(team_id, terms, per_page, timeout):
    base, h = _mm()
    try:
        r = httpx.post(f"{base}/teams/{team_id}/posts/search", headers=h, timeout=timeout,
                       json={"terms": terms, "is_or_search": True, "per_page": per_page})
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"Mattermost search: {e}") from e
    return r.json()


def search_chat(q):
    base, h = _mm()
    me = get(f"{base}/users/me", h).json()["id"]
    out = []
    for team in get(f"{base}/users/me/teams", h).json():
        data = _search_posts(team["id"], q, 5, 10)
        for pid in data.get("order", []):
            p = data["posts"][pid]
            if p["user_id"] != me:
                out.append({"title": f"message in {team['name']}", "url": permalink(team["name"], pid),
                            "snippet": p["message"][:300]})
    return out[:6]


def read_thread(team, post_id):
    base, h = _mm()
    t = get(f"{base}/posts/{post_id}/thread", h).json()
    posts = sorted(t["posts"].values(), key=lambda p: p["create_at"])
    ids = list({p["user_id"] for p in posts})
    r = httpx.post(f"{base}/users/ids", headers=h, json=ids, timeout=10)
    names = {u["id"]: u["username"] for u in (r.json() if r.status_code < 400 else [])}
    ch = get(f"{base}/channels/{posts[0]['channel_id']}", h).json() if posts else {}
    return {"kind": "mattermost_thread", "url": permalink(team, post_id), "channel": ch.get("name"),
            "posts": [f"@{names.get(p['user_id'], '?')}: {p['message'][:1000]}" for p in posts][:40]}


# ── dataset (used by tools/analysis) ────────────────────────────────────────

def chat_dataset(keyword):
    """Chat messages matching a keyword (Mattermost search), as flat rows."""
    def fetch():
        base, h = _mm()
        rows, channels, users = [], {}, {}
        for team in get(f"{base}/users/me/teams", h).json():
            data = _search_posts(team["id"], keyword, 200, 15)
            for pid in data.get("order", []):
                p = data["posts"][pid]
                if p["channel_id"] not in channels:
                    channels[p["channel_id"]] = get(f"{base}/channels/{p['channel_id']}", h).json().get("name", "?")
                if p["user_id"] not in users:
                    users[p["user_id"]] = get(f"{base}/users/{p['user_id']}", h).json().get("username", "?")
                rows.append({"id": pid, "channel": channels[p["channel_id"]], "user": users[p["user_id"]],
                             "subject": p["message"][:200],
                             "month": time.strftime("%Y-%m", time.gmtime(p["create_at"] / 1000)),
                             "url": permalink(team["name"], pid)})
        return {"rows": rows}
    return cached(("dataset", "chat", keyword.lower()), fetch, ttl=DATA_TTL)
