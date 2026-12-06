"""LLM judge for live runs: grades a coworker reply against what actually happened in the run (its trace).

The tool outputs in the trace are the ground truth; the rubric is in evals/prompts/judge.md. A step passes only if
every criterion passes. The judge model defaults to MODEL_SMART (override with JUDGE_MODEL in .env).
"""
import asyncio
import json
import time
from pathlib import Path

from core import config, observe
from core.llm import Claude

CRITERIA = ["grounded", "addresses_request", "follows_rules", "style"]
RUBRIC = (Path(__file__).resolve().parent / "prompts" / "judge.md").read_text()
MAX_OUTPUT = 2500
SCHEMA = {
    "type": "object",
    "properties": {c: {"type": "object", "properties": {"pass": {"type": "boolean"}, "reason": {"type": "string"}},
                       "required": ["pass", "reason"]} for c in CRITERIA},
    "required": CRITERIA,
}


def _clip(value, n=MAX_OUTPUT):
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return text if len(text) <= n else text[:n] + " …(truncated)"


def evidence(thread, message, run, replies, user="person"):
    """What the judge reads: the conversation, the guard verdict, every tool call with its output, the reply."""
    guard = next((e for e in run.get("trace", []) if e["kind"] == "guard"), {})
    calls = [e for e in run.get("trace", []) if e["kind"] == "tool"]
    tools = "\n\n".join(f"{i + 1}. {e['name']}({_clip(e.get('input', ''), 800)})\n"
                        f"   {'ok' if e.get('ok') else 'FAILED'}: {_clip(e.get('output') or e.get('error') or '')}"
                        for i, e in enumerate(calls)) or "(no tools were called)"
    earlier = "\n".join(thread) or "(none)"
    return (f"Thread before this message (oldest first):\n{earlier}\n\n"
            f"Message the coworker answered, from @{user}:\n{message}\n\n"
            f"Guardrail verdict: {guard.get('verdict', 'unknown')} ({guard.get('reason', '')})\n"
            f"Run status: {run.get('status')}\n\n"
            f"Tool calls, in order:\n{tools}\n\n"
            f"The coworker's reply:\n" + "\n---\n".join(replies or ["(no reply)"]))


def judge(thread, message, run, replies, user="person"):
    """Returns {"pass": bool, "criteria": {name: {"pass", "reason"}}, "cost": usd}."""
    model = config.env("JUDGE_MODEL") or config.MODEL_SMART
    meter = {"models": [], "trace": [], "t0": time.time()}   # collects the judge's own token usage
    token = observe._run.set(meter)
    try:
        out = asyncio.run(Claude().structured(model, RUBRIC, evidence(thread, message, run, replies, user), "judge",
                                              SCHEMA, max_tokens=2000))
    finally:
        observe._run.reset(token)
    criteria = {c: out.get(c) or {"pass": False, "reason": "no verdict"} for c in CRITERIA}
    return {"pass": all(v["pass"] for v in criteria.values()), "criteria": criteria,
            "cost": observe.cost(meter["models"])}
