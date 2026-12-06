"""Mattermost side: one WebSocket listener for the bot, thread fetching and threaded replies."""
import asyncio
import json
import logging
import re

import httpx
from websockets.asyncio.client import connect

from core import config, observe, store
from main_agent.context import CONFIRM, Message

log = logging.getLogger("chat")
MAX_THREAD = 40
RTL = re.compile(r"[֐-ࣿיִ-﷿ﹰ-﻿]")


def clean(text):
    """Drop stray right-to-left letters from a mostly Latin reply: Mattermost would flip the whole post."""
    rtl = len(RTL.findall(text))
    if rtl and rtl * 20 < sum(c.isalpha() for c in text):
        text = RTL.sub("", text).lstrip()
    return text


class Mattermost:
    def __init__(self):
        self.http = httpx.AsyncClient(base_url=f"{config.MATTERMOST_URL}/api/v4", timeout=20,
                                      headers={"Authorization": f"Bearer {config.MATTERMOST_BOT_TOKEN}"})
        self.me = None
        self._users, self._teams = {}, {}
        self.connected = False

    async def start(self):
        r = await self.http.get("/users/me")
        r.raise_for_status()
        self.me = r.json()

    async def username(self, user_id):
        if user_id not in self._users:
            r = await self.http.get(f"/users/{user_id}")
            self._users[user_id] = r.json().get("username", "unknown") if r.status_code == 200 else "unknown"
        return self._users[user_id]

    async def team_name(self, team_id, channel_id):
        if not team_id:
            ch = (await self.http.get(f"/channels/{channel_id}")).json()
            team_id = ch.get("team_id")
        if not team_id:
            teams = (await self.http.get("/users/me/teams")).json()
            team_id = teams[0]["id"]
        if team_id not in self._teams:
            self._teams[team_id] = (await self.http.get(f"/teams/{team_id}")).json()["name"]
        return self._teams[team_id]

    async def thread(self, root_id):
        r = await self.http.get(f"/posts/{root_id}/thread")
        r.raise_for_status()
        data = r.json()
        posts = sorted(data["posts"].values(), key=lambda p: p["create_at"])[-MAX_THREAD:]
        return [{"id": p["id"], "user": await self.username(p["user_id"]), "text": p["message"][:2000]}
                for p in posts if not p.get("type")]

    async def reply(self, msg: Message, text):
        text = clean(text)
        observe.reply(text)
        log.info("reply in thread %s: %s", msg.thread_root, text.replace("\n", " ")[:1500])
        r = await self.http.post("/posts", json={"channel_id": msg.channel_id, "root_id": msg.thread_root,
                                                 "message": text})
        if r.status_code >= 400:
            log.error("reply failed: %s %s", r.status_code, r.text[:200])

    def mentioned(self, post, mentions):
        name = self.me["username"].lower()
        return self.me["id"] in mentions or re.search(rf"@{re.escape(name)}\b", post["message"].lower())

    async def on_posted(self, data, handle):
        post = json.loads(data["post"])
        if post["user_id"] == self.me["id"] or post.get("type"):
            return
        mentions = json.loads(data.get("mentions") or "[]")
        is_mention = self.mentioned(post, mentions)
        confirm = (not is_mention and post.get("root_id") and CONFIRM.match(post["message"])
                   and store.pending_action_in_thread(post["root_id"], kind="waiting"))
        if not (is_mention or confirm):
            return
        if not store.first_time_seen(post["id"]):
            log.info("duplicate event for post %s ignored", post["id"])
            return
        root = post.get("root_id") or post["id"]
        msg = Message(post_id=post["id"], root_id=post.get("root_id", ""), channel_id=post["channel_id"],
                      team_name=await self.team_name(data.get("team_id"), post["channel_id"]),
                      user=await self.username(post["user_id"]), text=post["message"],
                      thread=await self.thread(root))
        await handle(msg)

    async def listen(self, handle):
        ws_url = config.MATTERMOST_URL.replace("http", "ws", 1) + "/api/v4/websocket"
        backoff = 1
        while True:
            try:
                async with connect(ws_url, additional_headers={
                        "Authorization": f"Bearer {config.MATTERMOST_BOT_TOKEN}"}) as ws:
                    self.connected, backoff = True, 1
                    log.info("listening on Mattermost as @%s", self.me["username"])
                    async for raw in ws:
                        event = json.loads(raw)
                        if event.get("event") == "posted":
                            asyncio.create_task(self._safe(self.on_posted(event["data"], handle)))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.connected = False
                log.warning("websocket dropped (%s); reconnecting in %ss", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    @staticmethod
    async def _safe(coro):
        try:
            await coro
        except Exception:  # noqa: BLE001
            log.exception("event handling failed")

