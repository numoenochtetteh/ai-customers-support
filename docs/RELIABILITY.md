# Reliability, Configuration and Recovery

Operational reference for [AI Customer Support Automation](../README.md). This document preserves the implementation and recovery details separately from the portfolio overview. Commands that contact providers, send email or write database records are identified below; documenting them does not execute them.

## Configuration

`app/config.py` loads `.env` without overriding existing environment variables. Gmail uses OAuth credentials independently of the Gemini API key. Settings are read when modules are imported; restart workers or interactive kernels after changing them.

| Setting | Default or example | Behavior |
| --- | --- | --- |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REFRESH_TOKEN` | Required | Gmail OAuth credentials; `gmail.modify` scope |
| `GOOGLE_API_KEY` | Required for live AI | Discovered by the Gemini provider from the environment |
| `DATABASE_URL` | Required | Direct PostgreSQL or session-mode pool connection |
| `CLASSIFIER_MODEL` / `AGENT_MODEL` | Code: `google:gemini-helium`; example: `google:gemini-3.5-flash-lite` | Explicit environment settings take precedence over code defaults |
| `POLL_INTERVAL_SECONDS` | Code: `60`; example: `30` | Delay between poll cycles |
| `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD` | `admin` / empty | API Basic authentication; an empty password denies access |
| `DEMO_ALLOWLIST_ENABLED` | `true` | Require allowed sender, reply recipient and thread participants |
| `DEMO_ALLOWED_SENDERS` | Empty | Comma-separated exact mailboxes; empty denies customer processing |
| `GEMINI_REQUEST_INTERVAL_SECONDS` | `12.1` | Minimum attempt spacing; may only be increased |
| `GEMINI_REQUEST_BUDGET` | `20` | Rolling 24-hour attempts, including failures; range 1-20 |
| `GEMINI_REQUEST_HISTORY` | `.runtime/gemini-request-history.json` | Writable ledger path; relative paths resolve from the process working directory |
| `GEMINI_MAX_RETRIES` | `3` | Additional attempts per model request; range 0-3 |
| `GEMINI_MAX_RETRY_DELAY_SECONDS` | `120` | Maximum automatic retry wait; positive and no greater than 120 seconds |
| `PROCESSING_MAX_ATTEMPTS` | `3` | Maximum message-processing attempts; range 1-10 |

Use [.env.example](../.env.example) as a template without overwriting an existing `.env`. Keep secrets out of source control, logs, screenshots and issue reports. The optional `scripts/get_refresh_token.py` helper performs a live OAuth flow and prints credentials: run it only in a private local terminal and do not capture or share its output.

The Python dependency is `pydantic-ai-slim[google]>=2.83.0`; the lockfile fixes the installed dependency set. `psycopg[binary]==3.2.9` remains pinned. Model availability and provider quotas must be checked for the configured project; model names alone do not establish free-tier eligibility or pricing.

## Shared Gemini request controls

The original evaluation controller was moved into `app/ai/request_control.py`; `evals/request_control.py` re-exports its classes and helpers for compatibility. Both production agents use one shared gate through `app/ai/runtime.py`. Every model request passes through it, including tool follow-ups, output-validation attempts and transport retries. Knowledge-base queries themselves are database calls, not Gemini requests.

Default policy:

- At least **12.1 seconds** between request reservations and **20 attempts per rolling 24 hours**. Failed attempts count toward the budget.
- An initial attempt plus at most **three retries** for HTTP 429/503 and transient `ModelConnectionError` failures, with **2/4/8-second** exponential backoff, request pacing and provider delay handling.
- Retry-After and Google RetryInfo delays are respected. A requested wait above **120 seconds** stops the operation rather than retrying early; the cooldown persists for later attempts.
- Explicit daily quota exhaustion stops without retrying and blocks further requests for **24 hours**. This conservative rolling policy may wait longer than a provider's actual reset.
- Other HTTP failures and certificate-verification failures stop without transport retry. Google SDK automatic retries are disabled to prevent hidden unpaced requests.
- Budget, quota or retry exhaustion propagates as an execution failure, rather than a valid model response or a passed business-rule evaluation.

The runtime owns an asynchronous HTTP client per request so API threads do not share connection pools across event loops. The synchronous classifier and support interfaces remain available.

The ledger stores timestamps and cooldowns, not prompts, credentials or email bodies. OS file locks coordinate threads, event loops and processes sharing the same path on Windows or Unix. They do not coordinate independent filesystems, machines or provider consumers. Keep the ledger directory persistent and use an absolute path when workers have different working directories. Do not delete ledger/cooldown files to bypass a quota stop.

Evaluations use a separate ledger and a single owned event loop. Their synchronous decision function runs in a worker thread, with agent requests marshalled back to that loop. Existing scenarios and `SectionMatches` / `ActionMatches` scoring are unchanged. Stop other consumers and reserve quota before a live evaluation; separate ledgers do not provide a combined project budget. See [evals/README.md](../evals/README.md) for runner options and its Windows CLI locking requirement.

## Demo content and recipient boundary

Allowlisting is enabled by default. Populate it with controlled test mailboxes before processing demo mail. The inbound sender and Reply-To recipient must both pass; Gmail's send method validates them again immediately before constructing the reply.

Malformed or multiple mailbox values, duplicate routing headers and non-allowlisted thread participants are rejected before tickets/messages are created or email content is sent to AI. Prior outgoing messages must also have allowed recipients. Normal rejected messages retain only event metadata, including the Gmail message ID and a fixed rejection reason, rather than subject/body content. If a previously attempted send exists, a newly rejected boundary requires human review instead of treating delivery as resolved.

Self-mail, Sent messages, auto-submitted mail and bulk/list mail have existing skip guards. Threads already assigned to a colleague through `needs-human` are not automatically answered, except that recovery still reconciles an earlier send before deciding how to complete its event.

This is an address-based demo restriction, not proof of sender identity. It does not replace SPF/DKIM/DMARC, prevent an allowed sender from pasting third-party information, or guarantee protection against prompt injection. Explicitly disabling `DEMO_ALLOWLIST_ENABLED` opts out of this boundary; strict recipient parsing remains.

Processing logs omit reply bodies, and event failures use controlled error text or exception class names rather than raw provider/transport exceptions. The dashboard API uses a single HTTP Basic account; HTTPS is required outside local development. Browser session storage holds the Basic-auth value, so this is not a role-based or enterprise identity system.

## Database migrations and knowledge-base seed

Apply each migration once, in filename order, using the intended database's migration workflow:

1. [Create tables](../supabase/migrations/20261223142308_create_tables.sql): `events`, `tickets`, `messages`, `knowledge_base`, indexes and row-level-security enablement.
2. [Processing reliability](../supabase/migrations/20261229000000_processing_reliability.sql): adds `review_required`, `reply_state`, `reply_decision`, `sent_message_id` and a recovery index.

Stop older workers before the reliability migration. Unfinished legacy events are assigned `reply_state='sending'` because older code did not persist send intent and may already have delivered a reply. Recovery must reconcile them or require review; it must not blindly resend. Existing event status values and API routes remain compatible. The migration is not applied automatically by the application.

`DATABASE_URL` must use a direct connection or **session-mode** pooling. Transaction-mode pooling does not preserve the session advisory-lock contract. The backend database role must have the access needed by the schema; enabling RLS alone does not define a complete tenant authorization model.

The six files in `knowledge_base/` use filenames as section keys and `##` headings as entry titles. `list_sections()` returns section names; `get_section(section)` returns titles and content. Retrieval is an exact section query, not semantic search.

| Section | Seed entries |
| --- | ---: |
| brand-and-tone | 3 |
| escalation-rules | 2 |
| paddle-boards | 5 |
| shelving | 4 |
| returns-and-warranty | 3 |
| shipping | 3 |
| **Total** | **20** |

After migrations, this command **writes to the configured database**:

```bash
uv run --no-sync python -m scripts.seed_knowledge_base
```

The seed script upserts on `(section, title)`, updates matching content and leaves unrelated entries in place. Re-seeding overwrites matching dashboard edits. Importing the parser alone does not connect to the database. Knowledge-base content and the original seed approach are based on the [DataLumina course lesson](https://learn.datalumina.com/docs/customer-support-automation/knowledge-base).

## Event claiming and interrupted processing

`db.claim_event()` holds a PostgreSQL session advisory lock for the full processing attempt. Concurrent polls skip a busy claim without adding `ai-processed`. Writes and the pre-send state transition use the same locked connection; processing does not silently reconnect after losing that session.

A healthy slow worker cannot lose ownership through an expiring time lease. The lock is released when the worker's database session ends. A hung worker must be stopped and its session released before another worker can recover the event. This design does not provide a watchdog for stalled processes.

On later polls, database recovery candidates are combined with new inbox message IDs and deduplicated. Interrupted events can therefore be recovered even if the message is no longer in the inbox. Attempts are bounded; terminal human-review events are not automatically reopened.

## Send state and reconciliation

The pipeline persists a reply decision before moving through these states:

| State | Meaning and recovery behavior |
| --- | --- |
| `prepared` | Decision saved; a send has not been marked as started. A permitted retry can reuse the decision. |
| `sending` | Send intent committed before Gmail contact. After interruption, delivery is uncertain until positively reconciled. |
| `sent` | A successful Gmail message ID was persisted; database finalization can resume without resending. |

Before a retry sends anything, recovery checks for a Sent message linked to the exact inbound Message-ID or the deterministic outgoing Message-ID. A persisted successful Gmail response also provides delivery evidence when thread listing lags. A manual/legacy reply without a saved decision suppresses resending and requires review rather than inventing missing decision data.

After a send exception, the pipeline reads the thread again. Positive evidence permits completion; missing evidence or a failed reconciliation call leads to human review. Gmail send retries are explicitly disabled. A successful event is committed before the processed label is added, so a label failure cannot reopen a completed send.

Gmail and PostgreSQL do not share an atomic transaction, and Gmail does not offer this application an exactly-once send contract. A crash after committing intent but before sending may need review even though nothing was delivered. Delayed Sent visibility can also require manual resolution. Conservative handling reduces duplicate-send risk; it does not guarantee exactly-once delivery.

## Human review and recovery procedure

Model retry exhaustion, quota stops, ambiguous delivery and exhausted message-processing attempts remain `status='failed'` with `review_required=true`. The pipeline attempts to apply `needs-human` instead of `ai-processed`. If Gmail labeling fails, the database remains the review record; if the database is unavailable, the last durable state is used for later recovery. The unchanged dashboard shows failed status and error text.

For an event requiring review:

1. Inspect its error, attempts, send state, saved decision and any sent message ID in the authorized database/dashboard.
2. Inspect Gmail Sent and the original thread to determine whether a reply was delivered. Do not infer non-delivery solely from a timeout or an initially empty search.
3. If delivery is confirmed, resolve the case manually without resending. A colleague handles any required refund, replacement or other operational action.
4. If an operator deliberately retries a **confirmed-unsent** event, stop workers, resolve the underlying problem, and reset only the intended event's attempts/review flag and appropriate send state through an authorized maintenance workflow. Do not clear uncertain send state to force another attempt.
5. Restore processing only after checking the allowed recipients, database connection mode and available provider budget.

Removing a Gmail label alone does not reset a terminal review event. No automatic admin reset endpoint is implemented. Never delete quota history to force retries. This guide intentionally does not provide a blanket reset query for production events.

## Deployment requirements

The repository supports local Uvicorn execution, a Docker Compose API/poller pair and a `start.sh` entry point for hosts that provide `PORT`.

- The current Dockerfile copies the backend and installs runtime Python dependencies; it does **not** package `dashboard/dist`, seed scripts or knowledge-base source files. Build/serve or explicitly package the dashboard separately and seed from the checkout.
- Compose exposes the API on host loopback port 8080 and starts a separate live poller. Its current services do **not** mount a persistent shared ledger. Without an explicit shared directory, API-triggered polls and the poller each have independent request budgets. Avoid concurrent consumers until this is addressed in the deployment.
- Place `GEMINI_REQUEST_HISTORY` in persistent storage shared by all workers that need one pacing budget. Worker restarts within a container and container recreation have different persistence behavior; do not rely on an ephemeral container layer.
- For local/process hosting, build the frontend first; FastAPI serves it only if `dashboard/dist` exists. `start.sh` starts a background poller and then Uvicorn. It does not independently supervise or restart a poller that exits while the API remains healthy.
- Supply credentials through private environment configuration, use HTTPS for the dashboard/API, apply migrations before workers start and keep `DATABASE_URL` in direct/session mode.
- Free-tier hosts may sleep, cold-start, limit worker execution or discard local files. Continuous inbox polling is not guaranteed by a successful web health check. `/health` reports application availability, not Gmail, Gemini, database or poller readiness.

These requirements describe the existing configuration and its limits. No hosting changes, deployments or migration execution are part of the README rewrite.

## Offline verification

Run from the repository root after `uv sync --locked`:

```bash
uv lock --check
uv pip check
uv run --no-sync python -m scripts.test_offline
uv run --no-sync python -m compileall -q -x customer_question.py app evals scripts playground tests
uv run --no-sync python -c "import ast; from pathlib import Path; p=Path('playground/customer_question.py'); compile(p.read_text(encoding='utf-8'), str(p), 'exec', flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)"
cd dashboard
npm ci
npm run lint
npm run build
```

Dependency installation may access package registries. The offline test runner itself supplies fake configuration, disables model requests, mocks Gmail/Gemini/database operations and blocks external socket/database connections. Windows asyncio's internal loopback socketpair is permitted. It includes the original evaluation-controller tests.

The existing interactive `customer_question.py` uses Jupyter top-level `await`; ordinary `compileall` cannot compile it as a regular module. The separate command above compiles it with the appropriate flag without executing cells. See [playground instructions](../playground/README.md) before running any live cell.

Recorded reliability validation: **48 offline tests passed**, Python compilation passed, and frontend lint/build passed. The project maintainer also reports three previously successful live evaluation scenarios and successful Gmail delivery with database persistence. These historical live results are not a claim that all 18 golden scenarios passed or that the new failure/recovery paths were validated against real providers. Live PostgreSQL concurrency, migration behavior and provider failure modes still need separately authorized integration testing.

## Optional live checks

These commands consume Gemini quota. The second also reads the configured knowledge base; neither sends Gmail replies:

```bash
uv run --no-sync python -c "from app.ai.classifier import classify; print(classify('What sizes of paddle board do you sell?').model_dump_json(indent=2))"
uv run --no-sync python -c "from app.ai.decide import decide; print(decide('What sizes of paddle board do you sell?').model_dump_json(indent=2))"
```

`uv run --no-sync python -m app.poller` and the dashboard's manual inbox check perform **live email processing and can send replies**. Use a controlled test mailbox and an explicit demo allowlist. Do not publish output containing credentials, customer information or private knowledge-base content.
