"""Typed application settings. The only place that reads environment variables."""

import base64
from enum import StrEnum
from functools import lru_cache
from typing import Self

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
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
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: SecretStr | None = None
    # Part of the webhook URL we give the TMS. Webhooks are off without it.
    tms_webhook_token: SecretStr | None = Field(default=None, min_length=32)
    log_level: LogLevel = LogLevel.INFO
    readiness_timeout_s: float = Field(default=2.0, gt=0, le=10)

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
