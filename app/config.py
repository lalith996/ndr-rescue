from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql://localhost/ndr_rescue"
    secret_key: str = "dev-only-secret"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""

    eval_enabled: bool = False

    replay_samples: int = 0  # play this many pilot conversations into an empty console

    ops_user: str = "ops"
    ops_password: str = ""

    public_url: str = ""

    reminder_minutes: float = 30
    handoff_minutes: float = 30
    poll_minutes: float = 10


@lru_cache
def settings() -> Settings:
    return Settings()
