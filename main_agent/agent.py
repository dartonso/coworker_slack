"""The coworker: an orchestrator (Sonnet) that picks tools from a library, with cheap workers (Haiku) for heavy work.

One run per chat message: guardrails first (guard.py), then up to MAX_STEPS orchestrator turns. The tool library is
assembled from every tools/<name>/agent_tools.py (schemas + handlers); team skills add their playbooks and tools.
Every external system is reached through the MCP server; host rules live in the handlers (see context.py).
"""
import inspect
import json
import logging

from core import config, observe, store
from core.llm import ModelNotConfigured
from main_agent import guard
from main_agent.context import S, Message, Run, obj, prompt  # noqa: F401  (Message is re-exported)
from tools import registry

log = logging.getLogger("agent")
MAX_STEPS = 12

# Tools of the orchestrator itself (not tied to one system).
CORE_TOOLS = [
    {"name": "post_thread_update", "description": "Post a short interim message in the thread (e.g. 'On it.') before "
     "slow work like reviewing or writing code. Your final answer is posted automatically; don't repeat it here.",
     "input_schema": obj({"text": S})},
]
SKILL_TOOL = {"name": "load_team_skill", "description": "Load a team skill's playbook (the team's own instructions for "
              "that kind of request) before handling a request that matches its description. Follow it; it may name "
              "tools of its own.", "input_schema": obj({"name": S})}


def tool_library():
    """(schemas, handlers) from every tools/*/agent_tools.py, in registry order."""
    schemas, handlers = [], {}
    for mod in registry.agent_tool_modules():
        for t in mod.TOOLS:
            schemas.append(t)
            handlers[t["name"]] = getattr(mod, t["name"])
    return schemas, handlers


class Agent:
    def __init__(self, tools, llm, reply):
        self.tools, self.llm, self.reply = tools, llm, reply
        self.skills = {s["name"]: s for s in registry.team_skills()}
        self.skill_tools = {t["name"] for t in getattr(tools, "extra", [])}
        schemas, self.handlers = tool_library()
        self.tool_defs = CORE_TOOLS + schemas + [SKILL_TOOL] + list(getattr(tools, "extra", []))

    async def handle(self, msg: Message):
        run, token = observe.start(msg.post_id, msg.user, msg.text)
        observe.note(intent="orchestrator")
        status, error = "ok", None
        store.clear_waiting(msg.thread_root)
        try:
            if await self.screen(msg):
                status = "blocked"
                return
            text = await self.orchestrate(msg)
            if text:
                await self.reply(msg, text)
                if text.rstrip().endswith("?"):
                    store.mark_waiting(msg.thread_root, msg.channel_id, msg.user)
        except ModelNotConfigured as e:
            status, error = "error", str(e)
            await self.reply(msg, f"⚠️ {e}")
        except Exception as e:  # noqa: BLE001 - always report back in the thread
            status, error = "error", f"{type(e).__name__}: {e}"
            log.exception("run failed")
            await self.reply(msg, f"⚠️ That didn't work: {str(e)[:300]}")
        finally:
            observe.finish(run, token, status, error)

    async def screen(self, msg):
        """Guardrails before any work: a blocked message gets a short, light reply and nothing else runs."""
        earlier = "\n".join(f"@{p['user']}: {p['text']}" for p in msg.thread[-10:-1])
        verdict, reason = await guard.check(self.llm, msg.text, earlier)
        observe.event("guard", verdict=verdict, reason=reason[:300])
        if verdict == "ok":
            return False
        observe.note(intent=f"blocked: {verdict}")
        log.warning("blocked a message from %s: %s (%s)", msg.user, verdict, reason)
        text = guard.reply(verdict)
        observe.answer(text)
        await self.reply(msg, text)
        return True

    async def orchestrate(self, msg):
        thread = "\n".join(f"[{p['id']}] @{p['user']}: {p['text']}" for p in msg.thread[-30:]) \
            or f"[{msg.post_id}] @{msg.user}: {msg.text}"
        known = (await self.tools.call("find_feature", text="", pr_repo="", pr_number=0))["known_features"]
        areas = sorted({f["area"] for f in store.list_features()})
        messages = [{"role": "user", "content": (
            f"Thread in Mattermost (team {msg.team_name}), oldest first. Posts by @{config.MATTERMOST_BOT_USERNAME} "
            f"are yours. The last post is from @{msg.user} and is what you are answering now.\n\n{thread}\n\n"
            f"Features tracked in Mission Control: {', '.join(known) or 'none'}. "
            f"Areas in use: {', '.join(areas) or 'none'}.\n\nTeam skills (call load_team_skill first when one "
            "matches):\n"
            + ("\n".join(f"- {s['name']} ({s['owner']}): {s['description']}" for s in self.skills.values())
               or "none"))}]
        run = Run(msg=msg, tools=self.tools, llm=self.llm, reply=self.reply)
        observe.context(messages[0]["content"])
        for _ in range(MAX_STEPS):
            r = await self.llm.chat(config.MODEL_SMART, prompt(__file__, "orchestrator"), messages, self.tool_defs)
            observe.decision(r["text"], [c["name"] for c in r["calls"]])
            if not r["calls"]:
                observe.answer(r["text"])
                return r["text"]
            messages.append({"role": "assistant", "content": r["content"]})
            results = []
            for call in r["calls"]:
                ev = observe.tool_start(call["name"], call["input"])
                try:
                    out = await self.run_tool(call["name"], call["input"], run)
                    observe.tool_end(ev, out)
                    results.append({"type": "tool_result", "tool_use_id": call["id"],
                                    "content": json.dumps(out, default=str)[:12000]})
                except ModelNotConfigured as e:
                    observe.tool_end(ev, error=e)
                    raise
                except Exception as e:  # noqa: BLE001 - the orchestrator sees the error and can recover or explain
                    observe.tool_end(ev, error=e)
                    log.info("tool %s failed: %s", call["name"], e)
                    results.append({"type": "tool_result", "tool_use_id": call["id"], "is_error": True,
                                    "content": str(e)[:500]})
            messages.append({"role": "user", "content": results})
        observe.answer("(gave up after the step limit)")
        return "I got stuck partway through that. Can you tell me a bit more about what you need?"

    async def run_tool(self, name, args, run: Run):
        if name == "post_thread_update":
            await self.reply(run.msg, args["text"])
            return {"posted": True}
        if name == "load_team_skill":
            sk = self.skills.get(args["name"])
            if not sk:
                raise ValueError(f"no skill {args['name']!r}; known: {', '.join(self.skills) or 'none'}")
            observe.note(skill=sk["name"])
            return {"skill": sk["name"], "owner": sk["owner"], "playbook": sk["playbook"]}
        if name in self.handlers:
            fn = self.handlers[name]
            params = inspect.signature(fn).parameters
            if not any(p.kind == p.VAR_KEYWORD for p in params.values()):
                args = {k: v for k, v in args.items() if k in params}   # ignore extra keys the model sends
            return await fn(run, **args)
        if name in self.skill_tools:
            return await self.tools.call(name, **args)
        raise ValueError(f"unknown tool {name}")
