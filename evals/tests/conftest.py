import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MCK_FAKE_SOURCES", "1")
    monkeypatch.setenv("MCK_FAKE_DIR", str(tmp_path))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    from core import config, store
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    from evals.tests.fakes import install
    install(setattr=monkeypatch.setattr)   # restored after each test
    store.init()
    yield tmp_path


class FakeLLM:
    """Returns canned structured outputs per tool name; records what it was asked."""

    def __init__(self, script=None, **outputs):
        self.outputs = outputs
        self.calls = []
        self.script = list(script or [])   # orchestrator turns: {"calls": [(tool, input)], "text": "..."}
        self.results = []                  # tool results the orchestrator was shown, in order

    async def chat(self, model, system, messages, tools, max_tokens=1500):
        last = messages[-1]["content"]
        if isinstance(last, list):
            self.results += [(r.get("is_error", False), r["content"]) for r in last]
        self.calls.append({"model": model, "name": "orchestrator", "user": ""})
        step = self.script.pop(0) if self.script else {"text": "ok"}
        if callable(step):
            step = step(self.results)
        calls = [{"id": f"t{len(self.calls)}_{i}", "name": n, "input": a} for i, (n, a) in enumerate(step.get("calls", []))]
        content = [{"type": "tool_use", **c} for c in calls]
        return {"text": step.get("text", ""), "calls": calls, "content": content or [{"type": "text", "text": step.get("text", "")}],
                "stop": "tool_use" if calls else "end_turn"}

    async def structured(self, model, system, user, name, schema, max_tokens=2000):
        self.calls.append({"model": model, "name": name, "user": user})
        defaults = {"verify": {"rejected": []}, "guard": {"verdict": "ok", "reason": ""}}
        out = self.outputs[name] if name in self.outputs else defaults[name]
        return out(user) if callable(out) else out


class Replies:
    def __init__(self):
        self.messages = []

    async def __call__(self, msg, text):
        self.messages.append(text)

    @property
    def last(self):
        return self.messages[-1]
