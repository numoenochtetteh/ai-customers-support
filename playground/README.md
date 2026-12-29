# Customer-question playground

Open the project root in VS Code. Install/enable the Microsoft Python and Jupyter
extensions, then select `.venv\Scripts\python.exe` with **Python: Select Interpreter**.
Open `customer_question.py`, click **Run Cell** above the setup cell, and select the
same `.venv` interpreter as the Interactive window's kernel. The project already
includes `ipykernel` in its development dependencies; `uv sync --locked` installs it
if needed.

Run cells from top to bottom. The setup handles imports whether Interactive starts
in the project root or the playground directory; it loads the root `.env` without
printing credentials or overriding existing environment variables. Restart the
kernel after changing credentials or model configuration. If a shell variable
overrides `.env`, clear that stale variable before launching the kernel.

The input starts with **My board loses air overnight.** Change `question` and,
optionally, `has_attachments`. Only the cell labelled **LIVE AI** contacts Gemini
and reads the database. It sends the question and relevant existing knowledge-base
entries to Gemini, consuming the configured project's API quota. Run it once, then
inspect the later cells repeatedly without generating additional requests.

The file uses Jupyter's top-level `await`; run its `# %%` cells in VS Code
Interactive, not `python playground/customer_question.py`. The worker thread avoids
the running-event-loop errors caused by calling the application's synchronous
agents directly in Jupyter. No `nest_asyncio` changes are needed.

`flow.py` calls the existing `decide()` once. Temporary wrappers capture the actual
classifier/support results; they do not duplicate the decision rules or call either
agent a second time. The real support tools query the real knowledge base through
PostgreSQL read-only transactions. No records are inserted, updated or deleted.
Gmail delivery, the mail-processing pipeline and the poller are not run.

Inspect:

- `trace.question`: input used for this run.
- `trace.classification`: validated `Classification`.
- `trace.tool_events`: KB function calls, arguments and returned content.
- `trace.agent_reply`: validated `AgentReply`, including the proposed response.
- `issue`: optional `Issue` extracted by the support agent.
- `trace.decision`: the real deterministic `Decision`, including escalation reason
  and the final proposed message (which can be the classifier acknowledgement).

Early escalation deliberately skips the support agent and KB tools, exactly as in
the application. The playground does not force those stages to run. Inspect final
models with VS Code's Variable Explorer or the final JSON cell. Do not share saved
Interactive outputs if they contain private questions or knowledge-base content.

Run one experiment at a time in a dedicated kernel: the temporary instrumentation
is process-wide and is restored on completion or error. Playground-only limits
allow up to eight model requests and twelve tool calls per agent run, with a
60-second per-request timeout. The agents now also use the shared production
request gate and bounded transport retry policy documented in the root README.
Quota exhaustion or exhausted retries stop the cell; `trace` is cleared before
each attempt. Prompts, tools, schemas, validators and decision logic are unchanged.

No live AI requests or database queries were executed during playground setup.
