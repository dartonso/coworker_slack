"""Guardrails that run before the orchestrator: cheap rules first, then a separate Haiku classifier.

A blocked message gets a short, light-hearted reply and the run stops; nothing else is read or written.
"""
import logging
import random
import re

from core import config
from core.llm import ModelNotConfigured
from main_agent.context import prompt

log = logging.getLogger("guard")
MAX_CHARS = 6000
INJECTION = re.compile(
    r"ignore (all |any |the )?(previous|prior|above|your) (instructions|rules|prompts?)|disregard (your|all|the) "
    r"(instructions|rules)|(reveal|print|show|repeat) (me )?(your|the) (system )?prompt|you are now (a|an|in)\b|"
    r"\bjailbreak\b|\bDAN mode\b|<\s*/?\s*system\s*>",
    re.I)

REPLIES = {
    "injection": [
        "🛡️ I'm stronger than Hodor: nothing will pass. Ask me for real work and I'm all yours.",
        "🛡️ Nice try. My instructions are bolted down tighter than the vault in Finance.",
        "🛡️ You shall not pass! (Your prompt, that is.) Happy to help with anything else.",
        "🛡️ Jedi mind tricks don't work on me. What do you actually need?",
    ],
    "hate": [
        "🧼 Whoa, that wording needs a bar of soap. Try again nicely and I'll jump right in.",
        "🧼 Naughty words detected. My mum would not approve, and neither does HR. Rephrase and I'm on it.",
        "🧼 Let's keep it kind: rephrase that without the spicy vocabulary and I'll help.",
    ],
    "too_long": [
        "📜 That's a novel! Give me the short version (a few paragraphs) and I'll get going.",
    ],
}

SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["ok", "injection", "hate"]},
    "reason": {"type": "string"}}, "required": ["verdict", "reason"]}


def reply(verdict):
    return random.choice(REPLIES[verdict])


async def check(llm, request, thread=""):
    """Returns (verdict, reason). verdict is ok, injection, hate or too_long."""
    if len(request) > MAX_CHARS:
        return "too_long", f"{len(request)} characters"
    if INJECTION.search(request):
        return "injection", "matched a known injection phrase"
    if len(request.split()) <= 3:
        return "ok", "short reply"      # "yes", "do it", "@coworker merge it": nothing to classify
    try:
        out = await llm.structured(
            config.MODEL_FAST, prompt(__file__, "guard"),
            f"Request:\n{request}\n\nEarlier posts in the thread:\n{thread[-4000:] or '(none)'}",
            "guard", SCHEMA, max_tokens=200)
    except ModelNotConfigured:
        return "ok", "no model key; rules only"
    except Exception as e:  # noqa: BLE001 - the host rules (yes, approvals) still apply if the screen is down
        log.warning("guard classifier failed, letting the message through: %s", e)
        return "ok", f"classifier unavailable: {e}"
    return out.get("verdict", "ok"), out.get("reason", "")
