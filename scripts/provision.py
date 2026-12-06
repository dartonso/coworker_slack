"""One-time provisioning against the local stack (chat, code host, tracker, wiki).

Creates the @coworker bot and read/write tokens, then writes them to .env.
Safe to run again: existing bot is reused, new tokens replace old ones in .env.
"""
import secrets
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import bcrypt
import httpx

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
sys.path.insert(0, str(ROOT))
from core.config import env  # noqa: E402  (loads .env)


def need(name):
    value = env(name)
    if not value:
        sys.exit(f"Set {name} in .env (local stack settings are never committed).")
    return value


COMPOSE = ["docker", "compose", "-p", env("STACK_PROJECT", "coworker"), "-f", str(ROOT / need("STACK_COMPOSE_FILE"))]
ADMIN_USER = env("STACK_ADMIN_USER", "admin")
GITEA_ADMIN = env("GITEA_ADMIN_USER", ADMIN_USER)
ADMIN_PW = need("STACK_ADMIN_PASSWORD")
MM = "http://localhost:8065"
GITEA = "http://localhost:3000"
REDMINE = "http://localhost:3080"
BOOKSTACK = "http://localhost:6875"


def step(msg):
    print(f"\n▸ {msg}", flush=True)


def wait_for(url, name, timeout=300):
    start = time.time()
    while time.time() - start < timeout:
        try:
            if httpx.get(url, timeout=5).status_code < 500:
                print(f"  {name} is up")
                return
        except httpx.HTTPError:
            pass
        time.sleep(3)
    sys.exit(f"  {name} did not come up at {url}")


def mattermost():
    step("Mattermost: bot account")
    c = httpx.Client(base_url=f"{MM}/api/v4", timeout=30)
    r = c.post("/users/login", json={"login_id": ADMIN_USER, "password": ADMIN_PW})
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.headers['Token']}"

    c.put("/config/patch", json={"ServiceSettings": {
        "EnableBotAccountCreation": True, "EnableUserAccessTokens": True}}).raise_for_status()

    r = c.get("/users/username/coworker")
    if r.status_code == 200:
        bot_id = r.json()["id"]
        c.post(f"/bots/{bot_id}/enable")
        print("  reusing existing @coworker")
    else:
        r = c.post("/bots", json={"username": "coworker", "display_name": "Coworker",
                                  "description": "Company-wide agentic coworker (Mission Control)"})
        r.raise_for_status()
        bot_id = r.json()["user_id"]
        print("  created @coworker")

    r = c.post(f"/users/{bot_id}/tokens", json={"description": "mission_control"})
    r.raise_for_status()
    token = r.json()["token"]

    step("Mattermost: add bot to every team and channel")
    teams = c.get("/teams", params={"per_page": 200}).json()
    added = 0
    for t in teams:
        c.post(f"/teams/{t['id']}/members", json={"team_id": t["id"], "user_id": bot_id})
        channels = []
        page = 0
        while True:
            batch = c.get(f"/teams/{t['id']}/channels", params={"page": page, "per_page": 200}).json()
            channels += batch
            if len(batch) < 200:
                break
            page += 1
        r = c.get(f"/teams/{t['id']}/channels/private", params={"per_page": 200})
        if r.status_code == 200:
            channels += r.json()
        for ch in channels:
            if c.post(f"/channels/{ch['id']}/members", json={"user_id": bot_id}).status_code in (200, 201):
                added += 1
        print(f"  team {t['name']}: {len(channels)} channels")
    print(f"  bot is in {added} channels")
    return {"MATTERMOST_BOT_TOKEN": token, "MATTERMOST_BOT_USERNAME": "coworker"}


def demo_user():
    """Your own login in every system, from .env (DEMO_USER, DEMO_FIRST_NAME, DEMO_LAST_NAME, DEMO_EMAIL, DEMO_PASSWORD)."""
    return {"username": need("DEMO_USER"), "first_name": env("DEMO_FIRST_NAME", "Demo"),
            "last_name": env("DEMO_LAST_NAME", "User"), "email": need("DEMO_EMAIL"), "password": need("DEMO_PASSWORD")}


def _env(values, key):
    if key in values:
        return values[key]
    for line in (ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []):
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def me(values=None):
    """Your own demo login, the same in Mattermost, Gitea, Redmine and BookStack, so every link opens.

    In Mattermost you get the same teams and channels as DEMO_LIKE_USER (an existing user), not all of them.
    """
    values = values or {}
    ME = demo_user()
    u, pw = ME["username"], ME["password"]
    full = f"{ME['first_name']} {ME['last_name']}"
    step(f"Your account @{u} in every system")

    c = httpx.Client(base_url=f"{MM}/api/v4", timeout=30)
    r = c.post("/users/login", json={"login_id": ADMIN_USER, "password": ADMIN_PW})
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.headers['Token']}"
    r = c.get(f"/users/username/{u}")
    if r.status_code == 200:
        uid = r.json()["id"]
        c.put(f"/users/{uid}/password", json={"new_password": pw})
    else:
        r = c.post("/users", json=ME)
        r.raise_for_status()
        uid = r.json()["id"]
    model = c.get(f"/users/username/{need('DEMO_LIKE_USER')}").json()["id"]
    wanted, joined, left = set(), 0, 0
    for t in c.get(f"/users/{model}/teams").json():
        c.post(f"/teams/{t['id']}/members", json={"team_id": t["id"], "user_id": uid})
        wanted |= {ch["id"] for ch in c.get(f"/users/{model}/teams/{t['id']}/channels").json() if ch["type"] in "OP"}
        for ch in c.get(f"/users/{uid}/teams/{t['id']}/channels").json():
            if ch["type"] in "OP" and ch["id"] not in wanted:
                if c.delete(f"/channels/{ch['id']}/members/{uid}").status_code == 200:
                    left += 1
    for ch_id in wanted:
        if c.post(f"/channels/{ch_id}/members", json={"user_id": uid}).status_code in (200, 201):
            joined += 1
    print(f"  Mattermost: in {len(wanted)} channels (same as DEMO_LIKE_USER){f', left {left} others' if left else ''}")

    try:
        g = httpx.Client(base_url=f"{GITEA}/api/v1", auth=(GITEA_ADMIN, ADMIN_PW), timeout=30)
        if g.get(f"/users/{u}").status_code != 200:
            g.post("/admin/users", json={"username": u, "email": ME["email"], "password": pw, "full_name": full,
                                         "must_change_password": False}).raise_for_status()
        else:
            g.patch(f"/admin/users/{u}", json={"login_name": u, "source_id": 0, "password": pw,
                                                "must_change_password": False})
        teams = g.get(f"/orgs/{need('GITEA_ORG')}/teams").json()
        owners = next((t for t in teams if t["name"].lower() == "owners"), teams[0] if teams else None)
        if owners:
            g.put(f"/teams/{owners['id']}/members/{u}")
        print("  Gitea: account, member of the GITEA_ORG organisation (can see every repo)")
    except (httpx.HTTPError, KeyError, ValueError) as e:  # one system failing shouldn't stop the reset
        print(f"  Gitea: could not set up your account ({e})")

    try:
        key = _env(values, "REDMINE_API_KEY")
        rm = httpx.Client(base_url=REDMINE, headers={"X-Redmine-API-Key": key}, timeout=30)
        found = rm.get("/users.json", params={"name": u, "status": ""}).json().get("users", [])
        body = {"login": u, "firstname": ME["first_name"], "lastname": ME["last_name"], "mail": ME["email"], "password": pw,
                "admin": True, "must_change_passwd": False}
        if found:
            rm.put(f"/users/{found[0]['id']}.json", json={"user": body})
        else:
            rm.post("/users.json", json={"user": body}).raise_for_status()
        print("  Redmine: administrator account (can open every ticket)")
    except (httpx.HTTPError, KeyError, ValueError) as e:  # one system failing shouldn't stop the reset
        print(f"  Redmine: could not set up your account ({e})")

    try:
        tid, tsec = _env(values, "BOOKSTACK_TOKEN_ID"), _env(values, "BOOKSTACK_TOKEN_SECRET")
        bs = httpx.Client(base_url=f"{BOOKSTACK}/api", headers={"Authorization": f"Token {tid}:{tsec}"}, timeout=30)
        existing = [x for x in bs.get("/users", params={"filter[email]": ME["email"]}).json().get("data", [])]
        if existing:
            bs.put(f"/users/{existing[0]['id']}", json={"password": pw})
        else:
            bs.post("/users", json={"name": full, "email": ME["email"], "password": pw, "roles": [1]}
                    ).raise_for_status()
        print(f"  BookStack: admin account (log in with {ME['email']})")
    except (httpx.HTTPError, KeyError, ValueError) as e:  # one system failing shouldn't stop the reset
        print(f"  BookStack: could not set up your account ({e})")
    print(f"\n  Log in everywhere as {u} with DEMO_PASSWORD from .env (BookStack uses DEMO_EMAIL)")
    return {}


def gitea():
    step("Gitea: token (read and write repositories, so the coworker can open fix PRs)")
    r = httpx.post(f"{GITEA}/api/v1/users/{GITEA_ADMIN}/tokens", auth=(GITEA_ADMIN, ADMIN_PW), timeout=30,
                   json={"name": f"mck-{int(time.time())}",
                         "scopes": ["write:repository", "read:issue", "read:user", "read:organization"]})
    r.raise_for_status()
    return {"GITEA_TOKEN": r.json()["sha1"]}


def redmine():
    step("Redmine: API key")
    r = httpx.get(f"{REDMINE}/my/account.json", auth=(ADMIN_USER, ADMIN_PW), timeout=30)
    r.raise_for_status()
    return {"REDMINE_API_KEY": r.json()["user"]["api_key"]}


def bookstack():
    step("BookStack: API token (inserted in the wiki database)")
    token_id = secrets.token_hex(16)
    secret = secrets.token_hex(16)
    hashed = bcrypt.hashpw(secret.encode(), bcrypt.gensalt(12)).decode().replace("$2b$", "$2y$", 1)
    expires = (date.today() + timedelta(days=365)).isoformat()
    sql = ("INSERT INTO api_tokens (name, token_id, secret, user_id, expires_at, created_at, updated_at) "
           f"VALUES ('mission_control', '{token_id}', '{hashed}', 1, '{expires}', NOW(), NOW());")
    subprocess.run(COMPOSE + ["exec", "-T", "wiki-db", "mariadb", "-ubookstack", f"-p{need('WIKI_DB_PASSWORD')}",
                              "bookstack", "-e", sql], check=True)
    return {"BOOKSTACK_TOKEN_ID": token_id, "BOOKSTACK_TOKEN_SECRET": secret}


def write_env(values):
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    seen = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if key in values:
            out.append(f"{key}={values[key]}")
            seen.add(key)
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in values.items() if k not in seen]
    ENV_FILE.write_text("\n".join(out) + "\n")
    print(f"\n✓ wrote {ENV_FILE}")


if __name__ == "__main__":
    steps = {"mattermost": (mattermost, f"{MM}/api/v4/system/ping"), "gitea": (gitea, f"{GITEA}/api/healthz"),
             "redmine": (redmine, f"{REDMINE}/"), "bookstack": (bookstack, f"{BOOKSTACK}/login"),
             "me": (me, f"{MM}/api/v4/system/ping")}
    chosen = sys.argv[1:] or list(steps)
    unknown = [c for c in chosen if c not in steps]
    if unknown:
        sys.exit(f"unknown step {unknown}; choose from {list(steps)}")
    values = {}
    for name in chosen:
        wait_for(steps[name][1], name)
        values |= steps[name][0](values) if name == "me" else steps[name][0]()
    write_env(values)
