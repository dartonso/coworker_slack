---
name: add-tool
description: Add a capability to @coworker - a new built-in tool folder (a new external system or a new action on an existing one) or a team skill (playbook + plain-function tools owned by a team). Use when asked to add, extend or rename a coworker tool, integrate a new system, or write a team skill.
---

# Adding a tool to the coworker

Every capability is one folder in `tools/`. `tools/registry.py` discovers folders that have an `__init__.py`; nothing else needs registering. Read `CLAUDE.md` (Architecture rules) first.

## Decide the kind

| The request | Kind | Copy from |
|---|---|---|
| A new external system (Jira, PagerDuty, …) | built-in tool folder | `tools/redmine/` |
| A new action on a system we already have | add to that folder | the folder itself |
| A team's process (routing, thresholds, a playbook) that only reads | team skill | `tools/expense_requests/` |

Team skills only read or compute. Anything that writes (tickets, messages, PRs) stays in built-in tools so host rules apply.

## Built-in tool folder: steps

1. **`tools/<name>/__init__.py`** (empty).
2. **`client.py`**: every HTTP call to the system. Use `core.http.get` / `cached` and raise `core.http.SourceUnavailable` on failure. Return plain dicts. Config (URL, token) is read in `core/config.py`; values go in the local `.env`, never in code or docs.
3. **`tools.py`**: MCP tools with `@mcp_tool` from `tools.registry`. Typed parameters and a one-paragraph docstring (it is the tool description). Writes take an `action_key` and use `store.get_action / put_action / update_action` so a retry never writes twice. Do not import `main_agent`.
4. **`agent_tools.py`**: `TOOLS = [{"name", "description", "input_schema": obj({...})}]` plus one `async def <same_name>(run: Run, ...)` per tool. Handlers call `run.tools.call("<mcp tool>", ...)`. Writes that reach people go through `draft_or_confirmed(run, "<tool>", args)`: when it returns None, return `draft_saved(...)` (nothing written); otherwise carry out the returned (stored) args, never the ones just passed. Critical actions use `ask_for_approval` from `tools/approvals/agent_tools.py`.
5. **Workers** (only if a step needs a model to read or write a lot): `workers.py` calling `run.llm.structured(config.MODEL_FAST, prompt(__file__, "<name>"), ...)` with a JSON schema; the prompt goes in `prompts/<name>.md`.
6. **Order**: add the folder to `ORDER` in `tools/registry.py` if it should sit before others in the tool list the model sees (optional).
7. **Orchestrator prompt**: add one bullet to `main_agent/prompts/orchestrator.md` under "What people typically ask" saying when to use the new tools.
8. **Fakes**: add fake versions of the new client functions to `evals/tests/fakes.py` (same function names; `install()` patches them into every client module), and add the client module to `CLIENTS`.
9. **Tests**: a flow test in `evals/tests/test_flow.py` (scripted orchestrator → real MCP → fakes), a case in `evals/orchestrator_eval.py` (`must` / `never` tool sets), and a journey in `private/journeys.py` (`(message, expected_tools)` steps; the judge grades replies) if it changes what a person sees.
10. **Docs**: the MCP tools table and "Someone says" table in `docs/ARCHITECTURE.md`, the README layout, and a DECISIONS entry if there was a real trade-off.

## Naming

`verb_noun`, same name in `tools.py` (MCP) and `agent_tools.py` (orchestrator) when the handler just passes through.
- reads: `get_<thing>` (one by id), `list_<things>` (all), `search_<things>` (query), `read_<thing>` (full content)
- writes: `create_`, `write_`, `save_`, `send_`, `open_`, `push_`, `merge_`, `request_`, `execute_`
- name the object people know (`create_ticket`, `send_chat_message`), not the API (`post_issue_json`).

## Team skill: steps

1. `tools/<skill_name>/__init__.py` (underscores in the folder name).
2. `SKILL.md`: frontmatter `name` (lowercase-dashes), `owner` (Mattermost team), `description` (when to use it, one line), then a 3–6 step playbook naming its tools.
3. `tools.py`: plain typed functions with docstrings, listed in `TOOLS = [...]`. Each is served as `<skill_name>_<function>`; name functions `verb_noun` (`get_approval_route`).
4. Add the folder to `CODEOWNERS` with the owning team and `@team-platform`.
5. Test: copy `test_team_skill_is_loaded_and_its_tool_runs_over_mcp` in `evals/tests/test_flow.py`.

## Done when

`.venv/bin/python -m pytest -q` passes, then follow the **verify-change** skill for what else to run.
