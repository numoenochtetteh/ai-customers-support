# Running evaluations on Gemini's free tier

From PowerShell in the project root:

```powershell
# Offline verification and case listing (no model requests)
uv run --no-sync python -m unittest evals.test_request_control -v
uv run --no-sync python -m evals.run_evals --list

# Live: one case
uv run --no-sync python -m evals.run_evals --case slow-leak-first-contact

# Live: first two cases, or a later small batch
uv run --no-sync python -m evals.run_evals --limit 2
uv run --no-sync python -m evals.run_evals --offset 2 --limit 2

# Live: select multiple named cases
uv run --no-sync python -m evals.run_evals --case angry-refund --case unknown-topic

# Full dataset, only when ready; the quota guard may stop before completion
uv run --no-sync python -m evals.run_evals
```

All original cases, expected outputs, and the SectionMatches/ActionMatches scoring
remain unchanged. Cases run serially, with a report for each completed or failed
case. Infrastructure failure stops the batch with exit code 2 and lists cases not
run; an incorrect model prediction remains a scored assertion, not a retry.

Every model request is paced at least 12.1 seconds apart across both agents,
including tool follow-ups, validation attempts and transport retries. HTTP 429
and 503 receive at most three retries with 2/4/8-second exponential backoff, also
respecting the request pacing and Google's Retry-After/RetryInfo delay. A requested
delay over 120 seconds stops the batch rather than retrying earlier. SDK retries
are disabled to prevent hidden unpaced attempts. Other HTTP errors stop the run.

The unchanged synchronous decision function runs in a worker thread; its agent
calls are marshalled onto one asyncio event loop using async Agent.run(). A fresh
Google provider uses an explicitly owned async HTTP client, created and closed on
that same loop. No client is reused across loop lifetimes. Evaluation overrides
use the shared request wrapper with the evaluation ledger; production agents now
use that wrapper with their own shared ledger. Prompts remain unchanged.

The ignored `.request-history.json` records request-attempt timestamps only. It
conservatively caps these evaluations at 20 attempts in a rolling 24 hours, including
failed attempts, across CLI invocations. Google's actual daily reset is midnight
Pacific, so this local guard can wait longer. An explicit daily-quota error blocks
further evaluation attempts for 24 hours. `--request-budget N` lowers the local
total allowance (1-20); it is not an additional allowance. Do not delete the history
to bypass quota protection. A Windows file lock prevents concurrent CLI runners.

The runner cannot count usage from the playground, poller, another machine, or
another API key on the same Google project. Stop other consumers while evaluating
and reduce the budget to reserve quota for them. An ambiguous 429 is retried only
within the bounded policy; Google remains authoritative about project quota.

Live evaluation sends golden test emails and relevant knowledge-base content to
your configured Gemini API. Knowledge-base queries use read-only PostgreSQL
transactions. No Gmail methods or poller are invoked, and no application database
records are written. No dependencies, credentials, model, or billing settings are
changed. `psycopg[binary]==3.2.9` remains pinned.

Only offline tests were run during this change; no live evaluation was executed.

## Shared production controls

The implementation now lives in `app/ai/request_control.py`; the evaluation module
re-exports it for compatibility. Production agents use the same wrapper with their
own shared ledger. This does not change any golden scenario or evaluator. The
controller also retries transient `ModelConnectionError` failures, persists provider
cooldowns, and uses cross-platform per-ledger OS locks. Run every offline regression
check with `python -m scripts.test_offline`; it supplies fake configuration and
blocks live model/database/network access. Existing standalone test commands remain
available. Production and evaluation ledger budgets are separate; do not run them
concurrently against the same project quota.
