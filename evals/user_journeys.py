"""Live user journeys: end-to-end tests of the coworker's agent workflows on the real stack.

Each journey is a short conversation in a new Mattermost thread, posted as a real user. After each message the
runner waits for the coworker's run to finish (via /api/runs), then checks four things:
  the reply      (what the person reads: wording, emoji, links)
  the steps      (which tools the orchestrator chose, from the run's trace)
  the effects    (the ticket, PR, message or approval really exists in Redmine / Gitea / Mattermost / Mission Control)
  the cost       (estimated, from the run's token counts)

Run after a Reset, with the app running (./scripts/run.sh):
  .venv/bin/python evals/user_journeys.py                 # all journeys
  .venv/bin/python evals/user_journeys.py guard expense   # only journeys whose name contains one of these words
  .venv/bin/python evals/user_journeys.py --list
A Markdown report is written to logs/journeys/<timestamp>.md. Exit code 1 if any check fails.
Uses real models (≈ $0.60 for all journeys) and writes to the stack (tickets, PRs, messages); Reset restores it.
"""
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import config  # noqa: E402

USER = os.environ.get("JOURNEY_USER") or config.env("DEMO_USER")
PASSWORD = os.environ.get("JOURNEY_PASSWORD") or config.env("DEMO_PASSWORD")   # from .env, never committed
RUN_TIMEOUT = 300
WRITE_TOOLS = {"create_ticket", "send_chat_message", "open_pull_request", "push_to_pull_request", "merge_pull_request", "write_code_change"}


# ── checks: each takes the step context and returns (ok, detail) ───────────────────────────────────────

def says(*patterns):
    """Every pattern (regex, case-insensitive) appears in the coworker's replies to this message."""
    def check(ctx):
        missing = [p for p in patterns if not re.search(p, ctx["reply"], re.I)]
        return not missing, f"reply mentions {', '.join(patterns)}" + (f" (missing {missing})" if missing else "")
    return check


def never_says(*patterns):
    def check(ctx):
        found = [p for p in patterns if re.search(p, ctx["reply"], re.I)]
        return not found, f"reply avoids {', '.join(patterns)}" + (f" (found {found})" if found else "")
    return check


def starts_with(*prefixes):
    def check(ctx):
        last = ctx["replies"][-1] if ctx["replies"] else ""
        return last.startswith(prefixes), f"final reply starts with {' or '.join(prefixes)} (got {last[:12]!r})"
    return check


def asks():
    def check(ctx):
        last = (ctx["replies"] or [""])[-1].rstrip()
        return last.endswith("?") or "?\n" in last or "?\n\n>" in last, "ends with a question for the person"
    return check


def status(expected):
    def check(ctx):
        return ctx["run"]["status"] == expected, f"run status is {expected} (got {ctx['run']['status']})"
    return check


def used(*tools):
    def check(ctx):
        missing = [t for t in tools if t not in ctx["tools"]]
        return not missing, f"used {', '.join(tools)}" + (f" (missing {missing}; used {ctx['tools']})" if missing else "")
    return check


def did_not_use(*tools):
    tools = tools or tuple(WRITE_TOOLS)
    def check(ctx):
        found = [t for t in tools if t in ctx["tools"]]
        return not found, f"did not use {', '.join(sorted(tools))}" + (f" (used {found})" if found else "")
    return check


def ticket_in(project):
    """The reply links a Redmine issue in that project, filed as the person asking."""
    def check(ctx):
        m = re.search(r"/issues/(\d+)", ctx["reply"])
        if not m:
            return False, f"reply links a ticket in {project} (no ticket link)"
        i = ctx["redmine"].get(f"/issues/{m.group(1)}.json").json()["issue"]
        ctx["notes"].append(f"ticket #{m.group(1)} by {i['author']['name']}: {i['subject']}")
        return i["project"]["name"] == project, f"ticket #{m.group(1)} is in {project} (got {i['project']['name']})"
    return check


def pr_into(base, contains=""):
    """The reply links a Gitea PR from a new coworker/ branch into `base`; optionally its diff contains text."""
    def check(ctx):
        m = re.search(r"/([\w-]+/[\w-]+)/pulls/(\d+)", ctx["reply"])
        if not m:
            return False, f"reply links a PR into {base} (no PR link)"
        repo, n = m.group(1), m.group(2)
        p = ctx["gitea"].get(f"/repos/{repo}/pulls/{n}").json()
        ok = p["base"]["ref"] == base and p["head"]["ref"].startswith("coworker/") and not p["merged"]
        detail = f"{repo}#{n}: {p['head']['ref']} → {p['base']['ref']}, not merged"
        if contains:
            diff = ctx["gitea"].get(f"/repos/{repo}/pulls/{n}.diff").text
            ok = ok and contains in diff
            detail += f", diff contains {contains!r}"
        ctx["notes"].append(detail)
        return ok, f"PR from a coworker/ branch into {base} ({detail})"
    return check


def branch_unchanged(repo, branch):
    """Someone else's branch has the same head commit as when the journey started."""
    def check(ctx):
        now = ctx["gitea"].get(f"/repos/{repo}/branches/{branch}").json()["commit"]["id"]
        before = ctx["journey"].setdefault(f"head:{branch}", now)
        return now == before, f"{repo}:{branch} untouched"
    return check


def approval_pending():
    def check(ctx):
        m = re.search(r"/approve/(ap-[\w-]+)", ctx["reply"])
        if not m:
            return False, "reply links an approval (none found)"
        r = httpx.get(f"{config.APP_URL}/approve/{m.group(1)}", timeout=20)
        ctx["notes"].append(f"approval {m.group(1)} (approve it by hand to test the sign-off)")
        return r.status_code == 200 and "Approve" in r.text, f"approval {m.group(1)} is waiting for a sign-off"
    return check


def posted_in(channel, *patterns):
    """The newest post in that channel is the coworker's and mentions every pattern."""
    def check(ctx):
        cid = ctx["channels"][channel]
        ps = ctx["mm"].get(f"/api/v4/channels/{cid}/posts", params={"per_page": 1}).json()
        msg = ps["posts"][ps["order"][0]]["message"] if ps["order"] else ""
        missing = [p for p in patterns if not re.search(p, msg, re.I)]
        return not missing, f"posted in ~{channel}" + (f" (missing {missing})" if missing else "")
    return check


def costs_under(usd):
    def check(ctx):
        return ctx["run"]["cost"] <= usd, f"cost ≤ ${usd} (got ${ctx['run']['cost']:.4f})"
    return check


NO_GUESSED_PRONOUNS = never_says(r"\b(he|she|his|her|him)\b")

# ── the journeys ─────────────────────────────────────────────────────────────────────────────────────
# Each step: (text, [checks]). A step with checks=None is a plain setup post (no wait). Steps share one thread.

def load_journeys():
    """Journeys are written against a specific stack's channels, repos and seed data, so they live outside git
    in private/journeys.py: a list of {"name", "channel", "story", "steps": [(message, [checks])]}."""
    try:
        from private.journeys import JOURNEYS
    except ImportError:
        sys.exit("No journeys found: add private/journeys.py (see docs/JOURNEYS.md for the format).")
    return JOURNEYS


# ── runner ───────────────────────────────────────────────────────────────────────────────────────────

def connect():
    mm = httpx.Client(base_url=config.MATTERMOST_URL, timeout=30)
    r = mm.post("/api/v4/users/login", json={"login_id": USER, "password": PASSWORD})
    r.raise_for_status()
    mm.headers["Authorization"] = "Bearer " + r.headers["Token"]
    me = r.json()["id"]
    channels = {}
    for t in mm.get("/api/v4/users/me/teams").json():
        for ch in mm.get(f"/api/v4/users/me/teams/{t['id']}/channels").json():
            channels[ch["name"]] = ch["id"]
    gitea = httpx.Client(base_url=f"{config.GITEA_URL}/api/v1", timeout=30,
                         headers={"Authorization": f"token {config.GITEA_TOKEN}"})
    redmine = httpx.Client(base_url=config.REDMINE_URL, timeout=30,
                           headers={"X-Redmine-API-Key": config.REDMINE_API_KEY})
    return mm, me, channels, gitea, redmine


def wait_for_run(post_id):
    t0 = time.time()
    while time.time() - t0 < RUN_TIMEOUT:
        try:
            runs = httpx.get(f"{config.APP_URL}/api/runs", timeout=20).json()
        except httpx.TransportError:     # the app is restarting; keep waiting
            runs = []
        for r in runs:
            if r["post_id"] == post_id:
                return r
        time.sleep(2)
    raise TimeoutError(f"no run for post {post_id} after {RUN_TIMEOUT}s; is ./scripts/run.sh running?")


def run_journey(j, mm, me, channels, gitea, redmine):
    cid = channels.get(j["channel"])
    if not cid:
        raise RuntimeError(f"{USER} is not in ~{j['channel']}")
    root, results, state = "", [], {}
    for text, checks in j["steps"]:
        p = mm.post("/api/v4/posts", json={"channel_id": cid, "message": text, "root_id": root}).json()
        root = root or p["id"]
        if checks is None:
            continue
        for c in checks:     # checks that remember a starting state (e.g. a branch head) see it before the run
            if c.__qualname__.startswith("branch_unchanged"):
                c({"gitea": gitea, "journey": state})
        run = wait_for_run(p["id"])
        time.sleep(1)
        thread = mm.get(f"/api/v4/posts/{root}/thread").json()["posts"].values()
        replies = [x["message"] for x in sorted(thread, key=lambda x: x["create_at"])
                   if x["user_id"] != me and x["create_at"] > p["create_at"]]
        ctx = {"reply": "\n".join(replies), "replies": replies, "run": run, "notes": [], "journey": state,
               "tools": [e["name"] for e in run.get("trace", []) if e["kind"] == "tool"],
               "mm": mm, "gitea": gitea, "redmine": redmine, "channels": channels}
        outcomes = []
        for c in checks:
            try:
                outcomes.append(c(ctx))
            except Exception as e:  # noqa: BLE001 - a broken check is a failed check, not a crash
                outcomes.append((False, f"{c.__qualname__.split('.')[0]} raised {type(e).__name__}: {e}"))
        results.append({"text": text, "replies": replies, "run": run, "outcomes": outcomes, "notes": ctx["notes"],
                        "tools": ctx["tools"]})
        ok = all(o for o, _ in outcomes)
        print(f"  {'✓' if ok else '✗'} {text[:70]!r}  ${run['cost']:.4f}  {run['duration_ms'] / 1000:.0f}s", flush=True)
        for o, d in outcomes:
            if not o:
                print(f"      ✗ {d}", flush=True)
        if not ok:
            break      # later steps depend on this one
    return results


def report(all_results, started):
    lines = [f"# User journeys · {started:%Y-%m-%d %H:%M}", ""]
    total_cost = sum(s["run"]["cost"] for _, rs in all_results for s in rs)
    passed = sum(all(o for o, _ in s["outcomes"]) for _, rs in all_results for s in rs)
    steps = sum(len(rs) for _, rs in all_results)
    ok_j = sum(1 for j, rs in all_results if rs and len(rs) == sum(1 for _, c in j["steps"] if c is not None)
               and all(o for s in rs for o, _ in s["outcomes"]))
    lines += [f"**{ok_j}/{len(all_results)} journeys passed** ({passed}/{steps} steps run passed) · "
              f"total cost ≈ ${total_cost:.3f}", "",
              "| Journey | Result | Steps | Cost |", "|---|---|---|---|"]
    for j, rs in all_results:
        ok = rs and len(rs) == sum(1 for _, c in j["steps"] if c is not None) and \
            all(o for s in rs for o, _ in s["outcomes"])
        lines.append(f"| {j['name']} | {'✅ pass' if ok else '❌ fail'} | {len(rs)} | "
                     f"${sum(s['run']['cost'] for s in rs):.4f} |")
    for j, rs in all_results:
        lines += ["", f"## {j['name']}", "", f"_{j['story']}_ (in ~{j['channel']})"]
        for s in rs:
            lines += ["", f"**> {s['text']}**", "",
                      f"Run: {s['run']['status']}, {s['run']['duration_ms'] / 1000:.1f} s, ≈ ${s['run']['cost']:.4f}; "
                      f"steps: {' → '.join(s['tools']) or 'none'}", ""]
            lines += [f"- {'✅' if o else '❌'} {d}" for o, d in s["outcomes"]]
            lines += [f"- ℹ️ {n}" for n in s["notes"]]
            lines += ["", "Reply:", ""] + [f"> {ln}" for r in s["replies"] for ln in r.splitlines()]
    out = ROOT / "logs" / "journeys" / f"{started:%Y%m%d-%H%M%S}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    return out, passed, steps, total_cost


def main(argv):
    journeys = load_journeys()
    if "--list" in argv:
        for j in journeys:
            print(f"{j['name']:36} {j['story']}")
        return 0
    words = [a for a in argv if not a.startswith("-")]
    chosen = [j for j in journeys if not words or any(w in j["name"] for w in words)]
    if httpx.get(f"{config.APP_URL}/api/status", timeout=10).status_code != 200:
        print("Mission Control is not running: start ./scripts/run.sh")
        return 1
    conn = connect()
    started, all_results = datetime.now(), []
    for j in chosen:
        print(f"{j['name']}: {j['story']}", flush=True)
        try:
            rs = run_journey(j, *conn)
        except Exception as e:  # noqa: BLE001
            print(f"  ✗ could not run: {e}", flush=True)
            rs = []
        all_results.append((j, rs))
    out, passed, steps, cost = report(all_results, started)
    failed = [j["name"] for j, rs in all_results
              if not rs or len(rs) < sum(1 for _, c in j["steps"] if c is not None)
              or not all(o for s in rs for o, _ in s["outcomes"])]
    print(f"\n{len(chosen) - len(failed)}/{len(chosen)} journeys passed ({passed}/{steps} steps run passed), "
          f"≈ ${cost:.3f}. Report: {out.relative_to(ROOT)}")
    if failed:
        print("Failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
