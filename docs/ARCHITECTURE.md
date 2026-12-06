# Architecture

## Components

```mermaid
flowchart TB
    you["You: @coworker in a Mattermost thread"]
    subgraph app["App process :8000 (one worker)"]
        chat["handlers/chat<br/>listens, dedupes, replies"]
        guard["main_agent/guard.py<br/>rules + Haiku screen"]
        agent["main_agent/agent.py<br/>Sonnet picks, Haiku works"]
        skills["tools/&lt;name&gt;/<br/>agent_tools + team skills"]
        mcp["tools/server.py (stdio)<br/>every read and write"]
        store[("core/store.py<br/>SQLite: cards, runs")]
        mc["Mission Control (handlers/web)<br/>read-only dashboard"]
    end
    gitea["Gitea :3000<br/>code, PRs"]
    redmine["Redmine :3080<br/>tickets"]
    bookstack["BookStack :6875<br/>docs"]
    mm["Mattermost :8065<br/>search, post"]

    you <-->|WebSocket in, threaded reply out| chat
    chat <--> guard
    guard -->|ok| agent
    skills -.-> agent
    skills -.-> mcp
    agent --> mcp
    mcp --> store
    store --> mc
    mcp -->|tools/*/client.py| gitea & redmine & bookstack & mm
```

- **One process, one worker, one WebSocket listener.** It runs as the `@coworker` bot account, which provisioning adds to every team and channel, so mentions anywhere reach it.
- **The MCP server is a child process over stdio.** The app opens one session at startup, checks that the tool catalogue matches what it expects, and routes every read and write through it. The model never needs a reachable MCP endpoint.
- **An orchestrator picks tools; workers do the heavy lifting.** Each message starts one run: Sonnet reads the thread and calls tools from a library step by step (up to 12), then writes a short reply. Reading diffs, writing code and extracting decisions are worker tools that run on Haiku with structured output, so the orchestrator's context stays small. Hard rules (where PRs may go, when tickets may be created, idempotency) are enforced in host code, not in the prompt. See DECISIONS #17.
- **Guardrails run first.** `main_agent/guard.py` screens each message before any tool runs: a length cap, rules for obvious injection phrases, then a separate Haiku classifier (injection / hate / ok) for anything over three words. A blocked message gets a short, light reply and the run is recorded as Blocked. See DECISIONS #22.
- **Teams extend it with skills.** A tool folder with a `SKILL.md` (when to use + playbook) is a team skill; its optional `tools.py` lists functions the MCP server serves as `<skill>_<function>`. The orchestrator sees one line per skill and loads a playbook with `load_team_skill`. See DECISIONS #21 and EXTENDING.md.
- **The dashboard only reads.** It renders from SQLite plus cached live status from Redmine and Gitea. It never calls the model, and polls `/api/stamp` every 4 s so it refreshes when the coworker changes something.

## Code layout

```
main_agent/    agent.py (orchestrator loop), guard.py, context.py (Message, Run, host-rule helpers), prompts/
tools/         registry.py (finds tool folders), server.py (MCP stdio), client.py (MCP client)
  <name>/      client.py · tools.py · agent_tools.py · workers.py · prompts/ · SKILL.md   (see EXTENDING.md)
handlers/      web/ (Mission Control: app.py, templates/, static/) · chat/ (Mattermost WebSocket listener)
core/          config.py · store.py (SQLite) · http.py (cache, errors) · llm.py (Claude) · observe.py (runs)
evals/         tests/ (pytest) · orchestrator_eval.py · user_journeys.py · smoke.py
scripts/       up, setup, provision, seed_demo, run, reset, cost
```

Dependencies point one way: `handlers → main_agent → tools → core`. A tool's `agent_tools.py` imports `main_agent.context` for the handler contract; `tools.py` and `client.py` never import `main_agent`, because they run in the MCP server process.

## Who owns what

| Data | Owner |
|---|---|
| Messages, threads, people | Mattermost |
| Code, PRs, approvals | Gitea |
| Tickets, status, assignee | Redmine |
| Runbooks, catalogue | BookStack |
| Feature cards, links between sources, versioned requirements, reviews, action receipts | **Mission Control (SQLite)** |

## What a run looks like

```mermaid
flowchart TB
    m["Mention in a thread<br/>(or a yes to a pending draft)"]
    f["handlers/chat: filter, dedupe, fetch the thread<br/>the thread is the context"]
    s["Sonnet picks the next tool<br/>(from 24)"]
    t["Tool runs via MCP<br/>Haiku workers for heavy work"]
    h{"Host rules check<br/>(enforced in code)"}
    w["Waits for a person<br/>a yes, or approval via SSO"]
    r["Short reply (1–3 sentences, links)<br/>run recorded at /runs"]

    m --> f --> s --> t --> h
    t -->|repeats, up to 12 steps| s
    h -->|ticket, message, merge,<br/>push to someone else's branch| w
    h --> r
```

| Someone says | Orchestrator (Sonnet) calls | Worker (Haiku) | Result |
|---|---|---|---|
| a link or id (`http://localhost:3080/issues/31`, `#31`, `acme/sessions#1`, a page or message link) | `read_link` first, then whatever the request needs | none | handled with the full item in hand (description, comments, thread) |
| a question, or "do you know?" under one | `search_all_sources` (one or more queries) | none | two or three sentences with links; says which systems were down |
| "please fix this bug" / "add this" in a thread | `post_thread_update`, `list_repo_files` / `get_pull_request`, `read_repo_files`, `write_code_change`, `open_pull_request` | `write_code_change` writes complete file contents | a PR on a new `coworker/` branch into main (or into the PR's branch if the thread is about a PR) |
| shares a PR | `review_pull_request` | reviews the diff: against the feature's agreed requirements if any, else a general review; plus merge status | the problems in a sentence or two and "Want me to fix it?"; a plain "yes" then runs the fix |
| "track feature X for repo PR n" | `create_feature` | none | card with repo, PR and thread linked |
| "record this decision" | `find_feature`, `record_feature_decision` | extracts one testable requirement | new definition version; out-of-date reviews named |
| "where are we on X?" | `find_feature`, `get_feature` | none | short status with the card link |
| "open a ticket" → "yes" | `create_ticket` (first call saves the draft; after the asker's yes, the saved draft is created) | none | Redmine issue, idempotent per thread and subject |
| "add this to the runbook" / "this page is wrong" → "yes" | `read_link` / `list_doc_books`, `write_doc_page` (first call saves the draft; after the asker's yes, the saved draft is written) | none | a section added to a BookStack page, a new page, or a corrected page; idempotent per thread and content; BookStack keeps the old revision |
| a data question ("which customers…", "top issues…") | `create_data_report` | none: code filters, groups and counts | the headline numbers and a link to a report page `/reports/<id>` |
| "update that PR" | `write_code_change` on the PR's branch, `push_to_pull_request` | writes the files | pushed directly to `coworker/` PRs; anyone else's branch → approval link |
| "merge it" | `get_pull_request`, `merge_pull_request` | none | an approval link; merged only after someone signs in (simulated SSO) and approves |

Prompts live next to the code that uses them: `main_agent/prompts/` (`orchestrator.md`, `guard.md`), `tools/gitea/prompts/` (`review-pr.md`, `review-code.md`, `verify-finding.md`, `write-change.md`) and `tools/features/prompts/record-decision.md`.

**Writes that reach people are bound to a draft.** `create_ticket`, `send_chat_message` and `write_doc_page` first save the exact draft (per thread and tool) and write nothing. Only a clear yes ("yes", "ok", "sure, go ahead"; not "ok, but…" or "yes?") from the person who asked, in a later message, carries it out, and the saved draft is used whatever the model passes then. A yes from someone else is refused. One pending draft per kind per thread: a new draft of the same kind replaces the old one.

**Approvals need a second person.** The person who asked for a merge or push cannot approve it; this is enforced in `store.decide_approval` and explained on the approval page.

**Checks on model output:**
- Decision: the cited source post must exist in the thread, the superseded requirement must be active, and the expected version is checked when writing, so two people recording at once cannot both win.
- Requirements review: exactly one finding per active requirement; unknown ids dropped, evidence paths must exist in the diff, unsupported "supported" findings downgraded, truncated diffs noted.
- Second check: each claimed problem (requirement conflicts and general-review problems) goes to a separate Haiku call (`tools/gitea/prompts/verify-finding.md`) that tries to refute it. Rejected conflicts become "not enough evidence"; rejected general problems are dropped. If that call fails, the finding is kept.
- Code changes: ≤5 files, no paths outside the repo, never pushed to an existing branch, idempotent per action key, marked "not tested".

## MCP tools

Each tool folder's `tools.py` registers its tools with `@mcp_tool`; `tools/server.py` serves them all over stdio. Names follow `verb_noun`: `get_` one item by id, `list_` everything of a kind, `search_` by query, `read_` full content, then `create_` / `write_` / `save_` / `send_` / `open_` / `push_` / `request_` / `execute_` for writes.

| Folder | Tool | R/W | Notes |
|---|---|---|---|
| features | `find_feature` | R | name → PR → thread |
| features | `create_feature` | W | idempotent by name |
| features | `link_feature_source` | W | kinds: pr, ticket, doc, thread, repo; role: requirement, background, context; PRs can nest under a ticket |
| features | `get_feature` | R | active criteria, version, docs (with fingerprint), tickets with their PRs, latest reviews |
| features | `save_feature_requirement` | W | adds the requirement and moves the version on in one transaction (`BEGIN IMMEDIATE`) |
| features | `save_pull_request_review` | W | stores commit SHA and definition version; flags the review stale if either moved during the review |
| gitea | `get_pull_request_diff` | R | metadata, head SHA, diff capped at 20 KB, flagged if truncated |
| gitea | `read_pull_request_files` | R | full content (at the PR head) of up to 3 files the PR touches |
| gitea | `list_repos`, `list_repo_files`, `read_repo_files` | R | repos, default branch and file tree, file contents at a ref |
| gitea | `open_pull_request` | W | commits to a **new `coworker/` branch** cut from the base branch and opens a PR into it; ≤5 files; idempotent per action key; reconciles by branch name |
| gitea | `push_to_own_pull_request` | W | only onto `coworker/` branches |
| knowledge | `search_all_sources` | R | BookStack, Redmine, Gitea (PRs, issues and every repo README) and Mattermost search in one call; links in the query are opened directly (`opened`); a down system is listed, not fatal |
| knowledge | `read_link` | R | reads one item in full by link or id: Redmine ticket (with comments), Gitea PR / issue / file / repo (README and file list), BookStack book or page, Mattermost message with its whole thread |
| analysis | `create_data_report` | R (+ saves a report) | tickets, PRs or chat → filter, group, count in `tools/analysis/grouping.py` |
| bookstack | `list_doc_books`, `write_doc_page` | R, W | `create` a page in a book, `append` a section to a page, or `replace` a page; new pages and sections end with "Written by @coworker for @user" and a link to the thread |
| redmine | `list_ticket_projects` | R | projects a ticket can go to |
| redmine | `create_ticket` | W | idempotent; writes `mck-ref: <action key>` into the issue so an interrupted write can be reconciled. Filed as the requester (admin key + `X-Redmine-Switch-User`, same login as in Mattermost), with "handled by @coworker" in the description; falls back to the admin if Redmine has no such user or they cannot add issues there |
| mattermost | `search_chat_channels`, `send_chat_message` | R, W | find a team's channel; post as @coworker to `~channel` or `@user`, idempotent per action key |
| approvals | `request_approval` | W (approval only) | kinds `merge_pr` or `push_to_pr` (stored values); nothing changes in Gitea |
| approvals | `execute_approval` | W | only in the `approved` state, once; refuses if the PR moved since |
| expense_requests | `<skill>_<function>` | R | team skill tools, e.g. `expense_requests_get_approval_route` |

## Data model (SQLite)

- `features (id, name, summary, version, area, …)`: `area` groups cards on the dashboard
- `sources (feature_id, kind, native_id, url, title, role, parent_id)`: unique per feature, kind and native id
- `criteria (feature_id, version, text, source_url, author, status, superseded_by, is_fixture)`: every version is kept
- `reviews (feature_id, repo, pr_number, commit_sha, definition_version, verdict, summary, findings, notes, …)`: every review is kept
- `actions (key, kind, state, payload, external_id, …)`: ticket confirmations; states are `awaiting_confirmation → creating → done | failed | pending_reconciliation`
- `events (post_id)`: a replayed WebSocket event is handled once
- `activity (feature_id, text, url, actor, created_at)`: the card's history
- `approvals (id, kind, title, payload, state, requested_by, decided_by, …)`: critical actions; `pending → approved | rejected`, then `approved → executed | failed`, each transition once
- `reports (id, title, payload, requested_by, thread_url)`: analyses shared in chat
- `runs (post_id, user, text, intent, feature_id, status, error, duration_ms, tools, models, replies, trace)`: observability, one row per handled message; `trace` is the step-by-step record

A review shows **Needs recheck** when the definition version has moved past the version it checked, or the PR head is no longer the commit it reviewed.

## Observability

Each handled message is one **run**: intent, feature, every MCP tool call (name, ms, ok), every model call (model, step, tokens in/out, ms), outcome (`ok`, `error`, `needs_input`, `blocked`), the guard's verdict, the estimated cost at list prices, duration and the replies sent (to check their links). Each run also keeps a **trace**, in order: the context the orchestrator was given, each Sonnet step (what it wrote and which tools it chose), each tool call with its input and output (capped at 3,000 characters each), the MCP calls and Haiku worker calls made inside it, and the final answer. Runs are stored in SQLite and shown at `/runs` (and `/api/runs`). Each run on `/runs` has **Copy trace**: the same content as the page, as plain text plus the Mattermost thread link, ready to paste into a bug report. `scripts/run.sh` also writes everything to `logs/run.log`. Use this to compare two reviews of the same commit, or to see why a step failed.

## Failure behaviour

| Situation | Behaviour |
|---|---|
| A workflow step fails | The coworker replies `⚠️ I couldn't finish that: <reason>` in the thread |
| No Claude key | AI steps reply that a key is needed; tracking and status still work |
| A source is down | The dashboard shows the last known value marked "Last known", or "Unavailable"; a review stops with an error rather than guessing |
| Ticket POST times out | The action is marked `pending_reconciliation`; the next attempt searches Redmine for the `mck-ref` before creating anything |
| The WebSocket drops | The listener reconnects with exponential backoff (up to 30 s) |
| The bot's own posts, system posts, a replayed event | Ignored |
