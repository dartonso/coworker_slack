---
name: verify-change
description: Check a change to @coworker or Mission Control works - picks which evals to run (pytest, orchestrator eval, smoke, live user journeys) based on what changed, and how to read the results. Use after editing code, prompts or tools, before saying a change is done.
---

# Verifying a change

All checks live in `evals/`. Run the cheapest ones that cover the change, in this order, and stop at the first failure.

| Changed | Run | Cost / time |
|---|---|---|
| anything in Python | `.venv/bin/python -m pytest -q` (29 tests, fake sources, real MCP over stdio) | free, ~10 s |
| a tool's schema or description, `main_agent/prompts/*.md`, `tools/registry.py` ORDER | `.venv/bin/python evals/orchestrator_eval.py` (real Sonnet picks tools; fake sources) | a few cents |
| `client.py`, provisioning, `.env` | `.venv/bin/python evals/smoke.py` (every system answers with the tokens) | free, needs the stack |
| what a person sees end to end (replies, writes, approvals) | `.venv/bin/python evals/user_journeys.py [words]` after a Reset, with the app running: expected tools + an LLM judge on each reply | under $1 for all 8 |
| `handlers/web/` | pytest (`evals/tests/test_web.py`), then open http://localhost:8000 | free |

## Live checks

1. Stack up: `./scripts/up.sh`. App: `lsof -ti :8000 | xargs kill; sleep 1; ./scripts/run.sh` (logs in `logs/run.log`).
2. Journeys write real tickets, PRs and messages; run them after `./scripts/reset.sh` (≈ 2 minutes) and only when the user is fine with the cost.
3. Run a subset by name: `evals/user_journeys.py guard expense`; `--list` shows names. The report is in `logs/journeys/<timestamp>.md`.
4. Each run's trace (tools chosen, inputs, outputs, model calls, cost) is at http://localhost:8000/runs and `GET /api/runs`.

## Reading failures

- A pytest flow test failing on `unknown tool` or a missing MCP tool: the tool name in `agent_tools.py`, `tools.py` and the test's scripted calls disagree.
- `MCP server is missing tools`: a `tools.py` failed to import in the server process; run `.venv/bin/python -m tools.server` to see the error.
- A journey failing on **tools** (missing or unexpected write): check the run trace on `/runs`; usually the orchestrator prompt or a tool description needs a clearer "when to use".
- A journey failing a **judge** criterion: read its reason, then the trace. Fix the prompt if the coworker was wrong; tighten `evals/prompts/judge.md` if the judge was.
- Cost per run: `.venv/bin/python scripts/cost.py`.

Report results plainly: what ran, what passed, what failed (with the output), and what was not run.
