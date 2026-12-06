"""What every orchestrator tool handler gets: the chat message being answered and the run it belongs to.

Handlers live in tools/<name>/agent_tools.py and look like:  async def tool_name(run: Run, **args) -> dict
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

from tools.mattermost.client import permalink

CONFIRM = re.compile(r"^\s*(yes|y|yep|yeah|sure|please do|confirm(ed)?|go ahead|create it|do it|ship it|fix it|ok(ay)?)\b",
                     re.I)


@dataclass
class Message:
    post_id: str
    root_id: str            # thread root ("" if the message is itself a root)
    channel_id: str
    team_name: str
    user: str
    text: str
    thread: list = field(default_factory=list)   # [{"id","user","text"}] oldest first, includes this post

    @property
    def thread_root(self):
        return self.root_id or self.post_id

    def link(self, post_id=None):
        return permalink(self.team_name, post_id or self.thread_root)


@dataclass
class Run:
    msg: Message
    tools: object            # tools.client.MCPTools: await run.tools.call("tool_name", **args)
    llm: object              # core.llm.Claude: run.llm.structured(...) for Haiku workers
    reply: object            # async (msg, text): post in the thread
    changes: dict = field(default_factory=dict)   # change_id -> change written by write_code_change in this run


def confirmed(msg):
    """The message the coworker is answering is a yes (to a draft it showed in this thread)."""
    return bool(CONFIRM.match(re.sub(r"@\w[\w.-]*", " ", msg.text).strip()))


def require_yes(msg, ask):
    """Host rule: writes that reach other people (tickets, messages, docs) only happen after a yes."""
    if not confirmed(msg):
        raise ValueError(ask)


def snippet(text, n=90):
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def prompt(module_file, name):
    """A worker prompt from the prompts/ folder next to the calling module."""
    return (Path(module_file).resolve().parent / "prompts" / f"{name}.md").read_text()


def obj(props, required=None):
    """JSON schema for a tool's input object."""
    return {"type": "object", "properties": props, "required": required if required is not None else list(props)}


S, I = {"type": "string"}, {"type": "integer"}
REPO = {"type": "string", "description": "owner/name, e.g. acme/sessions"}
