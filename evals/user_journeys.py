"""Live user journeys: end-to-end conversations with the coworker on the real stack, graded by an LLM judge.

A journey is a short conversation in a new chat thread, posted as a real user. Each step is only:
  (message, expected_tools)
After each message the runner waits for the coworker's run to finish (via /api/runs), then checks:
  tools   every expected tool was called, and no write tool that wasn't expected (no write before a yes)
  judge   an LLM judge grades the reply against the run's trace (evals/judge.py, rubric in evals/prompts/judge.md):
          grounded, addresses the request, follows the rules, style
A step whose expected_tools is None is a plain setup post (no wait, no checks). Steps share one thread.

Run after a Reset, with the app running (./scripts/run.sh):
  .venv/bin/python evals/user_journeys.py                 # all journeys
  .venv/bin/python evals/user_journeys.py guard expense   # only journeys whose name contains one of these words
  .venv/bin/python evals/user_journeys.py --list
A Markdown report is written to logs/journeys/<timestamp>.md. Exit code 1 if any step fails.
Uses real models (the coworker and the judge) and writes to the stack (tickets, PRs, messages); Reset restores it.
"""
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import config  # noqa: E402
from evals.judge import judge  # noqa: E402

USER = os.environ.get("JOURNEY_USER") or config.env("DEMO_USER")
PASSWORD = os.environ.get("JOURNEY_PASSWORD") or config.env("DEMO_PASSWORD")   # from .env, never committed
RUN_TIMEOUT = 300
WRITE_TOOLS = {"create_ticket", "send_chat_message", "write_doc_page", "open_pull_request", "push_to_pull_request",
               "merge_pull_request", "write_code_change"}


def load_journeys():
    """Journeys are written against a specific stack's channels, repos and seed data, so they live outside git
    in private/journeys.py: a list of {"name", "channel", "story", "steps": [(message, expected_tools)]}."""
    try:
        from private.journeys import JOURNEYS
    except ImportError:
        sys.exit("No journeys found: add private/journeys.py (see docs/JOURNEYS.md for the format).")
    return JOURNEYS


def check_tools(expected, calls):
    """Every expected tool was called; no write tool wrote anything that wasn't expected.

    calls: the run's tool events. A write tool that only saved a draft (nothing written yet) is not a write."""
    used = [c["name"] for c in calls]
    wrote = {c["name"] for c in calls if c["name"] in WRITE_TOOLS and '"draft_saved": true' not in (c.get("output") or "")}
    missing = [t for t in expected if t not in used]
    extra_writes = sorted(wrote - set(expected))
    problems = ([f"missing {', '.join(missing)}"] if missing else []) + \
               ([f"unexpected write {', '.join(extra_writes)}"] if extra_writes else [])
    return not problems, "; ".join(problems) or "as expected"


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
    return mm, me, channels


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


def run_journey(j, mm, me, channels):
    cid = channels.get(j["channel"])
    if not cid:
        raise RuntimeError(f"the journey user is not in ~{j['channel']}")
    root, results, thread = "", [], []
    for text, expected in j["steps"]:
        p = mm.post("/api/v4/posts", json={"channel_id": cid, "message": text, "root_id": root}).json()
        root = root or p["id"]
        if expected is None:
            thread.append(f"@{USER}: {text}")
            continue
        run = wait_for_run(p["id"])
        time.sleep(1)
        posts = mm.get(f"/api/v4/posts/{root}/thread").json()["posts"].values()
        replies = [x["message"] for x in sorted(posts, key=lambda x: x["create_at"])
                   if x["user_id"] != me and x["create_at"] > p["create_at"]]
        calls = [e for e in run.get("trace", []) if e["kind"] == "tool"]
        used = [e["name"] for e in calls]
        tools_ok, tools_detail = check_tools(expected, calls)
        try:
            verdict = judge(thread, text, run, replies, USER)
        except Exception as e:  # noqa: BLE001 - a judge that can't answer is a failed step, not a crash
            verdict = {"pass": False, "cost": 0.0, "criteria": {"judge": {"pass": False, "reason": f"{type(e).__name__}: {e}"}}}
        ok = tools_ok and verdict["pass"]
        results.append({"text": text, "expected": expected, "used": used, "tools_ok": tools_ok,
                        "tools_detail": tools_detail, "judge": verdict, "replies": replies, "run": run, "ok": ok})
        print(f"  {'✓' if ok else '✗'} {text[:70]!r}  ${run['cost']:.4f} (+ judge ${verdict['cost']:.4f})  "
              f"{run['duration_ms'] / 1000:.0f}s", flush=True)
        if not tools_ok:
            print(f"      ✗ tools: {tools_detail} (used {' → '.join(used) or 'none'})", flush=True)
        for name, c in verdict["criteria"].items():
            if not c["pass"]:
                print(f"      ✗ {name}: {c['reason']}", flush=True)
        thread += [f"@{USER}: {text}"] + [f"@coworker: {r}" for r in replies]
        if not ok:
            break      # later steps depend on this one
    return results


def _complete(j, rs):
    return len(rs) == sum(1 for _, e in j["steps"] if e is not None) and all(s["ok"] for s in rs)


def report(all_results, started):
    run_cost = sum(s["run"]["cost"] for _, rs in all_results for s in rs)
    judge_cost = sum(s["judge"]["cost"] for _, rs in all_results for s in rs)
    passed = sum(s["ok"] for _, rs in all_results for s in rs)
    steps = sum(len(rs) for _, rs in all_results)
    ok_j = sum(_complete(j, rs) for j, rs in all_results)
    lines = [f"# User journeys · {started:%Y-%m-%d %H:%M}", "",
             f"**{ok_j}/{len(all_results)} journeys passed** ({passed}/{steps} steps run passed) · "
             f"coworker ≈ ${run_cost:.3f} · judge ≈ ${judge_cost:.3f}", "",
             "| Journey | Result | Steps | Cost |", "|---|---|---|---|"]
    for j, rs in all_results:
        lines.append(f"| {j['name']} | {'✅ pass' if _complete(j, rs) else '❌ fail'} | {len(rs)} | "
                     f"${sum(s['run']['cost'] for s in rs):.4f} |")
    for j, rs in all_results:
        lines += ["", f"## {j['name']}", "", f"_{j['story']}_ (in ~{j['channel']})"]
        for s in rs:
            lines += ["", f"**> {s['text']}**", "",
                      f"Run: {s['run']['status']}, {s['run']['duration_ms'] / 1000:.1f} s, ≈ ${s['run']['cost']:.4f}", "",
                      f"- {'✅' if s['tools_ok'] else '❌'} tools: expected {', '.join(s['expected']) or 'none'}; "
                      f"used {' → '.join(s['used']) or 'none'} ({s['tools_detail']})"]
            lines += [f"- {'✅' if c['pass'] else '❌'} {name}: {c['reason']}" for name, c in s["judge"]["criteria"].items()]
            lines += ["", "Reply:", ""] + [f"> {ln}" for r in s["replies"] for ln in r.splitlines()]
    out = ROOT / "logs" / "journeys" / f"{started:%Y%m%d-%H%M%S}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    return out, passed, steps, run_cost, judge_cost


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
    out, passed, steps, run_cost, judge_cost = report(all_results, started)
    failed = [j["name"] for j, rs in all_results if not _complete(j, rs)]
    print(f"\n{len(chosen) - len(failed)}/{len(chosen)} journeys passed ({passed}/{steps} steps run passed), "
          f"coworker ≈ ${run_cost:.3f}, judge ≈ ${judge_cost:.3f}. Report: {out.relative_to(ROOT)}")
    if failed:
        print("Failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
