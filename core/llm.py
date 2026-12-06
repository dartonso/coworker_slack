"""Claude client that returns schema-constrained JSON (structured outputs, output_config.format)."""
import copy
import json
import logging
import time

from core import config
from core import observe

log = logging.getLogger("llm")


class ModelNotConfigured(Exception):
    pass


def strict_schema(schema):
    """Structured outputs need additionalProperties: false on every object."""
    s = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                node["additionalProperties"] = False
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(s)
    return s


class Claude:
    def __init__(self):
        if not config.model_configured():
            raise ModelNotConfigured("ANTHROPIC_API_KEY is not set in .env")
        import anthropic
        self.client = anthropic.AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)

    async def structured(self, model, system, user, name, schema, max_tokens=2000):
        start = time.time()
        r = await self.client.messages.create(
            model=model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"format": {"type": "json_schema", "schema": strict_schema(schema)}},
        )
        log.info("model=%s step=%s in=%s out=%s %.1fs", model, name, r.usage.input_tokens,
                 r.usage.output_tokens, time.time() - start)
        observe.model(model, name, r.usage.input_tokens, r.usage.output_tokens, int((time.time() - start) * 1000))
        text = "".join(b.text for b in r.content if b.type == "text")
        if r.stop_reason == "max_tokens":
            raise RuntimeError("the model's answer was cut off; try again")
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise RuntimeError("the model returned an answer I couldn't read") from e


    async def chat(self, model, system, messages, tools, max_tokens=1500):
        """One orchestrator turn with tool use. Returns {"text", "calls": [{id,name,input}], "content", "stop"}."""
        start = time.time()
        r = await self.client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                              messages=messages, tools=tools)
        ms = int((time.time() - start) * 1000)
        log.info("model=%s step=orchestrator in=%s out=%s %.1fs", model, r.usage.input_tokens,
                 r.usage.output_tokens, ms / 1000)
        observe.model(model, "orchestrator", r.usage.input_tokens, r.usage.output_tokens, ms)
        content, calls = [], []
        for b in r.content:
            if b.type == "text":
                content.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                content.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
                calls.append({"id": b.id, "name": b.name, "input": b.input})
        return {"text": "".join(c["text"] for c in content if c["type"] == "text").strip(), "calls": calls,
                "content": content, "stop": r.stop_reason}


class NoModel:
    async def structured(self, *a, **k):
        raise ModelNotConfigured("I need a Claude API key for that (ANTHROPIC_API_KEY in .env).")

    async def chat(self, *a, **k):
        raise ModelNotConfigured("I need a Claude API key for that (ANTHROPIC_API_KEY in .env).")


def make_llm():
    try:
        return Claude()
    except ModelNotConfigured:
        return NoModel()
