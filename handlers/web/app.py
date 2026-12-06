"""Mission Control: FastAPI dashboard + the coworker's Mattermost listener, in one process.

Run:  .venv/bin/uvicorn handlers.web.app:app --host 127.0.0.1 --port 8000   (or ./scripts/run.sh)
Opening or refreshing a page never calls the model.
"""
import asyncio
import hashlib
import hmac
import logging
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from dotenv import dotenv_values
from fastapi import FastAPI, HTTPException, Request
from urllib.parse import parse_qs
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from core import config, observe, store
from core.llm import NoModel, make_llm
from main_agent.agent import Agent
from tools.client import MCPTools
from tools.gitea import client as gitea
from tools.redmine import client as redmine

HERE = Path(__file__).resolve().parent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app")
status = {"listener": "off", "model": "not configured", "tools": []}
seeding = []  # keeps the rebuild task alive
live = {}  # the running MCP session, so the reset button can re-seed the demo


@asynccontextmanager
async def lifespan(_app):
    store.init()
    listener = None
    async with MCPTools() as tools:
        live["tools"] = tools
        if SEED_MARKER.exists():   # first start after a reset: rebuild the demo card
            SEED_MARKER.unlink()
            try:
                from private.seed_demo import seed   # local demo cards for the local stack; not in git
            except ImportError:
                seed = None

            async def rebuild():
                if not seed:
                    return
                try:
                    await seed(tools, say=lambda *a: log.info("seed: %s", " ".join(map(str, a))))
                except Exception:  # noqa: BLE001
                    log.warning("demo seed failed", exc_info=True)
            seeding.append(asyncio.create_task(rebuild()))
        status["tools"] = sorted(t.name for t in (await tools.session.list_tools()).tools)
        llm = make_llm()
        status["model"] = "not configured" if isinstance(llm, NoModel) else f"{config.MODEL_FAST} / {config.MODEL_SMART}"
        if config.MATTERMOST_BOT_TOKEN:
            from handlers.chat.listener import Mattermost
            mm = Mattermost()
            try:
                await mm.start()
                live["mm"] = mm
                agent = Agent(tools, llm, mm.reply)
                listener = asyncio.create_task(mm.listen(agent.handle))
                status["listener"] = f"@{mm.me['username']}"
            except Exception as e:  # noqa: BLE001
                status["listener"] = f"unavailable: {e}"
                log.warning("Mattermost listener not started: %s", e)
        yield
        if listener:
            listener.cancel()


app = FastAPI(title="Mission Control", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


def when(iso):
    try:
        d = datetime.fromisoformat(iso).astimezone()
        return d.strftime("%-d %b, %H:%M")
    except (TypeError, ValueError):
        return iso or ""


templates.env.filters["when"] = when
templates.env.filters["verdict"] = lambda v: {"supported": "Supported", "conflicts": "Conflicts",
                                              "insufficient_evidence": "Not enough evidence"}.get(v, v)


def review_state(review, feature, pr):
    if not review:
        return "none"
    if review["definition_version"] < feature["version"]:
        return "recheck"
    if pr.get("head_sha") and pr["head_sha"] != review["commit_sha"]:
        return "recheck"
    return "current"


def feature_view(fid):
    f = store.get_feature(fid)
    if not f:
        return None
    srcs = store.sources_for(fid)
    reviews = store.reviews_for(fid)

    def pr_view(s):
        repo, _, n = s["native_id"].partition("#")
        live = gitea.get_pr(repo, int(n))
        latest = next((r for r in reviews if r["repo"] == repo and r["pr_number"] == int(n)), None)
        return {"key": s["native_id"], "url": s["url"], "title": live.get("title") or s["title"], "live": live,
                "review": latest, "state": review_state(latest, f, live)}

    tickets = []
    for t in [s for s in srcs if s["kind"] == "ticket"]:
        tickets.append({"id": t["native_id"], "url": t["url"], "title": t["title"],
                        "live": redmine.get_issue(t["native_id"]),
                        "prs": [pr_view(p) for p in srcs if p["kind"] == "pr" and p["parent_id"] == t["id"]]})
    loose_prs = [pr_view(p) for p in srcs if p["kind"] == "pr" and not p["parent_id"]]
    criteria = store.criteria_for(fid)
    all_prs = loose_prs + [p for t in tickets for p in t["prs"]]
    return {
        "feature": f,
        "active": [c for c in criteria if c["status"] == "active"],
        "superseded": [c for c in criteria if c["status"] != "active"],
        "tickets": tickets,
        "loose_prs": loose_prs,
        "needs_recheck": sum(p["state"] == "recheck" for p in all_prs),
        "n_prs": len(all_prs),
        "docs": [s for s in srcs if s["kind"] == "doc"],
        "threads": [s for s in srcs if s["kind"] == "thread"],
        "repos": [s for s in srcs if s["kind"] == "repo"],
        "reviews": reviews,
        "activity": store.activity_for(fid),
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    areas = {}
    for f in store.list_features():
        areas.setdefault(f["area"], []).append(feature_view(f["id"]))
    return templates.TemplateResponse(request, "index.html", {"areas": areas, "status": status,
                                                              "stamp": store.state_stamp()})


@app.get("/features/{fid}", response_class=HTMLResponse)
def feature(request: Request, fid: str):
    v = feature_view(fid)
    if not v:
        raise HTTPException(404, "No feature with that id")
    return templates.TemplateResponse(request, "feature.html", {**v, "status": status, "stamp": store.state_stamp(),
                                                                "mm_url": config.MATTERMOST_URL})


RUN_STATUS = {"ok": "Done", "error": "Failed", "needs_input": "Asked a question"}


def run_text(r, names):
    """A run as plain text, the same content /runs shows (for the Copy button, to paste into a bug report)."""
    head = [f"@{r['user']}", when(r["created_at"]), f"{(r['duration_ms'] or 0) / 1000:.1f} s"]
    if r["tokens"]:
        head.append(f"{r['tokens']:,} tokens")
    out = [f"“{r['text']}”" + (f" · {names.get(r['feature_id'], r['feature_id'])}" if r["feature_id"] else ""),
           " · ".join(head) + f" · {RUN_STATUS.get(r['status'], r['status'])}"]
    if r["post_id"]:
        out.append(f"Thread: {config.MATTERMOST_URL}/_redirect/pl/{r['post_id']}")
    if r["error"]:
        out.append(f"Error: {r['error']}")
    for e in r["trace"]:
        k = e["kind"]
        if k == "context":
            out += ["", f"Context · what the orchestrator was given · {e['at_ms']} ms", e["text"]]
        elif k == "model" and e["step"] == "orchestrator":
            out += ["", f"Think · {e['model']} · {e['tokens_in']:,} in, {e['tokens_out']:,} out, {e['ms']} ms"
                        f" · {e['at_ms']} ms"]
            if e.get("text") and e.get("calls"):
                out.append(e["text"])
            if "calls" in e:
                out.append(f"Chose: {', '.join(e['calls']) if e['calls'] else 'answer'}")
        elif k == "model":
            out.append(f"  Worker · {e['model']} {e['step']} · {e['tokens_in']:,} in, {e['tokens_out']:,} out, {e['ms']} ms")
        elif k == "tool":
            ms = f"{e['ms']} ms" if "ms" in e else "did not finish"
            out += ["", f"Tool · {e['name']} · {ms}{', failed' if e.get('ok') is False else ''} · {e['at_ms']} ms",
                    "Input:", e["input"]]
            if "output" in e:
                out += ["Error:" if e.get("ok") is False else "Output:", e["output"]]
        elif k == "mcp":
            out.append(f"  MCP · {e['name']} · {e['ms']} ms{'' if e['ok'] else ', failed'}")
        elif k == "answer":
            out += ["", f"Answer · final reply · {e['at_ms']} ms", e["text"]]
    if not r["trace"]:
        if r["tools"]:
            out += ["", "Steps: " + " → ".join(t["name"] for t in r["tools"])]
        out += [f"  {m['model']} {m['step']} · {m['in']:,} in, {m['out']:,} out, {m['ms']} ms" for m in r["models"]]
    if r["replies"]:
        out += ["", f"Posted in the thread ({len(r['replies'])}):"] + [t for t in r["replies"]]
    return "\n".join(out)


@app.get("/runs", response_class=HTMLResponse)
def runs(request: Request):
    rows = [observe.parse(r) for r in store.recent_runs(60)]
    names = {f["id"]: f["name"] for f in store.list_features()}
    for r in rows:
        r["copy_text"] = run_text(r, names)
    return templates.TemplateResponse(request, "runs.html", {"runs": rows, "names": names, "status": status,
                                                             "stamp": store.state_stamp()})


reset_state = {"running": False, "step": "", "error": None}
SEED_MARKER = Path(config.DB_PATH).parent / ".seed_on_start"


def _run(cmd, env_extra=None):
    out = subprocess.run(cmd, cwd=config.ROOT, capture_output=True, text=True,
                         env={**os.environ, "DOCKER_DEFAULT_PLATFORM": "linux/amd64", **(env_extra or {})})
    log.info("reset: %s -> %s\n%s", " ".join(cmd[:4]), out.returncode, (out.stdout + out.stderr)[-1500:])
    if out.returncode:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {(out.stderr or out.stdout)[-300:]}")


def _full_reset():
    """Chat, Gitea, Redmine and the docs back to the original seed data, Mission Control empty, then restart."""
    compose = ["docker", "compose", "-p", config.env("STACK_PROJECT", "coworker"), "-f", config.env("STACK_COMPOSE_FILE")]
    try:
        reset_state["step"] = "Wiping chat, Gitea, Redmine and docs"
        _run([*compose, "down", "-v"])
        reset_state["step"] = "Restoring the original data (a few minutes)"
        _run([*compose, "up", "-d", "--wait"])
        reset_state["step"] = "Setting up the coworker again"
        _run([sys.executable, str(config.ROOT / "scripts" / "provision.py")])
        reset_state["step"] = "Clearing Mission Control"
        store.reset()
        SEED_MARKER.parent.mkdir(parents=True, exist_ok=True)
        SEED_MARKER.write_text("1")
        reset_state["step"] = "Restarting"
        time.sleep(1)  # let the page read this step
        os.environ.update({k: v for k, v in dotenv_values(config.ROOT / ".env").items() if v is not None})
        os.execv(sys.executable, [sys.executable, *sys.argv])   # new tokens (execv keeps os.environ, so it is refreshed above), rebuild the demo cards
    except Exception as e:  # noqa: BLE001
        log.warning("reset failed", exc_info=True)
        reset_state.update(running=False, error=str(e)[:300])


@app.post("/reset")
def reset():
    """Back to the baseline: the whole local stack and Mission Control (takes a few minutes)."""
    if reset_state["running"]:
        return JSONResponse({"ok": False, "error": "A reset is already running"}, status_code=409)
    reset_state.update(running=True, step="Starting", error=None)
    threading.Thread(target=_full_reset, daemon=True).start()
    return {"ok": True}


@app.get("/api/reset")
def reset_progress():
    return reset_state


@app.get("/api/runs")
def runs_json():
    return [observe.parse(r) for r in store.recent_runs(60)]


@app.get("/api/stamp")
def stamp():
    return JSONResponse({"stamp": store.state_stamp()})


@app.get("/api/status")
def health():
    return status


# ── reports (data analysis shared in chat) ──────────────────────────────────

@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request):
    return templates.TemplateResponse(request, "reports.html", {"reports": store.recent_reports(), "status": status,
                                                                "stamp": store.state_stamp()})


@app.get("/reports/{rid}", response_class=HTMLResponse)
def report(request: Request, rid: str):
    r = store.get_report(rid)
    if not r:
        raise HTTPException(404, "No report with that id")
    top = max([g["count"] for g in r["payload"]["groups"]] or [1])
    return templates.TemplateResponse(request, "report.html", {"r": r, "p": r["payload"], "top": top,
                                                               "status": status, "stamp": store.state_stamp()})


# ── second layer: approvals behind a (simulated) company SSO sign-in ───────

SSO_COOKIE = "foo_sso"
SSO_MINUTES = 15          # sign-ins for approvals are short-lived on purpose
APPROVAL_MINUTES = 60
_sso_key = os.urandom(32)  # new on every start: restarting the app signs everyone out


def _sign(user, ts):
    return hmac.new(_sso_key, f"{user}|{ts}".encode(), hashlib.sha256).hexdigest()


def sso_user(request: Request):
    raw = request.cookies.get(SSO_COOKIE, "")
    try:
        user, ts, sig = raw.split("|")
        if hmac.compare_digest(sig, _sign(user, ts)) and time.time() - int(ts) < SSO_MINUTES * 60:
            return user
    except ValueError:
        pass
    return None


def _expired(a):
    created = datetime.fromisoformat(a["created_at"])
    return a["state"] == "pending" and (datetime.now(created.tzinfo) - created).total_seconds() > APPROVAL_MINUTES * 60


@app.get("/approve/{aid}", response_class=HTMLResponse)
def approval_page(request: Request, aid: str):
    a = store.get_approval(aid)
    if not a:
        raise HTTPException(404, "No approval with that id")
    return templates.TemplateResponse(request, "approve.html", {
        "a": a, "p": a["payload"], "user": sso_user(request), "expired": _expired(a), "status": status,
        "own_request": request.query_params.get("error") == "own",
        "stamp": store.state_stamp(), "mm_url": config.MATTERMOST_URL})


@app.post("/approve/{aid}")
async def approval_decide(request: Request, aid: str):
    decision = (await _form(request)).get("decision", "")
    user = sso_user(request)
    if not user:
        return RedirectResponse(f"/sso?next=/approve/{aid}", status_code=303)
    a = store.get_approval(aid)
    if not a or _expired(a) or a["state"] != "pending":
        return RedirectResponse(f"/approve/{aid}", status_code=303)
    approve = decision == "approve"
    if approve and user.lower() == (a["requested_by"] or "").lower():
        return RedirectResponse(f"/approve/{aid}?error=own", status_code=303)   # someone else must sign off
    if not store.decide_approval(aid, "approved" if approve else "rejected", user):
        return RedirectResponse(f"/approve/{aid}", status_code=303)
    log.info("approval %s %s by %s", aid, "approved" if approve else "declined", user)
    if approve:
        try:
            r = await live["tools"].call("execute_approval", approval_id=aid)
            text = f"✅ @{user} approved it: {r['result']}. [{a['payload']['repo']}#{a['payload']['number']}]({r['url']})"
        except Exception as e:  # noqa: BLE001
            text = f"⚠️ @{user} approved it, but it failed: {str(e)[:200]}"
    else:
        text = f"@{user} declined: {a['title']}. Nothing was changed."
    await _tell_thread(a, text)
    return RedirectResponse(f"/approve/{aid}", status_code=303)


async def _form(request):
    """Small urlencoded form parser (avoids the python-multipart dependency)."""
    return {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}


async def _tell_thread(a, text):
    mm = live.get("mm")
    if not (mm and a["channel_id"] and a["root_id"]):
        return
    from main_agent.context import Message
    try:
        await mm.reply(Message(post_id=a["root_id"], root_id=a["root_id"], channel_id=a["channel_id"],
                               team_name=a["team"] or "", user="", text=""), text)
    except Exception:  # noqa: BLE001
        log.warning("could not post the approval outcome to chat", exc_info=True)


@app.get("/sso", response_class=HTMLResponse)
def sso_page(request: Request, next: str = "/"):
    return templates.TemplateResponse(request, "sso.html", {"next": next if next.startswith("/") else "/",
                                                            "error": None, "username": ""})


@app.post("/sso")
async def sso_login(request: Request):
    """Simulated identity provider: the user must exist in Mattermost; any password is accepted and nothing is kept."""
    f = await _form(request)
    username, password, next = f.get("username", "").strip().lstrip("@").lower(), f.get("password", ""), f.get("next", "/")
    ok = False
    mm = live.get("mm")
    if mm and username:
        r = await mm.http.get(f"/users/username/{username}")
        ok = r.status_code == 200 and not r.json().get("is_bot")
    if not ok or not password:
        return templates.TemplateResponse(request, "sso.html", {
            "next": next, "username": username, "error": "Unknown user, or no password entered."}, status_code=401)
    resp = RedirectResponse(next if next.startswith("/") else "/", status_code=303)
    ts = str(int(time.time()))
    resp.set_cookie(SSO_COOKIE, f"{username}|{ts}|{_sign(username, ts)}", max_age=SSO_MINUTES * 60,
                    httponly=True, samesite="lax")
    return resp


@app.post("/sso/logout")
async def sso_logout(request: Request):
    next = (await _form(request)).get("next", "/")
    resp = RedirectResponse(next if next.startswith("/") else "/", status_code=303)
    resp.delete_cookie(SSO_COOKIE)
    return resp
