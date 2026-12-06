"""Run-level observability: one record per coworker run (tools, model calls, timing, outcome) plus a trace.

The trace is the run in order: the context the orchestrator got, each model step (what it said and which tools
it chose), each tool call with its input and output, the MCP and worker calls made inside it, and the final answer.
"""
import contextvars
import json
import time

from core import config
from core import store

_run = contextvars.ContextVar("run", default=None)
MAX_TEXT = 3000   # per input/output in the trace, so a run stays a few tens of KB


def _clip(value):
    text = value if isinstance(value, str) else json.dumps(value, default=str, indent=1, ensure_ascii=False)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + f"\n… ({len(text) - MAX_TEXT:,} more characters)"


def start(post_id, user, text):
    run = {"post_id": post_id, "user": user, "text": (text or "")[:300], "intent": None, "feature_id": None,
           "tools": [], "models": [], "trace": [], "t0": time.time()}
    return run, _run.set(run)


def note(**fields):
    run = _run.get()
    if run:
        run.update({k: v for k, v in fields.items() if v is not None})


def event(kind, **fields):
    """Append one trace event; returns it so it can be completed later (e.g. a tool's output)."""
    run = _run.get()
    if run is None:
        return {}
    ev = {"kind": kind, "at_ms": int((time.time() - run["t0"]) * 1000), **fields}
    run["trace"].append(ev)
    return ev


def context(text):
    event("context", text=_clip(text))


def tool_start(name, args):
    return event("tool", name=name, input=_clip(args), t=time.time())


def tool_end(ev, output=None, error=None):
    if not ev:
        return
    ev["ms"] = int((time.time() - ev.pop("t")) * 1000)
    ev["ok"] = error is None
    ev["output"] = _clip(output) if error is None else str(error)[:MAX_TEXT]


def decision(text, calls):
    """What the orchestrator said and chose in its last model call."""
    run = _run.get()
    if run:
        last = next((e for e in reversed(run["trace"]) if e["kind"] == "model"), None)
        if last is not None:
            last.update(text=_clip(text) if text else "", calls=calls)


def answer(text):
    event("answer", text=text)


def tool(name, ms, ok):
    run = _run.get()
    if run:
        run["tools"].append({"name": name, "ms": ms, "ok": ok})
        event("mcp", name=name, ms=ms, ok=ok)


def model(model_name, step, tokens_in, tokens_out, ms):
    run = _run.get()
    if run:
        run["models"].append({"model": model_name, "step": step, "in": tokens_in, "out": tokens_out, "ms": ms})
        event("model", model=model_name, step=step, tokens_in=tokens_in, tokens_out=tokens_out, ms=ms)


def reply(text):
    run = _run.get()
    if run is not None:
        run.setdefault("replies", []).append(text[:4000])


def finish(run, token, status, error=None):
    run["duration_ms"] = int((time.time() - run["t0"]) * 1000)
    for ev in run["trace"]:
        ev.pop("t", None)   # a tool that never finished
    store.save_run(run, status, error)
    _run.reset(token)


def cost(models):
    """Estimated USD for a run's model calls, at list prices (no caching discounts)."""
    total = 0.0
    for m in models:
        tier = next((k for k in config.PRICES if k in m["model"]), "sonnet")
        p_in, p_out = config.PRICES[tier]
        total += m["in"] / 1e6 * p_in + m["out"] / 1e6 * p_out
    return total


def parse(row):
    row = dict(row)
    row["tools"] = json.loads(row["tools"])
    row["models"] = json.loads(row["models"])
    row["replies"] = json.loads(row.get("replies") or "[]")
    row["trace"] = json.loads(row.get("trace") or "[]")
    row["tokens"] = sum(m["in"] + m["out"] for m in row["models"])
    row["cost"] = cost(row["models"])
    return row
