"""Shared request pacing, persistent budget and bounded retries."""

import asyncio
import json
import re
import time
import os
import math
import ssl
from contextlib import asynccontextmanager
from pathlib import Path

from pydantic_ai.exceptions import ModelHTTPError, ModelConnectionError
from pydantic_ai.models.wrapper import WrapperModel


class EvaluationStopped(RuntimeError):
    """A safe stop, not a failed business-rule assertion."""


def retry_delay(error: ModelHTTPError | ModelConnectionError) -> float:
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
    def __init__(self, path: Path, budget: int = 20, *, clock=time.time, sleep=asyncio.sleep,
                 interval=12.1, sticky=True):
        self.path, self.budget = path, budget
        self.clock, self.sleep = clock, sleep
        self.interval, self.sticky = interval, sticky
        self.sent = 0
        self.stopped = None

    @asynccontextmanager
    async def locked(self):
        # OS locks work across threads, event loops and processes sharing the file.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix('.gate-lock').open('a+b') as handle:
            if handle.seek(0, 2) == 0:
                handle.write(b'0')
                handle.flush()
            while True:
                try:
                    if os.name == 'nt':
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (BlockingIOError, PermissionError):
                    await self.sleep(0.1)
            try:
                yield
            finally:
                if os.name == 'nt':
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)

    async def acquire(self):
        while True:
            async with self.locked():
                if self.stopped and self.sticky:
                    raise EvaluationStopped(self.stopped)
                history = json.loads(self.path.read_text()) if self.path.exists() else []
                now = self.clock()
                cooldown = self.path.with_suffix('.cooldown')
                if cooldown.exists() and float(cooldown.read_text()) > now:
                    self.stop('Provider cooldown active; human review required.')
                history = [stamp for stamp in history if stamp > now - 86400]
                if len(history) >= self.budget:
                    self.stop("Local rolling-24-hour request budget exhausted; human review required.")
                delay = max(0, (max(history) + self.interval - now) if history else 0)
                if not delay:
                    history.append(now)  # Count failed attempts too, before sending.
                    temporary = self.path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(history), encoding="utf-8")
                    temporary.replace(self.path)
                    self.sent += 1
                    return
            # Release the file lock during pacing so a concurrent response can
            # persist its cooldown. Recheck everything before reserving a start.
            await self.sleep(delay)

    def stop(self, reason):
        self.stopped = reason
        raise EvaluationStopped(reason)

    async def defer(self, delay):
        async with self.locked():
            path = self.path.with_suffix('.cooldown')
            previous = float(path.read_text()) if path.exists() else 0
            path.write_text(str(max(previous, self.clock() + delay)), encoding='utf-8')

    async def exhaust(self):
        # Preserve the stop across runner restarts. Waiting 24h is stricter than
        # Google's midnight-Pacific reset and needs no Windows timezone package.
        await self.defer(86400)
        async with self.locked():
            self.path.write_text(json.dumps([self.clock()] * self.budget), encoding="utf-8")
        self.stop("Google reports daily quota exhaustion; stopped without retrying.")


class ControlledModel(WrapperModel):
    def __init__(self, model, gate: RequestGate, *, max_retries=3, max_delay=120):
        super().__init__(model)
        self.gate = gate
        self.max_retries, self.max_delay = max_retries, max_delay

    async def request(self, messages, model_settings, model_request_parameters):
        for attempt in range(self.max_retries + 1):
            await self.gate.acquire()
            try:
                return await self.wrapped.request(
                    messages, {**(model_settings or {}), "max_retries": 0}, model_request_parameters
                )
            except (ModelHTTPError, ModelConnectionError) as error:
                http = isinstance(error, ModelHTTPError)
                if http and daily_quota(error):
                    await self.gate.exhaust()
                if http and error.status_code not in (429, 503):
                    self.gate.stop(f"Model HTTP {error.status_code}; human review required.")
                cause = error.__cause__
                while cause is not None:
                    if isinstance(cause, ssl.SSLCertVerificationError):
                        self.gate.stop('TLS certificate verification failed; no retry.')
                    cause = cause.__cause__
                delay = max(2 ** (attempt + 1), retry_delay(error))
                await self.gate.defer(delay)
                if attempt == self.max_retries or not math.isfinite(delay) or delay > self.max_delay:
                    self.gate.stop("Model retry or wait limit reached; human review required.")
                await self.gate.sleep(delay)
