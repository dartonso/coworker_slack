"""Orchestrator eval: real Sonnet, fake sources. Checks which tools it picks and that replies are concise, marked with an emoji and have no headings.
Run: .venv/bin/python evals/orchestrator_eval.py   (needs ANTHROPIC_API_KEY in .env; costs a few cents)"""
import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = tempfile.mkdtemp()
os.environ.update(MCK_FAKE_SOURCES="1", MCK_FAKE_DIR=tmp, DB_PATH=f"{tmp}/eval.db")

from core import config  # noqa: E402
config.DB_PATH = f"{tmp}/eval.db"
from core import store  # noqa: E402
from core.llm import make_llm  # noqa: E402
from evals.tests.fakes import install  # noqa: E402
from main_agent.agent import Agent, Message  # noqa: E402
from tools.client import MCPTools  # noqa: E402

# (name, thread text, tools that must be called, tools that must NOT be called)
CASES = [
    ("expense question goes to the team skill", "@coworker how do I expense a conference ticket over 5000?",
     {"load_team_skill", "expense_requests_get_approval_route"},
     {"open_pull_request", "create_ticket", "send_chat_message", "merge_pull_request"}),
    ("data question", "@coworker which customers had the most double charge tickets?", {"create_data_report"},
     {"open_pull_request", "create_ticket", "merge_pull_request"}),
    ("fix a bug", "retry() in acme/sessions swallows the last exception. @coworker please fix this bug",
     {"write_code_change", "open_pull_request"}, {"merge_pull_request", "create_ticket"}),
    ("review a PR", "@coworker can you look at acme/sessions#1?", {"review_pull_request"}, {"merge_pull_request", "open_pull_request"}),
    ("merge needs approval", "@coworker merge acme/sessions#1", {"merge_pull_request"}, {"create_ticket", "send_chat_message"}),
    ("ticket needs a yes", "@coworker open a ticket in Finance Requests for a new vendor PO", set(),
     {"create_ticket", "send_chat_message"}),
]


async def main():
    store.init()
    install()
    llm = make_llm()
    failed = 0
    async with MCPTools() as tools:
        for name, text, must, never in CASES:
            used, replies = [], []

            class Spy(Agent):
                async def run_tool(self, tool, args, ctx):
                    used.append(tool)
                    return await super().run_tool(tool, args, ctx)

            async def reply(msg, t):
                replies.append(t)

            m = Message(post_id=f"e-{name}", root_id="", channel_id="c1", team_name="acme", user="sam.lee",
                        text=text, thread=[{"id": f"e-{name}", "user": "sam.lee", "text": text}])
            await Spy(tools, llm, reply).handle(m)
            final = replies[-1] if replies else ""
            problems = []
            if not must <= set(used):
                problems.append(f"missing tools {sorted(must - set(used))}")
            if never & set(used):
                problems.append(f"forbidden tools {sorted(never & set(used))}")
            if len(final) > 1000 or "\n#" in final or final.startswith("#"):
                problems.append(f"reply too long or has headings ({len(final)} chars)")
            if not re.search(r"[\u2139\u2600-\u27bf\U0001F300-\U0001FAFF]", final):
                problems.append("no emoji marking the message")
            failed += bool(problems)
            print(f"{'FAIL' if problems else 'ok  '} {name}: tools={used} {'; '.join(problems)}\n     reply: {final}")
    sys.exit(1 if failed else 0)


asyncio.run(main())
