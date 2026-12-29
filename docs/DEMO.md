# Local dashboard demo

This mode runs the existing dashboard with fictional, in-memory data for portfolio screenshots. No Python API, database, Gmail connection, Gemini key or `.env` file is needed. Replies are hand-authored examples based on the repository's knowledge base, not newly generated or recorded model output.

## Launch

From the repository root:

```bash
cd dashboard
npm ci
npm run demo
```

`npm ci` installs dependencies from the lockfile and may contact the package registry; skip it if dependencies are already installed. Open **http://127.0.0.1:5177**. The demo opens signed in. After logging out, use username **demo** and password **demo**, or reload the page.

Use Node.js 22.18+ or 24+ for the built-in TypeScript support used by `npm run test:demo`.

## Screenshot content

- **Tickets:** eight conversations with fictional customer names and `example.com` addresses. They cover paddleboard sizing, missing shelving hardware, Amazon returns, warranty coverage, refund escalation, replacement-part shipping and a late-order escalation.
- **Conversation details:** select a ticket to show the support response. The missing HP-S3 screws ticket includes a four-message exchange and the proposed `ship-hardware-kit` action; its acknowledgement makes no shipment promise.
- **Events:** representative processed/skipped events and clearly fictional retry-exhaustion and ambiguous-delivery review failures.
- **Knowledge base:** all 20 entries from the six existing Markdown files, loaded locally. Save changes for a screenshot without modifying those files or database records.

The layout, styling, tabs, status badges and controls are unchanged. The browser title identifies the local demo without adding a banner to screenshots. Label published screenshots as **fictional demo data**; they are not evidence of live AI execution. Dates are fixed for repeatable screenshots, with the dashboard's existing browser-local date formatting.

## Isolation and reset

- A separate `vite.demo.config.ts` replaces only the dashboard API import with a demo implementation. Normal `npm run dev`, `npm run build`, backend code and deployment configuration are unchanged.
- The server binds to `127.0.0.1:5177`, refuses public host overrides and does not load environment files. Demo build and preview commands are rejected.
- No API proxy is configured. HTTP `/api` calls return 410 rather than forwarding anywhere; the browser policy restricts connections to the local demo origin.
- **Check inbox now** is an in-memory no-op returning zero messages. It cannot poll Gmail, call a model or create real records.
- Knowledge-base edits affect only the current in-memory demo instance. Reload resets data and authentication. Demo login never reads or writes the real dashboard's session-storage credential key.
- Unsupported demo operations fail locally; there is no fallback to the live API.

Stop the demo with **Ctrl+C**. Do not launch `app.poller`, `start.sh` or Docker Compose for screenshots. No database migration or seed command is necessary. Do not use this local-only mode as a hosted/public demo.

## Verification

With the demo server stopped (tests reserve port 5177):

```bash
cd dashboard
npm run test:demo
npm run lint
npm run build
```

Tests exercise fixture content, in-memory edits, no-op polling, unsupported operations, local server isolation, import replacement, and rejection of demo builds/public binding. They make HTTP requests only to the temporary local demo server and do not start the backend or connect to real services.
