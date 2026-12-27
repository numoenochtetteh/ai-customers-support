"""Evaluation-only request pacing, persistent budget and transient retries."""

import asyncio
import json
import re
import time
from pathlib import Path

from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.wrapper import WrapperModel


class EvaluationStopped(RuntimeError):
    """A safe stop, not a failed business-rule assertion."""


def retry_delay(error: ModelHTTPError) -> float:
    delays = [float(getattr(error, "retry_after", None) or 0)]
    body = error.body
    if isinstance(body, dict):
        body = body.get("error", body)
        if isinstance(body, dict):
            for detail in body.get("details", []):
                if isinstance(detail, dict) and "retryDelay" in detail:
                    value = detail["retryDelay"]
                    if isinstance(value, str) and re.fullmatch(r"\d+(?:\.\d+)?s", value):
                        delays.append(float(value[:-1]))
                    elif isinstance(value, dict):
                        delays.append(float(value.get("seconds", 0)) + float(value.get("nanos", 0)) / 1e9)
    return max(delays)


def daily_quota(error: ModelHTTPError) -> bool:
    body = json.dumps(error.body, default=str).lower()
    return error.status_code == 429 and any(
        marker in body for marker in ("perday", "per_day", "per day", "daily", "requests/day")
    )


class RequestGate:
    def __init__(self, path: Path, budget: int = 20, *, clock=time.time, sleep=asyncio.sleep):
        self.path, self.budget = path, budget
        self.clock, self.sleep = clock, sleep
        self.lock = asyncio.Lock()
        self.sent = 0
        self.stopped = None

    async def acquire(self):
        async with self.lock:
            if self.stopped:
                raise EvaluationStopped(self.stopped)
            history = json.loads(self.path.read_text()) if self.path.exists() else []
            now = self.clock()
            history = [stamp for stamp in history if stamp > now - 86400]
            if len(history) >= self.budget:
                self.stop("Local rolling-24-hour request budget exhausted; no more cases will run.")
            # 12.1 seconds between starts is conservatively below 5 requests/minute.
            delay = max(0, (max(history) + 12.1 - now) if history else 0)
            if delay:
                await self.sleep(delay)
            history.append(self.clock())  # Count failed attempts too, before sending.
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(history), encoding="utf-8")
            temporary.replace(self.path)
            self.sent += 1

    def stop(self, reason):
        self.stopped = reason
        raise EvaluationStopped(reason)

    def exhaust(self):
        # Preserve the stop across runner restarts. Waiting 24h is stricter than
        # Google's midnight-Pacific reset and needs no Windows timezone package.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([self.clock()] * 20), encoding="utf-8")
        self.stop("Google reports daily quota exhaustion; stopped without retrying.")


class ControlledModel(WrapperModel):
    def __init__(self, model, gate: RequestGate):
        super().__init__(model)
        self.gate = gate

    async def request(self, messages, model_settings, model_request_parameters):
        for attempt in range(4):  # Initial attempt plus at most three retries.
            await self.gate.acquire()
            try:
                return await self.wrapped.request(
                    messages, {**(model_settings or {}), "max_retries": 0}, model_request_parameters
                )
            except ModelHTTPError as error:
                if daily_quota(error):
                    self.gate.exhaust()
                if error.status_code not in (429, 503):
                    self.gate.stop(f"Model HTTP {error.status_code}; evaluation stopped.")
                delay = max(2 ** (attempt + 1), retry_delay(error))
                if attempt == 3 or delay > 120:
                    self.gate.stop(f"HTTP {error.status_code}: retry limit or 120-second wait limit reached.")
                print(f"HTTP {error.status_code}: retry {attempt + 1}/3 in at least {delay:g}s.", flush=True)
                await self.gate.sleep(delay)
