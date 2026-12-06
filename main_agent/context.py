"""What every orchestrator tool handler gets: the chat message being answered and the run it belongs to.

Handlers live in tools/<name>/agent_tools.py and look like:  async def tool_name(run: Run, **args) -> dict
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

from core import store
from tools.mattermost.client import permalink

# A clear yes and nothing else: "yes", "ok", "sure, go ahead", "yes please 👍", "do it". Not "ok, but wait" or "yes?".
_ACTS = r"(?:please do|go ahead|do it|send it|create it|post it|ship it|fix it|open it)"
CONFIRM = re.compile(rf"^(?:(?:yes|yep|yeah|yup|sure|ok|okay|confirm(?:ed)?)(?:[\s,]+(?:please|thanks|{_ACTS}))*"
                     rf"|{_ACTS}(?:[\s,]+please)?)[\s.!👍]*$", re.I)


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


def is_yes(text):
    """The text, without @mentions, is a clear yes and nothing else."""
    return bool(CONFIRM.match(re.sub(r"@\w[\w.-]*", " ", text or "").strip()))


def confirmed(msg):
    return is_yes(msg.text)


def draft_or_confirmed(run, tool, args):
    """Host rule for writes that reach people (tickets, messages, docs): the yes is bound to an exact draft.

    Without a confirmed draft, `args` is saved as this thread's draft for `tool` and None is returned: nothing is
    written, and the coworker shows the draft and asks. When the person who asked replies with a clear yes (a later
    message), the saved draft's args are returned and must be used as-is; the args passed now are ignored.
    """
    msg = run.msg
    key = f"draft:{msg.thread_root}:{tool}"
    d = store.get_action(key)
    p = (d or {}).get("payload") or {}
    if d and d["state"] == "confirmed" and p.get("confirmed_in") == msg.post_id:
        return p["args"]                       # called again in the same yes-run: same draft (writes are idempotent)
    if d and d["state"] == "awaiting_confirmation" and confirmed(msg) and p.get("post_id") != msg.post_id:
        if p.get("by") != msg.user:
            raise ValueError(f"Only @{p.get('by')} can say yes to this draft; nothing was done.")
        store.update_action(key, state="confirmed", payload={**p, "confirmed_in": msg.post_id})
        return p["args"]
    store.put_action(key, "draft", "awaiting_confirmation", None, {"args": args, "by": msg.user, "post_id": msg.post_id},
                     msg.user, msg.channel_id, msg.thread_root)
    return None


def draft_saved(tool, args):
    return {"draft_saved": True, "nothing_done_yet": True, "draft": args,
            "next": f"Show the person exactly this draft and ask one yes/no question. When they reply yes, call {tool} "
                    "again: the saved draft is carried out exactly as shown, whatever you pass then."}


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
