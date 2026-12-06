# Mission Control + @coworker

**One AI teammate for the whole company, living in team chat, and a dashboard to see what it knows and did.**

Anyone can mention `@coworker` in any channel or thread. It reads the conversation, works out what's needed, and does it across the company's systems: team chat, code hosting, the issue tracker and the wiki. Teams don't get separate bots. There is one coworker, and teams extend it with their own skills.

**Mission Control** is a web dashboard showing what the coworker tracks and does: features with their agreed requirements, linked tickets, pull requests and threads, reports, pending approvals, and a trace of every run.

## What you can ask it

| In a thread, say | What happens |
|---|---|
| `@coworker do you know?` under a question | Searches the wiki, tickets, code and chat, then answers in a couple of sentences with links |
| `@coworker which customers escalated the most?` | Counts it in code (not in the model's head) and links an HTML report |
| `@coworker please fix this bug` | Writes the change and opens a pull request on a new `coworker/` branch |
| `@coworker can you look at <repo>#12?` | Reviews the PR (against the feature's agreed requirements, if any) and offers to fix what it finds |
| `@coworker merge it` | Returns an approval link; nothing merges until a person signs in and approves |
| `@coworker track this as a feature` / `record this decision` | Creates a feature card / adds the requirement as the next version |
| `@coworker open a ticket for that` | Asks "Should I open a … ticket?" and only creates it after your *yes* |
| `@coworker ask the finance team about this` | Shows the exact message and the channel it will go to, and only sends it after your *yes* |

Replies are short, like a colleague's: one to three sentences, a link to the PR, ticket or report, and an emoji for the outcome (✅ done, ❓ needs your answer, ⚠️ problem, 🔒 waiting for sign-off).

## How it works

```
 chat message ─▶ guardrails ─▶ orchestrator ─▶ tools ─▶ chat · code host · issue tracker · wiki
                (rules + a     (picks tools     (one folder
                 classifier)    step by step)    per system)
                                     │
                                     └─▶ Mission Control (SQLite): features, reports, approvals, run traces
```

1. **Guardrails first.** Simple rules, then a small separate classifier model, screen every message. A prompt injection or abusive message gets a short, light-hearted refusal, and no tool runs.
2. **An orchestrator decides.** A capable model (Claude Sonnet) reads the thread and calls tools one step at a time, up to 12 steps. Heavy work (reading a whole diff, writing code, pulling a decision out of a long thread) goes to a cheaper, faster model (Claude Haiku), so the orchestrator's context stays small.
3. **Every read and write goes through MCP.** All tools are served by one [Model Context Protocol](https://modelcontextprotocol.io) server, so every external call is typed, logged and testable.
4. **Hard rules are enforced in code, not in the prompt:**
   - Tickets, messages and doc edits happen only after the person says *yes*.
   - Pull requests always go on a new `coworker/` branch; nobody's existing branch is touched.
   - Merging, or pushing to someone else's branch, needs a person to sign in and approve.
   - Every write is idempotent, so a retry never creates a duplicate.

A typical request costs a few cents. See [docs/COST.md](docs/COST.md).

## Quick start

You need Docker, Python 3.11 or later, and a Claude API key.

```sh
./scripts/setup.sh                      # Python venv + dependencies; creates an empty .env
./scripts/up.sh                         # start the local chat, code host, tracker and wiki (Docker)
.venv/bin/python scripts/provision.py   # create the @coworker bot and API tokens (written to .env)
.venv/bin/python evals/smoke.py         # check every system answers
./scripts/run.sh                        # Mission Control + the coworker on http://localhost:8000
```

All settings, keys and passwords live in `.env`, which is never committed; `core/config.py` lists every setting. Add your Claude API key there to turn on the AI. Without a key, the dashboard still works and the coworker replies that it needs a key.

`./scripts/reset.sh` (or the **Reset** button in Mission Control) puts every system back to its starting data in about two minutes.

## Extending it

Every capability is **one folder** in `tools/`, and every folder has the same shape:

```
tools/<name>/
  client.py        talks to one external system (the only place its API is called)
  tools.py         MCP tools
  agent_tools.py   what the orchestrator sees, plus the host rules for each tool
  workers.py       optional model workers, with their prompts in prompts/
  SKILL.md         optional: makes the folder a team skill
```

- **Connect another system** (for example Slack, GitHub, Jira or Confluence): copy the closest existing folder and replace its `client.py`. The registry picks up new folders automatically.
- **Add a team skill**: a team writes a short playbook (`SKILL.md`) and, optionally, a few read-only functions (`tools.py`). They own it through a pull request, and everyone in the company can use it right away. The included example routes expense requests for a finance team.

Tool names follow `verb_noun`: `get_`, `list_`, `search_`, `read_` for reads; `create_`, `write_`, `send_`, `open_`, `merge_` for writes. Step-by-step instructions are in [docs/EXTENDING.md](docs/EXTENDING.md).

## Evals and tests

Everything that checks the coworker is in `evals/`.

| Command | What it checks | Cost |
|---|---|---|
| `.venv/bin/python -m pytest -q` | 30 tests: full chat flows over a real MCP session, with fake systems and a scripted model | free |
| `.venv/bin/python evals/orchestrator_eval.py` | The real orchestrator model picks the right tools and writes short replies | a few cents |
| `.venv/bin/python evals/user_journeys.py` | Real end-to-end conversations in chat. Each step is just the person's message and the tools expected; an LLM judge grades the reply against what the run actually did (grounded, answers the request, follows the rules, style) | under $1 |
| `.venv/bin/python evals/smoke.py` | Every system answers with the provisioned credentials | free |

`http://localhost:8000/runs` shows every run step by step: the context the model was given, each tool it chose with its input and output, model calls, tokens, cost and the final reply.

## Repository layout

```
main_agent/   the coworker's brain: orchestrator loop, guardrails, prompts
tools/        one folder per capability (code host, tracker, wiki, chat, features, search,
              data reports, approvals, team skills), plus the MCP server and registry
handlers/     entry points: web/ (Mission Control) and chat/ (the chat listener)
core/         config, SQLite store, HTTP cache, model client, run records
evals/        tests, orchestrator eval, user journeys, smoke check
scripts/      start, set up, provision, seed, run, reset, cost report
docs/         architecture, decisions, extending, journeys, cost, production notes
```

## Documentation

| Doc | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, code layout, MCP tools, data model, failure behaviour |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Design decisions and their trade-offs |
| [docs/EXTENDING.md](docs/EXTENDING.md) | Adding a tool or a team skill |
| [docs/JOURNEYS.md](docs/JOURNEYS.md) | The live end-to-end user journeys |
| [docs/COST.md](docs/COST.md) | Measured cost per run and estimates at scale |
| [docs/PRODUCTION.md](docs/PRODUCTION.md) | What would change in production |
