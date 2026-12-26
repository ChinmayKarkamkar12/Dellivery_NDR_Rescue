"""Typed application settings. The only place that reads environment variables."""

import base64
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Self

from cryptography.fernet import Fernet
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_ONLY_MARKER = b"LOCAL-ONLY"


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class Settings(BaseSettings):
    # hide_input_in_errors: a validation error must never print secret values.
    model_config = SettingsConfigDict(
        env_file=".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True
    )

    env: Environment
    database_url: SecretStr
    redis_url: SecretStr
    # Changing either key makes existing encrypted data or phone lookups unusable.
    pii_encryption_key: SecretStr
    pii_hash_key: SecretStr = Field(min_length=32)
    tms_base_url: str = "https://em6eedf3kv.ap-south-1.awsapprunner.com"
    tms_api_key: SecretStr | None = None
    # Part of the webhook URL we give the TMS. Webhooks are off without it.
    tms_webhook_token: SecretStr | None = Field(default=None, min_length=32)
    log_level: LogLevel = LogLevel.INFO
    # The grader's hooks under /api/eval. Off unless asked for: they accept any TMS key.
    eval_hooks_enabled: bool = False
    # Bearer token for the ops endpoints (timeline, reminder sweep). They return 404 without it.
    admin_token: SecretStr | None = Field(default=None, min_length=32)
    # The ops console's one demo user. The console's API is off without a password.
    console_user: str = "ops"
    console_password: SecretStr | None = Field(default=None, min_length=8)
    console_session_s: int = Field(default=12 * 3600, ge=60)
    # For cost per rescue. Both are assumptions to revisit: the exchange rate, and what one
    # outbound chat message costs on the real channel (the demo channel is free).
    usd_inr: Decimal = Field(default=Decimal("88"), gt=0)
    message_cost_inr: Decimal = Field(default=Decimal("0.15"), ge=0)
    # A silent customer gets one reminder after this long, then becomes NO_RESPONSE after the
    # same again. 2 hours in production; set 60 for a demo.
    reminder_delay_s: int = Field(default=7200, ge=10)
    reminder_sweep_s: float = Field(default=15.0, gt=0)
    # A real call, through Twilio, to a customer who stayed silent. Off unless all are set.
    twilio_account_sid: str | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_from_number: str | None = None
    # Every call rings this number, never the customer's: sandbox customers are made up.
    voice_call_to: SecretStr | None = None
    voice_calls_per_day: int = Field(default=5, ge=0)
    # Where Twilio reaches this app. Render sets RENDER_EXTERNAL_URL by itself.
    public_base_url: str | None = Field(
        default=None, validation_alias=AliasChoices("public_base_url", "render_external_url")
    )
    # "Try a demo chat": makes a fresh NDR on the TMS sandbox with TMS_API_KEY. Sandbox only.
    demo_chat_enabled: bool = False
    # Runs the background worker inside the web process, for hosts with no worker on the
    # free plan. Use one web instance only; a separate worker process is better.
    worker_in_web: bool = False
    # The built frontend (frontend/dist). Set in the image; unset in development, where
    # Vite serves the frontend.
    frontend_dir: Path | None = None
    readiness_timeout_s: float = Field(default=2.0, gt=0, le=10)

    # LLM. Keys are comma-separated; with none at all, every turn uses the rules-only replies.
    gemini_api_keys: SecretStr | None = None
    openrouter_api_keys: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    # Sent as thinkingConfig.thinkingLevel; "default" sends no setting and lets the model choose.
    gemini_thinking_level: str = "minimal"
    # Tried in this order inside one OpenRouter request. Only models that let reasoning be
    # turned off: one that doesn't (z-ai/glm-5.3) fails the whole request with a 400.
    openrouter_models: str = "nvidia/nemotron-3.5-super-vl:free,google/gemma-4-31b-it:free"
    # Measured: a flash-lite answer that hasn't come in 2.5 s rarely comes at all, so the
    # time is better spent on the next provider.
    llm_attempt_timeout_s: float = Field(default=2.5, gt=0, le=30)
    # Keeps an LLM turn under 3 s: when Gemini is slow, the rules answer instead of waiting
    # for a second provider. Measured live on 2026-12-22.
    llm_turn_budget_s: float = Field(default=2.8, gt=0, le=60)
    # USD per million tokens, at list price. Free-tier calls cost nothing, but recording the
    # list price shows what the same traffic would cost on a paid plan.
    gemini_price_input_per_m: Decimal = Field(default=Decimal("0.30"), ge=0)
    gemini_price_output_per_m: Decimal = Field(default=Decimal("2.50"), ge=0)
    openrouter_price_input_per_m: Decimal = Field(default=Decimal(0), ge=0)
    openrouter_price_output_per_m: Decimal = Field(default=Decimal(0), ge=0)

    @field_validator("pii_encryption_key")
    @classmethod
    def _must_be_a_fernet_key(cls, value: SecretStr) -> SecretStr:
        try:
            Fernet(value.get_secret_value())
        except ValueError:
            raise ValueError("must be a Fernet key (32 bytes, url-safe base64)") from None
        return value

    @model_validator(mode="after")
    def _no_local_keys_when_deployed(self) -> Self:
        """The keys committed for local use are public, so they protect nothing."""
        if self.env in (Environment.STAGING, Environment.PRODUCTION):
            encryption_key = base64.urlsafe_b64decode(self.pii_encryption_key.get_secret_value())
            hash_key = self.pii_hash_key.get_secret_value().encode()
            if any(key.startswith(LOCAL_ONLY_MARKER) for key in (encryption_key, hash_key)):
                raise ValueError("LOCAL ONLY keys are not allowed here; set PII_* to real keys")
        return self


def split_list(value: SecretStr | str | None) -> list[str]:
    """Items of a comma-separated setting, without blanks."""
    if value is None:
        return []
    text = value.get_secret_value() if isinstance(value, SecretStr) else value
    return [item.strip() for item in text.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
