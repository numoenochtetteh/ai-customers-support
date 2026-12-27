# Customer support automation

## Gemini configuration and verification

The classifier and support agent both default to `google:gemini-helium` through
Pydantic AI's Gemini API provider. `load_dotenv()` makes `GOOGLE_API_KEY` available
to the provider; Gmail continues to use its separate OAuth credentials.
`CLASSIFIER_MODEL` and `AGENT_MODEL` can override these defaults. Existing shell
environment variables take precedence over `.env`, so clear any stale Claude
overrides in your PowerShell session before running the application.

The migration changes only the provider dependency, model settings, and setup
documentation. Prompts, Pydantic output schemas, knowledge-base tools, validators,
classification/escalation rules, Gmail integration, and database code are unchanged.
The dependency is `pydantic-ai-slim[google]>=2.83.0`; `uv.lock` includes
`google-genai==3.12.0`. `psycopg[binary]==3.2.9` remains unchanged.

Verified against the official documentation on December 23, 2026:

- [Pydantic AI Google provider](https://pydantic.dev/docs/ai/models/google/)
  documents the `google` extra, `google:` prefix, and `GOOGLE_API_KEY`.
- [Gemini Helium](https://aistudio.google.com/docs/models/gemini-helium)
  is stable and supports structured outputs and function calling.
- [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-helium)
  lists free-tier input and output. Actual access and quotas depend on your Google
  project; selecting the model does not force a billing-enabled project onto the
  free tier. Free-tier content may be used to improve Google's products.

Install and run offline checks from PowerShell at the project root:

```powershell
uv sync --locked
uv lock --check
uv pip check
uv run --no-sync python -m compileall -q app scripts
uv run --no-sync python -c "import pydantic_ai.models as m; m.ALLOW_MODEL_REQUESTS = False; from app.ai.classifier import classifier; from app.ai.agent import support_agent; print(classifier.model.model_name, support_agent.model.model_name)"
```

The last command constructs the agents but does not run them or access Gmail or
the database. Expected model names: `gemini-helium gemini-helium`.

When you are ready to make live AI requests, these optional commands test the
classifier and the complete decision flow without sending email:

```powershell
uv run --no-sync python -c "from app.ai.classifier import classify; print(classify('What sizes of paddle board do you sell?').model_dump_json(indent=2))"
uv run --no-sync python -c "from app.ai.decide import decide; print(decide('What sizes of paddle board do you sell?').model_dump_json(indent=2))"
```

The second command also reads the existing knowledge-base database when the
support agent calls its tools. These live commands were not run during migration.
`uv run python -m app.poller` starts live Gmail processing and can send replies;
do not use it for an offline or no-email test.

## Knowledge base

Implemented from the [course knowledge-base lesson](https://learn.datalumina.com/docs/customer-support-automation/knowledge-base).

The six Markdown files in `knowledge_base/` hold the course's Harbor & Pine
support content. Each `##` heading becomes one entry; the filename without
`.md` becomes its section key.

`app/db.py` provides `list_sections()` (alphabetical section names) and
`get_section(section)` (title/content dictionaries ordered by database ID).
The existing migration in `supabase/migrations/20261223142308_create_tables.sql`
already defines the required table and unique `(section, title)` constraint.

`scripts/seed_knowledge_base.py` reads UTF-8 Markdown and inserts or updates
entries using the course's parameterized upsert. It updates content and
`updated_at` for existing entries; it does not delete rows. Re-seeding overwrites
dashboard edits for matching entries.

The seed script has a `main()` guard and imports the database module only inside
`main()`, so importing the parser does not load settings or connect to the
database. It resolves the content folder relative to the script with `pathlib`
for Windows compatibility.

When you are ready to seed, use PowerShell from the project root:

```powershell
uv run python -m scripts.seed_knowledge_base
```

This command writes to the database. It has **not** been run during setup.
Before running it, the existing database migration must have been applied and
the existing application settings must be configured. No `.env` changes are
part of this setup. `psycopg[binary]` remains pinned to `3.2.9`.

Expected entry counts from the supplied files:

```text
brand-and-tone: 3 entries
escalation-rules: 2 entries
paddle-boards: 5 entries
returns-and-warranty: 3 entries
shelving: 4 entries
shipping: 3 entries
```

These files supply 20 entries across six sections. Existing unrelated database
rows, if any, are retained.
