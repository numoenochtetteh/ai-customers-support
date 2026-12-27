"""Run the real decision function once and retain its intermediate outputs."""

from dataclasses import dataclass, field
from unittest.mock import patch
import sys

import psycopg
from psycopg.rows import dict_row
from pydantic_ai.messages import ToolCallPart, ToolReturnPart
from pydantic_ai.usage import UsageLimits

from app import db
from app.ai.agent import support_agent
from app.ai.classifier import classifier
from app.ai.decide import decide
from app.ai.schemas import AgentReply, Classification, Decision
from app.config import settings


@dataclass
class FlowTrace:
    question: str
    has_attachments: bool
    classification: Classification | None = None
    agent_reply: AgentReply | None = None
    decision: Decision | None = None
    tool_events: list[dict] = field(default_factory=list)


def run_flow(question: str, has_attachments: bool = False) -> FlowTrace:
    """Use existing prompts, tools, schemas and decide() without delivery or writes.

    Run one playground invocation at a time: temporary patches are process-wide.
    Tool events contain the actual knowledge-base content returned to the agent.
    """
    if not question.strip():
        raise ValueError("Enter a customer question first.")
    trace = FlowTrace(question, has_attachments)
    original_classifier_run = classifier.run_sync
    original_support_run = support_agent.run_sync

    def read_only_connect():
        return psycopg.connect(
            settings.database_url,
            autocommit=False,
            row_factory=dict_row,
            options="-c default_transaction_read_only=on -c statement_timeout=15000",
            connect_timeout=15,
        )

    def capture(run, attribute, *args, **kwargs):
        # Bound interactive experiments while leaving application defaults intact.
        kwargs.setdefault("usage_limits", UsageLimits(request_limit=8, tool_calls_limit=12))
        kwargs.setdefault("model_settings", {"timeout": 60, "max_retries": 0})
        result = run(*args, **kwargs)
        setattr(trace, attribute, result.output)
        for message in result.all_messages():
            for part in message.parts:
                if not isinstance(part, (ToolCallPart, ToolReturnPart)):
                    continue
                if part.tool_name not in {"get_section", "list_sections"}:
                    continue
                if isinstance(part, ToolCallPart):
                    trace.tool_events.append({
                        "event": "call", "tool": part.tool_name,
                        "call_id": part.tool_call_id, "arguments": part.args_as_dict(),
                    })
                elif isinstance(part, ToolReturnPart):
                    trace.tool_events.append({
                        "event": "return", "tool": part.tool_name,
                        "call_id": part.tool_call_id, "content": part.content,
                    })
        return result

    # decide() only invokes AI and KB reads. Block delivery modules defensively.
    with (
        patch.dict(sys.modules, {"app.gmail": None, "app.pipeline": None, "app.poller": None}),
        patch.object(db, "connect", side_effect=read_only_connect),
        patch.object(classifier, "run_sync", side_effect=lambda *a, **kw: capture(original_classifier_run, "classification", *a, **kw)),
        patch.object(support_agent, "run_sync", side_effect=lambda *a, **kw: capture(original_support_run, "agent_reply", *a, **kw)),
    ):
        trace.decision = decide(question, has_attachments=has_attachments)
    return trace
