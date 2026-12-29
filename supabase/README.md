# Supabase

This directory holds the local configuration for your Supabase project, along with the migrations, functions, and seed data you add over time. Commit it to version control, but leave out local CLI state such as `.temp/` and any file with secrets, like `functions/.env`.

Run `supabase --help` to see what the CLI can do, or read the [local development guide](https://supabase.com/docs/guides/local-development).

[Supabase](https://supabase.com) is an open source Postgres development platform.

## Reliability migration

`migrations/20261229000000_processing_reliability.sql` adds durable reply state and
human-review metadata without changing existing event status values. Apply it with
old workers stopped, before starting the updated application. Unfinished legacy
events are marked as potentially sent so recovery never blindly duplicates them.
This migration has not been applied automatically. The application's event locks
require a direct database connection or session-mode pooling, not transaction-mode
pooling. See the root README for recovery and demo-allowlist configuration.
