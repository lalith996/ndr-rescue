import hmac
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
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

    # WhatsApp, through Meta's Cloud API. All five, or the chat stays on the web page.
    whatsapp_token: str = ""
    whatsapp_phone_id: str = ""  # Meta's id of our number, not the number itself
    whatsapp_number: str = ""  # the number, for the link customers tap
    whatsapp_app_secret: str = ""  # signs what Meta sends us
    whatsapp_verify_token: str = ""  # any words, typed into Meta's page as well

    # Phone calls, through Twilio. Without these a call only rings in the browser of a demo.
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_number: str = ""
    # Who to ring. A number: always that phone, because sandbox parcels carry other people's
    # numbers. "customer": the phone on the parcel.
    call_to: str = ""

    eval_enabled: bool = False

    replay_samples: int = 0  # play this many pilot conversations into an empty console

    ops_user: str = "ops"
    ops_password: str = ""

    # Render tells the app its own address.
    public_url: str = Field("", validation_alias=AliasChoices("PUBLIC_URL", "RENDER_EXTERNAL_URL"))

    reminder_minutes: float = 30
    handoff_minutes: float = 30
    poll_minutes: float = 10

    def webhook_path(self) -> str:
        """The TMS does not sign its events, so the address itself is the secret."""
        secret = hmac.new(self.secret_key.encode(), b"tms-webhook", "sha256").hexdigest()[:32]
        return f"/webhooks/tms/{secret}"


@lru_cache
def settings() -> Settings:
    return Settings()
