# AI Customer Support Automation

An email support system that classifies customer requests, retrieves product and policy information through agent tools, and sends grounded replies or routes cases to a human. Built with Python, Pydantic AI, Gemini, Gmail, PostgreSQL and a React operations dashboard.

This project demonstrates applied AI engineering across structured model outputs, tool calling, deterministic business rules, external API integration, evaluation and failure recovery. It uses the fictional Harbor & Pine home and outdoor store as its support domain.

## Business problem and solution

Small support teams repeatedly answer product, assembly, shipping and warranty questions while handling requests that require judgment or operational authority. Automating replies alone can introduce incorrect promises, duplicate emails and missed escalations.

The system separates model-generated recommendations from application-controlled actions. Routine questions receive answers based on a maintained knowledge base. Refund requests, safety concerns, missing information and actions such as replacements are routed to a colleague. The automation proposes these actions; it does not execute refunds, shipments or exchanges.

## Key features

- **Structured triage:** classifies threads into paddle boards, shelving, returns and warranty, shipping, or other; identifies language and human-review needs.
- **Tool-based retrieval:** the support agent calls `list_sections` and `get_section` against PostgreSQL, including brand tone and escalation guidance. Retrieval is by section, without embeddings or a vector database.
- **Controlled decisions:** Python rules evaluate extracted issue details and decide whether to reply, request information or escalate.
- **Gmail integration:** polls incoming mail, preserves reply threading, applies processing labels and records inbound/outbound messages.
- **Operations dashboard:** displays tickets and conversations, processing events and failures, and editable knowledge-base entries; includes a manual inbox check.
- **Reliability controls:** shared Gemini pacing, bounded retries, demo allowlisting, durable send tracking and recovery of interrupted processing.

## System architecture

```mermaid
flowchart TD
    Inbox[Gmail inbox] --> Poll[Poller or authenticated manual inbox check]
    Poll --> Claim[PostgreSQL event claim and recovery]
    Claim --> Guard[Sender, recipient and thread guards]
    Guard --> Reconcile[Reconcile previous sends]
    Reconcile --> Classifier[Gemini classifier: structured triage]
    Classifier -->|Routine request| Agent[Gemini support agent]
    Classifier -->|Human needed or attachment| Decision[Python decision rules]
    Agent -->|list_sections / get_section| KB[(PostgreSQL knowledge base)]
    KB --> Agent
    Agent --> Decision
    Decision -->|Reply or escalation acknowledgement| Send[Persist send intent and send via Gmail]
    Send --> Records[(Tickets, messages and events)]
    Send -->|Escalation| Human[needs-human label and colleague follow-up]
    Reconcile -->|Prior send confirmed| Records
    Reconcile -->|Delivery uncertain| Review[Failed event requiring human review]
    Classifier -.-> Gate[Shared request gate and retry policy]
    Agent -.-> Gate
    UI[React dashboard] --> API[FastAPI with HTTP Basic authentication]
    API --> Records
    API --> KB
    API -->|Manual check| Poll
```

## Email processing workflow

1. Discover inbox messages and unfinished database events; acquire a per-message PostgreSQL session lock.
2. Apply self-mail/automated-mail guards and validate allowed senders, reply recipients and thread participants before storing customer content or calling AI.
3. Look for an existing linked Sent reply or a persisted successful send result. Uncertain previous delivery stops for human review.
4. Classify the thread. Attachments and classifier escalation signals bypass the support agent and use an acknowledgement.
5. For routine requests, retrieve knowledge-base sections through tools and generate a structured reply with issue details and confidence-related flags.
6. Apply deterministic rules. Insufficient knowledge, prohibited promises or actions requiring staff produce an escalation acknowledgement and proposed action.
7. Persist the decision and send intent, send the threaded reply, save the outbound message, and update ticket/event status and Gmail labels.

Business escalations receive an acknowledgement and `needs-human` label. Infrastructure failures and ambiguous sends are recorded as failed events requiring review; they are not silently marked processed.

## Technology stack

| Layer | Implementation |
| --- | --- |
| AI orchestration | Pydantic AI, structured Pydantic outputs, Gemini API |
| Backend | Python 3.13+, FastAPI, Uvicorn |
| Email | Gmail API and OAuth 2.0 with `gmail.modify` scope |
| Storage | PostgreSQL / Supabase, Psycopg, SQL migrations |
| Knowledge base | Six Markdown sections seeded as 20 PostgreSQL entries |
| Dashboard | React, TypeScript, Vite, Tailwind CSS, shadcn/ui and Radix UI |
| Evaluation | Pydantic Evals, 18 golden scenarios, Python unittest and mocks |
| Tooling | uv, npm, Docker and Docker Compose |

Model selection is configurable. The current `.env.example` selects `google:gemini-3.5-flash-lite`; code defaults remain `google:gemini-helium`. Environment values take precedence. This documentation does not change either setting or imply that historical results apply to every model.

## Reliability and security

The independent reliability work extends the course implementation with:

- A shared request gate for the classifier, support agent, tool follow-ups and retries: default spacing of 12.1 seconds and a local 20-attempt rolling daily budget.
- Bounded exponential backoff for HTTP 429/503 and transient connection failures, provider-delay handling, persisted cooldowns and a stop on daily quota exhaustion.
- An enabled-by-default demo allowlist that rejects unapproved senders and reply destinations before customer content reaches AI or database storage.
- Session-based event claiming, durable reply decisions/send intent, Sent-mail reconciliation and conservative handling of uncertain delivery.
- Explicit failed/review states when retries are exhausted, plus offline regression coverage and sanitized processing errors.

Dashboard API routes require HTTP Basic authentication; public deployment requires HTTPS. Allowlisting is a demo boundary, not sender authentication or a complete prompt-injection defense. See [reliability and recovery documentation](docs/RELIABILITY.md) for configuration, failure states and operational requirements.

## Validation

| Check | Recorded result and scope |
| --- | --- |
| Offline backend suite | **48 passing tests**, covering mocked Gemini, Gmail and database behavior, retries, pacing, allowlisting and recovery |
| Isolated dashboard demo suite | **8 passing tests**, covering fictional fixtures, in-memory edits, no-op polling, API isolation and local-only configuration; separate from the backend suite |
| Python and frontend checks | Python compilation, frontend linting and production build passed during the reliability implementation |
| Live evaluation | **Three previously successful scenarios**, as reported by the project maintainer; not a full-suite result |
| End-to-end integration | Previously successful **Gmail delivery with database persistence**, as reported by the project maintainer |

The evaluation dataset contains **18 scenarios** scored for section and action correctness. Not all 18 have been verified as passing live evaluations. Historical live results were not rerun for this documentation update, and live run artifacts are not included here. Offline tests do not establish real-provider accuracy or exactly-once email delivery.

Run the offline backend suite without real credentials or live services:

```bash
uv sync --locked
uv run --no-sync python -m scripts.test_offline
```

The runner supplies fake configuration, mocks service operations and blocks external network/database access. See [evaluation instructions](evals/README.md) for explicitly live runs and [the operations guide](docs/RELIABILITY.md#offline-verification) for compilation and frontend checks.

Run the eight dashboard demo tests separately, with the demo server stopped so the tests can use port 5177:

```bash
cd dashboard
npm run test:demo
```

These tests contact only a temporary local demo server, not Gmail, Gemini or the real database. See [demo verification](docs/DEMO.md#verification) for prerequisites and details.

## Local installation

Prerequisites: Python 3.13+, uv, Node.js/npm, a PostgreSQL or Supabase database, Gmail OAuth credentials and access to the configured Gemini model.

1. Clone the repository, enter its root directory and run `uv sync --locked`.
2. Copy `.env.example` to `.env` **only if `.env` does not already exist**. Fill in the settings below locally; never commit credentials.
3. Apply the database migrations and seed the knowledge base as described below.
4. Install and build the dashboard, then start the API:

```bash
cd dashboard
npm ci
npm run build
cd ..
uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` and sign in with the configured dashboard credentials. FastAPI serves the dashboard when `dashboard/dist` exists. For frontend development, run `npm run dev` inside `dashboard`; Vite proxies `/api` to port 8000.

| Configuration | Purpose |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` | Gmail OAuth credentials for a dedicated test mailbox |
| `GOOGLE_API_KEY` | Gemini API access |
| `DATABASE_URL` | PostgreSQL direct connection or session-mode pool; not transaction-mode pooling |
| `CLASSIFIER_MODEL`, `AGENT_MODEL` | Explicit Gemini model selections |
| `DASHBOARD_USERNAME`, `DASHBOARD_PASSWORD` | Dashboard API credentials; an empty password denies access |
| `DEMO_ALLOWLIST_ENABLED`, `DEMO_ALLOWED_SENDERS` | Keep enabled and add only controlled test addresses; empty denies customer processing |
| `POLL_INTERVAL_SECONDS` | Polling cadence; the example uses 30 seconds |

The repository includes a Gmail OAuth setup helper; it prints credential values, so use it only in a private local terminal and never publish its output. Full request-budget and retry settings are documented in [RELIABILITY.md](docs/RELIABILITY.md#configuration).

**Live processing:** after configuration and migrations, run `uv run --no-sync python -m app.poller` in a separate terminal. This contacts Gmail and Gemini and can send real replies. The dashboard's **Check inbox now** button also performs live processing.

## Database and deployment

Apply migrations in order through your database migration workflow:

1. [`20261223142308_create_tables.sql`](supabase/migrations/20261223142308_create_tables.sql): events, tickets, messages and knowledge base.
2. [`20261229000000_processing_reliability.sql`](supabase/migrations/20261229000000_processing_reliability.sql): review flags, durable reply state and recovery index. Stop older workers before applying it.

Then run `uv run --no-sync python -m scripts.seed_knowledge_base` against the intended database. This writes 20 knowledge-base entries; re-seeding overwrites matching dashboard edits. Neither migrations nor seeding run automatically at application startup.

For a configured Docker environment, `docker compose up --build -d` starts the API on `127.0.0.1:8080` and a separate live poller. The current image packages **only the backend**: it does not build/copy the dashboard or include seed files. Seed from the local checkout; serve the dashboard separately or explicitly include its build when preparing a deployment.

For process-based hosting, `start.sh` starts both the poller and Uvicorn using `PORT`. Provide secrets through the host environment, apply migrations first and ensure the host supports a continuously running worker. The [deployment notes](docs/RELIABILITY.md#deployment-requirements) cover HTTPS, persistent storage and the separate-container request-ledger limitation. These are deployment instructions, not a claim that the supplied configuration provides production high availability.

## Dashboard previews

All screenshots below show **fictional demo data** from the isolated local dashboard. Customer names, `example.com` addresses, conversations and processing events are synthetic; the screenshots are not evidence of live AI execution.

### Events

![Events dashboard showing fictional demo processing records](docs/screenshots/events.png)

Processing status, attempt counts and errors make retry exhaustion and ambiguous delivery visible for human review.

### Tickets

![Tickets dashboard showing fictional customers and support categories](docs/screenshots/tickets.png)

Browse customer requests by subject and category; select a ticket to inspect its conversation and any proposed action.

### Knowledge base

![Knowledge-base editor showing paddleboard sizing guidance in the fictional demo](docs/screenshots/knowledge-base.png)

Review and edit product guidance, brand tone and escalation rules. Demo edits stay in memory and reset on reload.

### Launch the isolated local demo

From the repository root:

```bash
cd dashboard
npm ci
npm run demo
```

Skip `npm ci` if dependencies are already installed. Open **http://127.0.0.1:5177**; the demo opens signed in. No backend, credentials, Gmail, Gemini or database connection is needed. Inbox checks are no-ops, and reloading restores the sample data. Stop with **Ctrl+C**. See the [local demo instructions](docs/DEMO.md) for prerequisites and isolation details.

## Known limitations

- **Free-tier hosting:** sleeping services, cold starts and ephemeral storage can interrupt polling or reset a local ledger, depending on the host. Continuous email processing requires an active worker.
- **API quotas:** one email can consume several model requests. Local pacing does not account for other applications using the same provider project; production and evaluation ledgers are separate.
- **Ambiguous delivery:** Gmail and PostgreSQL do not share an atomic transaction. Exactly-once delivery is not guaranteed; uncertain sends require human review rather than blind resending.
- **Deployment coordination:** session locks require a direct/session-mode PostgreSQL connection. Pacing coordinates only processes using the same filesystem ledger; the supplied Compose services do not mount a shared persistent ledger.
- **AI and retrieval:** section-based retrieval is limited to the curated knowledge base. Classification, escalation detection and reply quality remain model-dependent; attachments are escalated rather than interpreted.
- **Demo security:** authentication is a single Basic-auth account, without role-based access. Use controlled mailboxes and synthetic data; do not treat this as a complete enterprise support/security platform.

## Attribution and independent work

The original customer support automation architecture and Harbor & Pine example domain are based on the **DataLumina customer support automation course**, including its [knowledge-base lesson](https://learn.datalumina.com/docs/customer-support-automation/knowledge-base).

Independent work in this repository adds the shared Gemini request-control implementation, provider-aware retry and quota handling, demo sender/recipient restrictions, durable send reconciliation, interrupted-event recovery, explicit human-review failures and the 48-test offline verification suite. These changes retain the course business rules and evaluation scenarios while addressing failure modes encountered when connecting AI decisions to email delivery.
