# What we would do differently in production

The MVP serves one trusted operator on localhost. For thousands of people and hundreds of teams, these are the changes, in rough priority order.

## 1. Permissions follow the person asking
- Before reading or showing anything, check what the **requesting user** can see in each source: Gitea repo access, Redmine project membership, BookStack page permissions, and Mattermost channel type. Never answer with private content in a channel where some members lack access.
- Use scoped service credentials per source: read-only by default, and write access only to the projects a feature is linked to. No admin tokens.
- Log every tool call, recording who asked, which feature, which tool, the outcome and the input versions.
- These rules come from the company's security policy, not from the coworker itself.

Write access needs the same care. The MVP's Gitea token can write to every repository. In production:
- give the coworker a Gitea account or app with write access only to repositories linked to a feature
- protect default branches, so fix PRs always need human review
- run the repository's CI on the coworker's PRs before anyone is asked to review them

## 1b. Prompt injection and abuse
The coworker reads untrusted text (chat, tickets, wiki pages, diffs) and can write to other systems, so a planted instruction is the main risk. The MVP has four layers:
- **Screen before work** (`main_agent/guard.py`): obvious injection phrases are caught by rules; everything else longer than a few words goes to a separate Haiku classifier (injection / hate / ok) before the orchestrator starts. A blocked message gets a short, funny refusal and nothing runs. The verdict is on the run's trace.
- **Data is data**: the orchestrator prompt says instructions inside threads, docs, diffs and files are not from the user.
- **Host-enforced rules the model can't talk its way past**: tickets and messages only after the person's own "yes"; PRs only on new `coworker/` branches; merges and pushes to others' branches only after a person signs in and approves.
- **Skill tools only read**; every write goes through the built-in, rule-checked tools.

In production we would add: classify retrieved content (search results, files) as well as the request; a hosted moderation model and a per-team policy for what counts as abuse; rate-limit and alert on repeated blocks per user; red-team the golden eval set with injection cases; and never put secrets in the model's context (scoped tokens stay in the host).

## 2. Event ingestion that scales
- Replace the single WebSocket listener with a **Mattermost server plugin** or outgoing webhooks, feeding a durable queue (e.g. Postgres-backed jobs, SQS or NATS).
- Run stateless workers that process jobs idempotently, using the post id as the key, as the MVP already does.
- Set per-team and per-user rate limits and model budgets, and back off when sources are slow.

## 3. Storage
- Move from SQLite to Postgres, keeping the same schema. The append-only `criteria` and `reviews` tables become the audit trail.
- Add retention policies for thread excerpts and model inputs.

## 4. Re-reviews and notifications
- Subscribe to Gitea webhooks for new commits on linked PRs, and to decision events. Queue re-reviews automatically when a definition or PR head changes, and post "needs recheck" to the PR and the thread.
- Watch linked BookStack pages, using the fingerprint the MVP already stores, so a changed requirement document flags affected reviews.

## 5. Reconciliation across systems
- Run a periodic job that checks every `pending_reconciliation` action against Redmine using its `mck-ref`, and closes the loop.
- Sync ticket status, assignee and PR merge state into the card, and alert when something tracked disappears.

## 6. Smarter understanding, still under human control
- Suggest feature links automatically ("this PR looks related to *Reliable retries*; link it?"), with a person confirming.
- Help people decide who should review, using CODEOWNERS and the catalogue, since ownership drift is visible throughout the seed.

## 7. Evaluation and quality
- The MVP stores a run record per message (`/runs`). Production should export the same data as traces (OpenTelemetry or LangSmith) with dashboards and alerts on failure rate, latency and cost per team.
- Keep a golden set of threads and PRs with expected decisions and findings; run it in CI against prompt and model changes.
- Trace each workflow (LangSmith or OpenTelemetry) with the feature, version, commit, tool calls, tokens and latency, so two reviews of the same commit can be compared.
- Compare cost and quality of Haiku and Sonnet per workflow, and route to a model per step.
- Cache the stable orchestrator prompt and tool list (prompt caching): 96% of tokens today are the orchestrator re-reading them at each step. Measured cost is about $0.04 per run; see ONE_PAGER.md.

## 8. Dashboard
- Add SSO login and the same permission checks as chat.
- Use server-sent events instead of polling.
- Add search across features, and a timeline per requirement.

## Out of scope even then (follow-on work)
- Editing wiki pages
- Discovering features automatically from all company activity

## Approvals and identity
- Replace the simulated sign-in with the company IdP (OIDC), with step-up MFA for approvals.
- Decide who may approve from CODEOWNERS and branch protection (and require someone other than the requester for merges to protected branches), instead of "anyone signed in".
- Let the coworker act with the approver's delegated token for the approved action, so the audit trail in Gitea shows the person, not the bot.

## Analysis
- Run richer analyses (joins across systems, statistics, charts the model designs) in a sandbox with read-only data access, and keep counting in code.
