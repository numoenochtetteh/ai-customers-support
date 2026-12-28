#!/bin/sh
uv run python -m app.poller &
exec uv run uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
