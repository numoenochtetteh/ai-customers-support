# %% Setup: run this cell first (no AI requests or database connections).
from pathlib import Path
import sys

# VS Code Interactive may omit __file__ or use the notebook's working directory.
_starts = [Path.cwd()]
if "__file__" in globals():
    _starts.insert(0, Path(__file__).resolve().parent)
PROJECT_ROOT = next(
    (folder for start in _starts for folder in (start, *start.parents)
     if (folder / "app" / "ai" / "decide.py").is_file()
     and (folder / "pyproject.toml").is_file()),
    None,
)
if PROJECT_ROOT is None:
    raise RuntimeError("Open the ai-customers-support folder in VS Code and restart Interactive.")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env", override=False)

import asyncio
import json
from playground.flow import run_flow

print("Playground ready. No AI requests have been made.")

# %% Input: edit this cell, then run the processing cell below.
question = "My board loses air overnight."
has_attachments = False
print(question)

# %% LIVE AI: runs classifier, KB tools, support agent, and existing decide().
# Sends this question and relevant real KB entries to your configured Gemini API.
# Database connections are read-only. No Gmail/pipeline/poller is invoked.
# A worker thread lets existing run_sync() functions work in Jupyter's event loop.
trace = None  # Avoid displaying an old successful result after a failed rerun.
trace = await asyncio.to_thread(run_flow, question, has_attachments)

# %% Classification (existing Classification model).
print(trace.classification.model_dump_json(indent=2))

# %% Knowledge-base calls and their returned content, in recorded order.
print(json.dumps(trace.tool_events, indent=2, ensure_ascii=False, default=str))
if not trace.tool_events:
    print("No KB calls: the decision flow may have escalated before the support agent.")

# %% AI-generated response (before the deterministic escalation decision).
if trace.agent_reply is None:
    print("Support agent skipped by the existing early-escalation logic.")
else:
    print(trace.agent_reply.reply)

# %% Final decision and proposed outbound text. Nothing is sent.
print(trace.decision.model_dump_json(indent=2))
print("\nFinal proposed message:\n", trace.decision.reply)

# %% All structured models, available as Python objects in Variable Explorer.
classification = trace.classification
agent_reply = trace.agent_reply
issue = agent_reply.issue if agent_reply else None
decision = trace.decision
models = {
    "classification": classification.model_dump(mode="json"),
    "agent_reply": agent_reply.model_dump(mode="json") if agent_reply else None,
    "issue": issue.model_dump(mode="json") if issue else None,
    "decision": decision.model_dump(mode="json"),
}
print(json.dumps(models, indent=2, ensure_ascii=False))
