from dotenv import load_dotenv
from pydantic_settings import BaseSettings
from pydantic import Field

# Load .env into the environment, so Pydantic AI also finds GOOGLE_API_KEY.
load_dotenv()


class Settings(BaseSettings):
    google_client_id: str
    google_client_secret: str
    google_refresh_token: str
    database_url: str
    classifier_model: str = "google:gemini-helium"
    agent_model: str = "google:gemini-helium"
    poll_interval_seconds: int = 60
    dashboard_username: str = "admin"
    dashboard_password: str = ""
    demo_allowlist_enabled: bool = True
    demo_allowed_senders: str = ""
    gemini_request_interval_seconds: float = Field(default=12.1, ge=12.1)
    gemini_request_budget: int = Field(default=20, ge=1, le=20)
    gemini_request_history: str = ".runtime/gemini-request-history.json"
    gemini_max_retries: int = Field(default=3, ge=0, le=3)
    gemini_max_retry_delay_seconds: float = Field(default=120, gt=0, le=120)
    processing_max_attempts: int = Field(default=3, ge=1, le=10)


settings = Settings()
