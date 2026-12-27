from dataclasses import dataclass
import argparse
import asyncio
from pathlib import Path
from unittest.mock import patch

import httpx2
import psycopg
from psycopg.rows import dict_row
from google.genai.types import HttpRetryOptions
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import Evaluator, EvaluatorContext

from app.ai.decide import decide
from app.ai.schemas import Decision
from evals.golden_emails import GOLDEN_EMAILS
from evals.request_control import ControlledModel, RequestGate


@dataclass
class SectionMatches(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> bool:
        return ctx.output.section == ctx.expected_output["section"]


@dataclass
class ActionMatches(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> bool:
        return ctx.output.action == ctx.expected_output["action"]


def run_pipeline(email: str) -> Decision:
    return decide(email)


dataset = Dataset(
    name="golden-emails",
    cases=[
        Case(
            name=case["name"],
            inputs=case["email"],
            expected_output={"section": case["section"], "action": case["action"]},
        )
        for case in GOLDEN_EMAILS
    ],
    evaluators=[SectionMatches(), ActionMatches()],
)

async def evaluate_selected(cases, budget, ledger):
    from app import db
    from app.ai.classifier import classifier
    from app.ai.agent import support_agent
    from app.config import settings

    loop = asyncio.get_running_loop()
    gate = RequestGate(ledger, budget)

    def readonly_connection():
        return psycopg.connect(
            settings.database_url, row_factory=dict_row, connect_timeout=15,
            options="-c default_transaction_read_only=on -c statement_timeout=15000",
        )

    # Client creation, requests and closure all belong to this single event loop.
    async with httpx2.AsyncClient(timeout=60) as client:
        provider = GoogleProvider(http_client=client, retry_options=HttpRetryOptions(attempts=1))
        models = {}
        for name in (settings.classifier_model, settings.agent_model):
            if not name.startswith("google:"):
                raise ValueError("This evaluation runner requires the configured google: provider.")
            models[name] = ControlledModel(GoogleModel(name.split(":", 1)[1], provider=provider), gate)

        def bridge(agent, model):
            def run(*args, **kwargs):
                kwargs["model"] = model
                return asyncio.run_coroutine_threadsafe(agent.run(*args, **kwargs), loop).result()
            return run

        async def task(email):
            # Preserve the exact synchronous decision logic; only AI calls cross
            # back to the owner loop. No nested run_sync() event loops are created.
            return await asyncio.to_thread(run_pipeline, email)

        with (
            patch.object(db, "connect", side_effect=readonly_connection),
            patch.object(classifier, "run_sync", side_effect=bridge(classifier, models[settings.classifier_model])),
            patch.object(support_agent, "run_sync", side_effect=bridge(support_agent, models[settings.agent_model])),
        ):
            for index, case in enumerate(cases):
                print(f"\nCase {index + 1}/{len(cases)}: {case.name}", flush=True)
                single = Dataset(name=dataset.name, cases=[case], evaluators=dataset.evaluators)
                report = await single.evaluate(task, max_concurrency=1, progress=False)
                report.print(include_input=False, include_output=True, include_durations=False)
                if gate.stopped or report.failures:
                    print(gate.stopped or "Case execution failed; stopping the batch.")
                    print(f"Not run: {', '.join(c.name for c in cases[index + 1:]) or '(none)'}")
                    return 2
    print(f"Completed {len(cases)} cases; {gate.sent} model request attempts.")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Sequential, free-tier Gemini evaluations (no email delivery).")
    parser.add_argument("--list", action="store_true", help="List case names without AI requests")
    parser.add_argument("--case", action="append", default=[], help="Case name; repeat for selected cases")
    parser.add_argument("--limit", type=int, help="Run only this many cases")
    parser.add_argument("--offset", type=int, default=0, help="Skip this many selected cases")
    parser.add_argument("--request-budget", type=int, default=20, help="Local rolling-24-hour attempt limit (1-20)")
    args = parser.parse_args()
    if args.list:
        print("\n".join(case.name for case in dataset.cases))
        return 0
    names = {case.name for case in dataset.cases}
    if set(args.case) - names:
        parser.error("Unknown case name; use --list.")
    if not 1 <= args.request_budget <= 20 or args.offset < 0 or (args.limit is not None and args.limit < 1):
        parser.error("Use a budget of 1-20, nonnegative offset and positive limit.")
    cases = [case for case in dataset.cases if not args.case or case.name in args.case]
    cases = cases[args.offset:][:args.limit]
    ledger = Path(__file__).resolve().parent / ".request-history.json"
    # Windows process lock prevents simultaneous runners bypassing the shared gate.
    import msvcrt
    with ledger.with_suffix(".lock").open("a+b") as lock:
        if lock.seek(0, 2) == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print("Another evaluation runner holds the request lock; stopped.")
            return 2
        try:
            return asyncio.run(evaluate_selected(cases, args.request_budget, ledger))
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


if __name__ == "__main__":
    raise SystemExit(main())
