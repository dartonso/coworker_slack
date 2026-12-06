# Extending the coworker: tools and team skills

There is one `@coworker` for the whole company. Teams don't get their own bot; they **extend the shared one**. A team writes a *skill* for its own kind of request, owns it, and from then on everyone in the company benefits from it in any channel.

Setup happens **through git**, like any other code change: open a PR that adds a folder under `tools/`, the owning team and the platform team review it, it merges, and the coworker picks it up on restart. The coworker can help draft the PR (`@coworker please write a skill for …` in a thread describing the process).

## Every capability is one folder

Everything the coworker can do lives in `tools/<name>/`, and every folder has the same shape. `tools/registry.py` finds the folders; nothing else needs to be edited to add one.

```
tools/<name>/
  __init__.py       makes it a folder the registry loads
  client.py         raw I/O with one external system (built-in tools only)
  tools.py          MCP tools (@mcp_tool), served by tools/server.py
  agent_tools.py    what the orchestrator sees: TOOLS (schemas) + one async handler per tool, same name
  workers.py        Haiku workers (optional), with their prompts in prompts/
  SKILL.md          makes the folder a team skill (see below)
```

There are two kinds:

| Kind | Has | Example | Who writes it |
|---|---|---|---|
| **Built-in tool** | `client.py`, `tools.py` with `@mcp_tool`, `agent_tools.py` | `tools/redmine/` | the platform team |
| **Team skill** | `SKILL.md`, `tools.py` with a `TOOLS` list of plain functions | `tools/expense_requests/` | the owning team |

Tool names follow `verb_noun`: `get_` one item by id, `list_` everything of a kind, `search_` by query, `read_` full content; writes are `create_`, `write_`, `save_`, `send_`, `open_`, `push_`, `merge_`, `request_`. Name the system or object (`create_ticket`, `send_chat_message`), not the mechanism.

The step-by-step for adding either kind is in `.claude/skills/add-tool/SKILL.md`.

## What a team skill is

```
tools/
  expense_requests/          ← the example, owned by Finance · Expense Management
    __init__.py
    SKILL.md                 ← when to use it + the team's playbook
    tools.py                 ← optional: the team's own tools (plain Python functions)
```

**`SKILL.md`** has a frontmatter block and a short playbook:

```markdown
---
name: expense-requests                      # lowercase letters, digits, dashes
owner: finance-expenses                # the Mattermost team that owns it
description: Expense questions and requests (conference tickets, travel, …).   # when to use it
---
1. Call `expense_requests_get_approval_route` with the amount …
2. Answer in one or two sentences …
```

**`tools.py`** lists functions in `TOOLS`. Each becomes an MCP tool named `<skill>_<function>` (dashes become underscores). The docstring is the tool's description, and the type hints are its input schema:

```python
def get_approval_route(amount_usd: float, category: str = "") -> dict:
    """Who must approve an expense and where to submit it, per the Expense Policy."""
    ...

TOOLS = [get_approval_route]
```

## How the coworker uses it

1. Every run, the orchestrator sees one line per skill: name, owner and description. A hundred skills cost a hundred lines, not a hundred playbooks.
2. When a request matches, it calls `load_team_skill` and gets the playbook. The playbook outranks the general instructions for that kind of request.
3. The skill's tools are served by the same MCP server as every built-in tool, so they appear in `/runs` traces like any other step.

Try it: `@coworker can I expense a $4,800 conference ticket?` The coworker loads `expense-requests`, calls `expense_requests_get_approval_route`, answers with who approves and links the Expense Policy, then offers a Finance Requests ticket.

## Rules for skill authors

- **Tools read; the coworker writes.** A skill tool computes or looks things up. Tickets, messages, PRs and merges go through the built-in tools, so the host's rules still apply to every team's skill: a "yes" before tickets and messages, new `coworker/` branches for PRs, and a sign-off for merges.
- **Keep facts in one place.** Thresholds and routes live in `tools.py`, next to a link to the policy they come from. The playbook says *how to act*, not the numbers.
- **Short playbooks.** Three to six steps. Say which tool to call, what to answer, and what to offer.
- **Ownership.** Add the folder to `CODEOWNERS` so the owning team approves its changes. The platform team approves anything that touches `tools.py`.
- **Test it.** Add a case to `evals/tests/test_flow.py` (see `test_team_skill_is_loaded_and_its_tool_runs_over_mcp`) and a message to `evals/orchestrator_eval.py`.

## In production

- Each team's tools run in **their own MCP server** (their repo, their deploy, their credentials), registered in a catalogue; the coworker connects to the catalogue instead of importing `tools.py`.
- With hundreds of skills, the orchestrator searches the catalogue (tool search) instead of listing every skill.
- Skill changes go through the same eval set as prompt changes before they ship.
