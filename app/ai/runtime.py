"""Production models share a durable gate, including tool/validation follow-ups."""
from pathlib import Path

import httpx2
from google.genai.types import HttpRetryOptions
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from app.config import settings
from app.ai.request_control import ControlledModel, RequestGate

gate = RequestGate(Path(settings.gemini_request_history), settings.gemini_request_budget,
                   interval=settings.gemini_request_interval_seconds, sticky=False)


class RequestScopedGoogleModel(GoogleModel):
    async def request(self, messages, model_settings, model_request_parameters):
        # API threads may own different event loops; each request owns its pool.
        async with httpx2.AsyncClient(timeout=60) as client:
            provider = GoogleProvider(http_client=client, retry_options=HttpRetryOptions(attempts=1))
            model = GoogleModel(self.model_name, provider=provider)
            return await model.request(messages, model_settings, model_request_parameters)


def controlled_model(name: str):
    if not name.startswith('google:'):
        raise ValueError('Request pacing requires the configured google: provider')
    return ControlledModel(RequestScopedGoogleModel(name.split(':', 1)[1]), gate,
                           max_retries=settings.gemini_max_retries,
                           max_delay=settings.gemini_max_retry_delay_seconds)
