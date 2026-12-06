# Cost

What the coworker costs to run, measured on the live stack, and what that means at company scale.

## Measured per run (6 December 2026, 16 live runs)

| Kind of run | Cost | Model calls | Typical time |
|---|---|---|---|
| Blocked by the guard | ≈ $0.0001 (rule match: $0) | 0–1 Haiku | 1–2 s |
| Question, ticket, message, merge request | $0.03–0.05 | 2–4 Sonnet | 3–12 s |
| Review a PR | ≈ $0.04 | 4 Sonnet + 2 Haiku | ≈ 25 s |
| Data question (report) | ≈ $0.045 | 3–4 Sonnet | ≈ 11 s |
| Write a fix and open a PR | $0.07–0.15 | 5–6 Sonnet + 1 Haiku | 20–45 s |
| **Median / mean** | **$0.04 / $0.041** | | |

Prices are list prices per million tokens (input / output): Sonnet 5.5 at $2 / $10 (orchestrator), Haiku 5.5 at $0.10 / $0.50 (guard and workers). They are set in `config.PRICES`.

**Where the money goes:** 96% of input tokens are Sonnet. The orchestrator re-reads its system prompt, its tool list (≈ 6,000 tokens) and the growing tool history at every step. Sonnet input is about 90% of the bill, Sonnet output about 9%, and all Haiku work about 1%.

## At company scale

| Assumption | Value |
|---|---|
| People using the coworker | 3,000 |
| Requests per person per working day | 2 |
| Working days per month | 21 |
| **Runs per month** | **126,000** |

| Scenario | Per run | Per month |
|---|---|---|
| Today (no caching) | ≈ $0.041 | **≈ $5,200** |
| With prompt caching of the stable prompt and tools | ≈ $0.014–0.020 | **≈ $1,750–2,500** |

The caching estimate assumes 80–90% of the orchestrator's input is read from cache ($0.10 per million instead of $2). With steady company-wide traffic the shared prefix (system prompt and tools) stays warm. The range covers lower hit rates for long tool histories.

For comparison, $5,200 a month is roughly the cost of one engineer-week, spread across 3,000 people.

## How to re-measure

- Each run on http://localhost:8000/runs shows its tokens and estimated cost. `/api/runs` returns the same data as JSON.
- `.venv/bin/python scripts/cost.py` lists every recorded run with its cost, plus the median, mean and the monthly estimate. Change the assumptions with `--people 5000 --per-day 3 --days 21`.
- After `evals/user_journeys.py` (the live user journeys, see [JOURNEYS.md](JOURNEYS.md)), the cost script gives a consistent sample to compare before and after a change.

## Levers, in order
1. **Prompt caching** of the orchestrator's system prompt and tools: about 60% less, with no change in quality.
2. **Fewer orchestrator steps:** combine reads (e.g. `get_pull_request` + `list_repo_files`), and give the orchestrator fuller tool results so it needs fewer follow-up calls.
3. **Route simple requests to Haiku** (questions, confirmations), measured against the journeys before switching.
4. **Per-team budgets and alerts** in production (PRODUCTION.md §2, §7).
