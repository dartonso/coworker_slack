# Mission Control + @coworker: notes for Claude Code

One company-wide `@coworker` in team chat plus **Mission Control**, a dashboard at http://localhost:8000. For depth: `docs/ARCHITECTURE.md`, `docs/DECISIONS.md` (#1–25), `docs/EXTENDING.md`, `docs/JOURNEYS.md`.

Local context that is never committed (logins, stack details, demo notes, plans) lives in `private/`: @private/NOTES.md

## Ground rules
- The local stack's seed data must stay untouched. `./scripts/reset.sh` (or the Reset button) restores the whole baseline.
- **Never commit or show** passwords, usernames, keys, tokens or `.env` values; plans; or any material from the original brief. Settings live in `.env`; case-specific files live in `private/` (excluded via `.git/info/exclude`). Use generic names in tests, docs and examples (`acme/sessions`, `sam.lee`).
- Access control is out of scope for now; show the functionality.
- Claude models: Sonnet orchestrates, Haiku does the heavy work.
- Coworker chat replies: clear, concise and human. Basic markdown (bold, short bullets, links) and a few emojis (✅ done, ❓ question, ⚠️ problem, 🔒 sign-off) are encouraged; details live on the card / PR / report.
- UI: simple, Apple-like. Everything is documented in `docs/`; keep docs in sync with code (README layout, ARCHITECTURE tables, EXTENDING, DECISIONS). The README stays platform-agnostic.
- Don't push or commit unless asked.

## Architecture (follow it when changing code)
Organised by kind; one folder per capability. Dependencies point one way: `handlers → main_agent → tools → core`.

```
main_agent/   agent.py: orchestrator loop (Sonnet, max 12 steps), builds the tool library from tools/*/agent_tools.py
              guard.py: guardrails before every run · context.py: Message, Run, draft_or_confirmed (yes bound to a stored draft), obj/S/I schema helpers
              prompts/: orchestrator.md, guard.md
tools/        registry.py: finds tool folders (ORDER sets the tool order the model sees) · server.py: MCP stdio server
              client.py: MCP client used by the host
  <name>/     client.py      raw HTTP to one external system; the ONLY place that system is called
              tools.py       MCP tools (@mcp_tool from tools.registry); run in the MCP server process
              agent_tools.py TOOLS (schemas the orchestrator sees) + `async def <tool_name>(run: Run, **args)` each
              workers.py     Haiku workers (structured output), prompts in prompts/<name>.md
              SKILL.md       makes it a team skill: tools.py then has TOOLS = [plain functions], served as <skill>_<fn>
handlers/     web/app.py: Mission Control (FastAPI; /features, /reports, /runs, /approve/<id>, /sso, Reset) + templates/, static/
              chat/listener.py: Mattermost WebSocket listener → Agent.handle
core/         config.py · store.py (SQLite) · http.py (cached GET, SourceUnavailable) · llm.py (Claude) · observe.py (runs)
evals/        tests/ (pytest: fakes.py patches every tools/*/client.py) · orchestrator_eval.py · user_journeys.py + judge.py · smoke.py
scripts/      up, setup, provision, seed_demo, run, reset, cost
```

Rules:
- **One capability = one folder.** New system → new `tools/<name>/`; copy the closest existing folder (`tools/redmine/` is the smallest full example). Never add HTTP calls outside a `client.py`; never put a tool's schema in `main_agent/`.
- **Tool names are `verb_noun`**: `get_` one item by id, `list_` all of a kind, `search_` by query, `read_` full content; writes `create_`, `write_`, `save_`, `send_`, `open_`, `push_`, `merge_`, `request_`. Name the object, not the mechanism. The handler function has the same name as the tool.
- **Host rules live in `agent_tools.py`, not in prompts**: writes that reach people (tickets, messages, docs) go through `draft_or_confirmed(run, tool, args)`: the first call stores the exact draft, and only a clear yes from the same person in a later message carries out that stored draft; PRs only on new `coworker/` branches; merge and push to someone else's branch go through `tools.approvals.agent_tools.ask_for_approval`. Approval kinds `merge_pr` / `push_to_pr` are stored data: never rename them.
- **Writes are idempotent** per `action_key` (see `store.put_action` in any write tool).
- `tools.py` and `client.py` must not import `main_agent` (they run in the MCP subprocess). Call other folders' clients as modules (`from tools.gitea import client as gitea; gitea.get_pr(...)`) so the test fakes can patch them.
- When you rename or add a tool, update `main_agent/prompts/orchestrator.md`, `evals/` (tests, eval cases, journeys) and the docs tables in the same change.

Procedures (Claude Code skills in `.claude/skills/`): **add-tool** (new tool folder or team skill), **verify-change** (which evals to run and when).

## How it runs
- Local stack in Docker (`./scripts/up.sh`; compose file and credentials from `.env`). Provision the bot and tokens with `scripts/provision.py`.
- App: `./scripts/run.sh` (uvicorn `handlers.web.app:app`, one worker, logs to `logs/run.log`). Restart: `lsof -ti :8000 | xargs kill; sleep 1; ./scripts/run.sh`.
- Tests: `.venv/bin/python -m pytest -q` (30 tests; fake sources + scripted orchestrator, real MCP over stdio).
- Orchestrator eval: `.venv/bin/python evals/orchestrator_eval.py` (real Sonnet, fake sources, a few cents).
- Live user journeys: `.venv/bin/python evals/user_journeys.py` (steps are `(message, expected_tools)` in `private/journeys.py`; replies graded by an LLM judge, `evals/judge.py` + `evals/prompts/judge.md`; real models + stack, ≈ $0.60; report in `logs/journeys/`; run after Reset with the app running). Cost: `scripts/cost.py`, `docs/COST.md`.
