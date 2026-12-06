# Design decisions and trade-offs

The brief asks for "agentic coworkers that any and all teams can set up and use", built in about a day, with trade-offs and production differences documented. These are the choices we made and what each one costs.

### 1. One company-wide coworker, not a bot or configuration per team
**Choice:** A single `@coworker` in every channel. Anyone can contribute to any feature. Teams extend it with skills through git (see 21); feature cards are a separate thing, the record of what the company is building.
**Why:** Work crosses team lines: review requests and questions are often posted in other teams' channels, not the owning team's. Tying the bot's behaviour to a channel would split knowledge along the same lines that already cause problems.
**Cost:** There is no per-team bot or tone. Per-team behaviour comes from skills (21), which apply company-wide. The feature has to be inferred from the message (see 2).

### 2. Infer the feature from the message
**Choice:** Look for a name in the message or thread → a linked PR → a linked thread, and otherwise ask.
**Why:** This keeps decision 1 without guessing from the channel.
**Cost:** Occasionally the coworker asks a question. We chose a question over a wrong write to the wrong card.

### 3. The feature card is the unit, not the service or repo
**Choice:** A card is one behaviour the company cares about (*Reliable retries*, *Complete data exports*), not a service, repo or channel. Cards are grouped by business **area** in Mission Control.
**Why:** Requirements, decisions and reviews only make sense against a specific behaviour. A service-level card would mix unrelated work (credential rotation next to dead feature flags).
In practice the same change is often open in many repos, related tickets sit in another team's tracker, and incident threads are spread over many channels. Grouping by channel or repo would split one feature into dozens of pieces; areas keep related features together without that.
**Cost:** Someone has to start cards (the coworker does it from a thread, and picks an area). Discovering them automatically is follow-on work.

### 4. Orchestration in code, models only for judgment *(superseded by #17)*
**Choice:** Each workflow is a fixed sequence in Python. Haiku handles extraction and drafting; Sonnet handles PR review.
**Why:** It is predictable, cheap and testable. The five workflows don't need open-ended planning, and the PR review is where model quality is visible.
**Cost:** Adding a capability means writing a workflow, not just a prompt. Routing is keyword-based, so unusual wording falls through to the help reply.

### 5. Real MCP, over stdio, inside the app
**Choice:** All reads and writes go through a typed MCP server that the app launches as a child process.
**Why:** The same tools can serve other MCP hosts (Claude Desktop, IDEs) unchanged, the contract is explicit and checked at startup, and nothing needs to be exposed on the network.
**Cost:** There is one extra process. The host still injects trusted context (actor, thread link) itself; the model never chooses who it acts as.

### 6. Requirements are versioned and append-only; reviews are pinned
**Choice:** Each recorded decision moves the definition version on. Each review stores the commit SHA and the definition version it checked.
**Why:** "Needs recheck" can then be computed exactly, and old reviews stay as history instead of being overwritten.
**Cost:** Re-reviews are on request. Automatic re-review is a production item.

### 7. A human confirms before any external write the model drafted *(narrowed by #17: an explicit "please fix this" is itself the go-ahead for a PR; tickets still need a yes)*
**Choice:** The coworker asks in one short question whether to open the ticket (naming the project), and only the requester's "yes" creates it, filled from the thread. Writes carry an idempotency reference.
**Why:** A model-drafted ticket is a write in someone else's system. Confirmation and duplicate protection make that safe to demo and safe to retry.
**Cost:** One extra message per ticket.

### 8. The baseline requirement comes from the PR's own description
**Choice:** v1 says "Retrying an operation must not cause duplicate side effects", taken from PR #1's description, which says retries weren't idempotent. It is labelled *Demo setup*.
**Why:** It is grounded in seed data, and it produces a real finding: the diff claims idempotency but swallows exceptions and adds nothing to prevent duplicates. An invented "at most three attempts" rule would pass trivially.
**Cost:** Idempotency is hard to prove from a six-line diff, so the model may return "not enough evidence". That is an honest result.

### 9. Runbooks are background, never requirements
**Choice:** BookStack page 46 ("Runbook: sessions", last reviewed in 2024, refers to the decommissioned dc1) and the Service Catalog are attached with `role=background`.
**Why:** Operational documents are often stale, as this seed shows. Requirements come only from recorded decisions.

### 10. Access control is out of scope for the MVP
**Choice:** The coworker reads with service tokens (admin-scoped in the demo).
**Why:** Agreed with the product owner: the company's security rules will govern this, and the MVP shows the functionality. See [PRODUCTION.md](PRODUCTION.md).
**Cost:** In this demo, anyone who can mention the bot could see private repo content in a reply.

### 11. A local stack, no deployment
**Choice:** Everything runs on localhost against a local stack whose seed data stays untouched; `scripts/reset.sh` restores a clean demo.
**Why:** The systems are local. Deploying the dashboard would add nothing here, and being able to reset safely right before a demo matters more.

### 12. SQLite and a single worker
**Choice:** One SQLite file with WAL, and one uvicorn worker.
**Why:** There must be exactly one WebSocket listener, and SQLite needs no extra service for one operator.
**Cost:** It doesn't scale horizontally. See PRODUCTION.md.

### 13. "Fix them" opens a new PR; it never pushes to someone else's branch
**Choice:** After a review finds conflicts, the coworker can propose a fix. Sonnet writes the change, the thread shows the diff, and only the requester's "yes" opens a **new pull request into the reviewed PR's branch**. The fix may touch only files the PR already changes, plus new tests under `tests/`, in at most three files. The PR description says it was not run.
**Why:** The author keeps control of their branch, a human confirms every write, and the fix is reviewed like any other change. Re-reviewing the fix PR closes the loop against the same definition.
**Cost:** Merging is still manual, nothing runs the code, and a requirement that needs a design decision is reported as "not covered" instead of being faked. This needed a Gitea token with write access, so it is a larger privilege than the rest of the MVP (see PRODUCTION.md).

### 14. Observability from day one
**Choice:** One stored record per run (tools, model calls, tokens, timing, outcome), a `/runs` page and a log file.
**Why:** An agent is hard to trust or debug if you can't see what it did. It also gives the per-step data the brief's production question asks about.
**Cost:** Small. Token counts are shown, not prices.

### 15. Chat replies are clear, concise and scannable

The coworker answers like a colleague: the outcome or blocker first, then only what the person needs, with basic markdown (bold, short bullets, code, links) and an emoji marking the kind of message (✅ done, ❓ question, ⚠️ problem, 🔒 sign-off). No fixed sentence limit, but no walls of text. Findings, diffs and full status stay on the card and in the PR. Why: chat is read in passing, and long structured replies read like a bot and bury the one thing that needs an answer. Trade-off: less detail in the thread, so people open the card. The orchestrator writes the reply from tool results only.

### 16. One Reset button restores the whole baseline

The header button wipes the Docker stack (`down -v`), brings it back from the original seed, re-provisions the bot, clears Mission Control and restarts the app, which rebuilds the four demo cards. Trade-off: it takes a few minutes and relies on the app running on the same machine as Docker (true for the demo; in production this would be an environment-provisioning job, not a button).

### 17. An orchestrator picks from a tool library; cheap workers do the heavy work

The coworker is no longer a keyword router over fixed workflows. Each message starts one run: **Sonnet orchestrates** (reads the thread, chooses tools step by step, writes the short reply) and **Haiku workers** do the heavy reading and writing (reviewing a diff, writing code, extracting a decision from a thread). The library: `search_all_sources`, `read_link`, `find_feature`, `get_feature`, `create_feature`, `record_feature_decision`, `list_repos`, `list_repo_files`, `read_repo_files`, `get_pull_request`, `review_pull_request`, `write_code_change`, `open_pull_request`, `create_ticket`, `post_thread_update`. All external systems are still reached through the MCP server.

Typical runs: "please fix this bug" in a thread → find the repo and files → `write_code_change` → `open_pull_request` on a new `coworker/` branch. A shared PR → `review_pull_request` (against the feature's agreed requirements if it has any, otherwise a general code review, plus whether it merges cleanly) → "Want me to fix it?" → on yes, a fix PR into the PR's branch.

Hard rules stay in host code, not in the prompt: PRs only go to new `coworker/` branches (never pushes to an existing branch, no paths outside the repo, ≤5 files); tickets are only created when the latest message is a yes; writes are idempotent per action key; a step limit of 12; tool errors go back to the orchestrator so it can recover or explain. When the coworker ends with a question, a plain "yes" in that thread reaches it without an @mention.

Trade-offs: more model calls per message (cost and latency) than fixed workflows, and behavior depends on the orchestrator prompt; mitigated by the run log (`/runs` shows every tool and model call with tokens). Haiku writing code is cheaper but weaker than Sonnet; every PR is marked "not tested" and goes through normal human review. Merge conflicts are reported, not resolved.

## What the seed taught us (and the card shows)

- PR #1's title promises idempotency; the diff doesn't deliver it, and silently returns `None` after the last attempt.
- Chat says "approved"; Gitea shows only a review *request*. The card shows the Gitea status ("No approval in Gitea") next to the discussion.
- Ownership drifts: CODEOWNERS and the service catalogue disagree or are out of date, and requests go to other teams' channels.
- The repo has no tests, and the review notes it.

### 18. Data questions: the model picks the question, code does the counting
**Choice:** `create_data_report` loads all tickets, PRs, or matching chat messages, filters and groups them in Python (`tools/analysis/grouping.py`), and publishes the result as a report page at `/reports/<id>`. The coworker replies with the headline and the link.
**Why:** Counts must be right and checkable. A model summing hundreds of rows would make mistakes nobody can see; a report with examples per row can be checked by anyone. `topic` merges per-customer and per-service variants of the same subject ("Contoso: double charge on renewal" and "Fabrikam: double charge on renewal").
**Cost:** Only group-and-count questions. Joins across systems, trends with statistics, or free-form charts would need a sandboxed analysis step.

### 19. Critical actions need a person to sign in and approve
**Choice:** Merging a PR and pushing to someone else's branch never happen from chat. The coworker creates an **approval** and shares its link. The page shows exactly what will happen; the approver signs in through the company SSO (simulated here), then approves or declines. Only then does `execute_approval` run, once, and the outcome is posted back in the thread.
**Rules in code:** an approval is decided once; it expires after an hour; it refuses to run if the PR changed since it was requested; the SSO sign-in lasts 15 minutes and its cookie is signed with a key that changes on every restart; the user must exist in Mattermost. The coworker's own PRs (`coworker/` branches) can be updated without approval.
**Simulated:** the sign-in page accepts any password and says so. In production this is the company IdP (OIDC with step-up MFA), and who may approve what comes from repo ownership (CODEOWNERS) and branch protection, not from "anyone signed in".

### 20. The coworker can reach other teams, after a yes
**Choice:** `search_chat_channels` + `send_chat_message` let the coworker ask a team something on someone's behalf (a channel, or a DM). Tickets go to the right Redmine project (`list_ticket_projects`: Finance Requests, IT Helpdesk, Legal Requests, …), not only Engineering. Docs too: `write_doc_page` adds a section to a BookStack page, creates a page or corrects one, so every system the coworker reads it can also write.
**Rules in code:** a ticket is only created, a doc only written, and a message only sent from a saved draft, after a clear yes from the person who asked (see 25); each one is sent once (idempotent per thread and content); every message says who it was sent for and links the original thread.
**Cost:** BookStack has no way to act as another user, so doc revisions show the API token's user (the BookStack admin); the text says who asked. The coworker posts as itself, so a reply in the other channel goes to the bot's post, not to the person. Following up across threads is future work.

### 21. Teams extend the one coworker with skills, through git
**Choice:** "Setting up" the coworker means adding a **skill**: a folder in `tools/` owned by a team, with a `SKILL.md` (when to use it, plus a short playbook) and optionally `tools.py` (plain functions served over MCP as `<skill>_<function>`). It ships the way code ships: a PR, reviewed by the owning team (CODEOWNERS) and the platform team. The orchestrator always sees one line per skill and loads the playbook with `load_team_skill` only when a request matches. The example is Finance's `expense-requests` ([EXTENDING.md](EXTENDING.md)).
**Why:** The owning team knows the process (Finance knows its approval thresholds); everyone else benefits in every channel with no setup. Git gives review, history and rollback for free, and the coworker itself can draft the PR.
**Cost:** No self-service UI: a team needs someone who can open a PR. Skill tools run in the coworker's process in the MVP (each team's own MCP server in production) and only read; writes stay in the built-in, rule-checked tools. A bad playbook affects everyone, so skills need an eval case like any prompt.

### 22. Guardrails run before any work, and answer with a smile
**Choice:** `main_agent/guard.py` screens every message before the orchestrator starts: a length cap and rules for obvious injection phrases, then a separate Haiku classifier (injection / hate / ok) for anything longer than three words. A blocked message gets a short, light-hearted reply ("I'm stronger than Hodor: nothing will pass.") and the run is recorded as **Blocked**.
**Why:** A separate, cheap model that only classifies is harder to steer than the orchestrator, and stopping before any tool runs means a blocked message reads and writes nothing. A joke keeps it human, without lecturing.
**Cost:** About $0.0005 and half a second per message. False positives block real work, so the classifier is told to prefer "ok" when unsure, and the host rules (yes, sign-off) still apply if it fails open. Content the coworker retrieves (docs, diffs) is not classified yet; see PRODUCTION §1b.

### 23. The code is organised by kind, one folder per capability
**Choice:** Four top-level packages by kind: `main_agent/` (orchestrator, guardrails, the contract handlers get), `tools/` (one folder per capability: `client.py` for the external system, `tools.py` for MCP tools, `agent_tools.py` for what the orchestrator sees, `workers.py` + `prompts/` for Haiku workers, `SKILL.md` for team skills), `handlers/` (entry points: the web dashboard and the chat listener) and `core/` (config, SQLite, HTTP cache, model client, run records). `evals/` holds every test: pytest, the orchestrator eval, the smoke check and the live user journeys. `tools/registry.py` discovers the folders, so adding a capability touches one folder. Tool names follow `verb_noun` (`get_`, `list_`, `search_`, `read_`, `create_`, `write_`, `send_`, …).
**Why:** A person or an AI changing one capability opens one folder and has all of it: the HTTP calls, the tool schema, the host rule, the worker and its prompt. Built-in tools and team skills have the same shape, so "add Jira" is "copy `tools/redmine/`". Descriptive names help the orchestrator pick the right tool and make traces readable.
**Cost:** Cross-system reads (search, open any link, datasets) live in each system's client and are composed by `tools/knowledge` and `tools/analysis`, so those two folders import other clients. Stored approval kinds keep their old values (`merge_pr`, `push_to_pr`) so existing approvals stay valid.

### 24. Live journeys are graded by an LLM judge, not by regexes
**Choice:** A journey step is only the person's message and the tools the coworker must call. Code checks the tools (every expected one called, no unexpected write). An LLM judge (`evals/judge.py`, rubric in `evals/prompts/judge.md`) grades the reply against the run's trace on four criteria: grounded, addresses the request, follows the rules, style. Every criterion must pass.
**Why:** Regex and effect checks proved that the right things happened but not that the reply was right: a misread document or a wrong review could still pass. Each journey also needed hand-written checks for its specific effects. The judge reads what actually happened (the tool outputs are its ground truth), so a claim like "I opened the PR" passes only if the trace shows it, and writing a journey is one line per step.
**Cost:** A judge call per step (on `MODEL_SMART`, reported separately). The judge is a model too: it can be wrong or drift, so its reasons are written to the report, failures should be checked against `/runs`, and the rubric is versioned with the code. Effects are now checked through the trace rather than by reading the systems directly.


### 25. A yes approves one saved draft; an approval needs someone else
**Choice:** Tickets, messages and doc edits are two-step in code. The first tool call saves the exact draft (target, text, fields) and writes nothing; the coworker shows it and asks. Only a clear yes, from the same person, in a later message, carries out the saved draft, ignoring whatever the model passes in that run. Merges and pushes to someone else's branch cannot be approved by the person who asked for them.
**Why:** A security review found the old rule ("the latest message starts with yes") let "ok, but don't send it" count as a yes, let anyone in the thread say it, and let the model pick a different target or text after the yes, for example steered by instructions hidden in a document it read in that run. Self-approval made the sign-off a formality.
**Cost:** One pending draft per kind per thread (a second ticket draft replaces the first). A yes with a change ("yes, but shorter") asks again instead of guessing. Approvals need a second person even in a hurry.
