"""Orchestrator tools to reach another team or person. Host rule: a message is only sent after a yes."""
import hashlib

from core import config
from main_agent.context import S, Run, draft_or_confirmed, draft_saved, obj

TOOLS = [
    {"name": "search_chat_channels", "description": "Find Mattermost channels by name or purpose (e.g. 'finance', "
     "'procurement', 'legal') to reach the right team.", "input_schema": obj({"query": S})},
    {"name": "send_chat_message", "description": "Post as @coworker in another channel (target '~channel-name') or "
     "as a direct message ('@username'), e.g. to ask a team something on someone's behalf. A link back to this thread "
     "is added. The first call only saves a draft (nothing is sent): show it and ask. After the person's yes, call it "
     "again and the saved draft is sent exactly as shown.",
     "input_schema": obj({"target": S, "text": S})},
]


async def search_chat_channels(run: Run, query=""):
    return await run.tools.call("search_chat_channels", query=query)


async def send_chat_message(run: Run, target, text):
    msg = run.msg
    args = draft_or_confirmed(run, "send_chat_message", {"target": target, "text": text})
    if args is None:
        return draft_saved("send_chat_message", {"target": target, "text": text})
    target, text = args["target"], args["text"]
    body = f"{text.strip()}\n\n_Sent by @{config.MATTERMOST_BOT_USERNAME} for @{msg.user}: [original thread]({msg.link()})_"
    key = f"msg:{msg.thread_root}:{hashlib.sha1((target + text).encode()).hexdigest()[:8]}"
    return await run.tools.call("send_chat_message", action_key=key, target=target, text=body)
