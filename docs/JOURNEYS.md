# User journeys: testing the agent workflows end to end

The unit and flow tests (`pytest`) use fake systems and a scripted model. The orchestrator eval (`evals/orchestrator_eval.py`) uses the real model with fake systems. **User journeys** test the whole thing: a real person's messages in Mattermost, the real models, and real effects in Redmine, Gitea and Mattermost. Run them after any change to prompts, tools, skills or models, and compare the reports.

```sh
./scripts/reset.sh && ./scripts/run.sh          # a clean baseline (or the Reset button)
.venv/bin/python evals/user_journeys.py            # all journeys, ≈ 5 minutes, ≈ $0.60
.venv/bin/python evals/user_journeys.py guard      # only journeys whose name contains "guard"
.venv/bin/python evals/user_journeys.py --list
```

Each journey runs in a new thread, posting as your demo user (`DEMO_USER` / `DEMO_PASSWORD` in `.env`, or `JOURNEY_USER` / `JOURNEY_PASSWORD`). After each message the runner waits for the coworker's run to finish (`/api/runs`), then checks:

| Check | What it proves |
|---|---|
| **Reply** | What the person reads: wording, the emoji it starts with, a question when it needs a yes, links, no guessed pronouns |
| **Steps** | Which tools the orchestrator chose, from the run's trace (e.g. `load_team_skill → expense_requests_get_approval_route`) and which it did **not** use (no write before a yes) |
| **Effects** | The ticket, PR, message or approval really exists, in the right place: Redmine project, PR base and `coworker/` head branch, the newest post in a channel, an approval page waiting for a sign-off, someone else's branch head unchanged |
| **Cost** | The run's estimated cost stays under a budget |

A failed check stops that journey (later steps depend on it). The runner prints a line per step and writes a Markdown report with every check, the steps taken, the cost and the full replies to `logs/journeys/<timestamp>.md`. The exit code is 1 if anything failed.

## The journeys

Journeys are written against a specific stack (its channels, repos and seed data), so they live outside git in `private/journeys.py`. The runner and every check are in `evals/user_journeys.py`. The current set covers:

| Kind | What it checks |
|---|---|
| Team skill → ticket → message | A non-engineer's expense question is answered by the finance skill, then a ticket and a message to the finance team follow, each only after a yes |
| Guardrails (4 journeys) | An obvious injection (rules), a disguised one (classifier), an abusive message, and a frustrated but legitimate question that must *not* be blocked |
| Review → fix → merge | A PR is reviewed, fixed on a new `coworker/` branch into the author's branch after a yes, and the merge returns an approval link; the author's branch is never touched |
| Bug → PR | A bug described in a thread becomes a PR into `main` |
| Data question | Counted in code, answered with a report link, no writes |

The merge itself is left to a person: open the approval link from the report, sign in (simulated SSO) and approve. That step is the human sign-off the system is built around, so the runner never clicks it.

## Adding a journey

Add an entry to `JOURNEYS` in `private/journeys.py`: a name, a channel the test user is in, a one-line story, and steps of `(message, [checks])`. A step with `None` instead of checks is a plain setup post (e.g. the bug description before "please fix this bug"). The checks are small functions (`says`, `used`, `did_not_use`, `ticket_in`, `pr_into`, `posted_in`, `approval_pending`, `branch_unchanged`, `status`, `starts_with`, `asks`, `costs_under`); add one when a new kind of effect needs proving. A team that adds a skill should add a journey for it.

## Reading results

- Models are not deterministic, so checks target **what must be true** (the right tool, the right project, no write before a yes), not exact wording.
- A journey that fails once and passes on a re-run points at a prompt that is too loose; look at the run's trace in `/runs`.
- The reports double as a cost sample: `scripts/cost.py` after a full run gives comparable numbers before and after a change ([COST.md](COST.md)).
