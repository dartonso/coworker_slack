"""Check every source system answers with the provisioned credentials."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import httpx  # noqa: E402

from core import config as c  # noqa: E402

ok = True


def check(name, fn):
    global ok
    try:
        print(f"✓ {name}: {fn()}")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"✗ {name}: {e}")


def mm():
    r = httpx.get(f"{c.MATTERMOST_URL}/api/v4/users/me", headers={"Authorization": f"Bearer {c.MATTERMOST_BOT_TOKEN}"})
    r.raise_for_status()
    return f"logged in as @{r.json()['username']}"


def gitea():
    h = {"Authorization": f"token {c.GITEA_TOKEN}"}
    repos = httpx.get(f"{c.GITEA_URL}/api/v1/repos/search", headers=h, params={"limit": 50})
    repos.raise_for_status()
    names = [r["full_name"] for r in repos.json()["data"]]
    assert names, "the token sees no repositories"
    for name in names:   # the first repo with a pull request: read it and its diff
        prs = httpx.get(f"{c.GITEA_URL}/api/v1/repos/{name}/pulls", headers=h, params={"state": "all", "limit": 1})
        prs.raise_for_status()
        if prs.json():
            n = prs.json()[0]["number"]
            diff = httpx.get(f"{c.GITEA_URL}/api/v1/repos/{name}/pulls/{n}.diff", headers=h)
            diff.raise_for_status()
            return f"{len(names)} repos; {name}#{n} diff {len(diff.text)} bytes"
    return f"{len(names)} repos, no pull requests"


def redmine():
    h = {"X-Redmine-API-Key": c.REDMINE_API_KEY}
    p = httpx.get(f"{c.REDMINE_URL}/projects/eng.json", headers=h)
    p.raise_for_status()
    t = httpx.get(f"{c.REDMINE_URL}/trackers.json", headers=h).json()["trackers"]
    return f"project '{p.json()['project']['name']}', trackers {[x['name'] for x in t]}"


def bookstack():
    h = {"Authorization": f"Token {c.BOOKSTACK_TOKEN_ID}:{c.BOOKSTACK_TOKEN_SECRET}"}
    r = httpx.get(f"{c.BOOKSTACK_URL}/api/pages/46", headers=h)
    r.raise_for_status()
    return f"page '{r.json()['name']}', updated {r.json()['updated_at']}"


def claude():
    if not c.model_configured():
        return "no key yet (placeholder) — fine for now"
    import asyncio

    from core.llm import Claude
    schema = {"type": "object", "properties": {"reply": {"type": "string"}}, "required": ["reply"]}
    out = {}
    for model in (c.MODEL_FAST, c.MODEL_SMART):
        r = asyncio.run(Claude().structured(model, "Answer briefly.", "Set reply to the word pong.", "smoke", schema, 50))
        out[model] = r["reply"]
    return ", ".join(f"{m} says {v!r}" for m, v in out.items())


for n, f in [("Mattermost", mm), ("Gitea", gitea), ("Redmine", redmine), ("BookStack", bookstack), ("Claude", claude)]:
    check(n, f)
sys.exit(0 if ok else 1)
