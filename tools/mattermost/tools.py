"""MCP tools over Mattermost: find channels and send a message as @coworker (idempotent)."""
from core import store
from tools.mattermost import client as mattermost
from tools.registry import mcp_tool


@mcp_tool
def search_chat_channels(query: str = "") -> dict:
    """Mattermost channels whose name, display name or purpose contains the query (all if empty)."""
    q = query.lower().strip()
    chans = mattermost.list_channels().get("channels", [])
    hits = [{k: c[k] for k in ("name", "display_name", "team", "private", "purpose")} for c in chans
            if not q or q in c["name"].lower() or q in c["display_name"].lower() or q in c["purpose"].lower()]
    return {"channels": hits[:25], "total": len(hits)}


@mcp_tool
def send_chat_message(action_key: str, target: str, text: str) -> dict:
    """Post as @coworker to a channel (~name) or a direct message (@username). Idempotent per action_key."""
    action = store.get_action(action_key)
    if action and action["state"] == "done":
        return {"url": action["result"], "created": False}
    store.put_action(action_key, "message", "creating", None, {"target": target})
    r = mattermost.post_message(target, text)
    store.update_action(action_key, state="done", external_id=r["post_id"], result=r["url"])
    return {"url": r["url"], "created": True}
