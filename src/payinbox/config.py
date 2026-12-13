# SPDX-License-Identifier: Apache-2.0
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def placeholder(value: str) -> bool:
    s = value.strip().lower()
    return (
        s
        in {
            "",
            "change-me",
            "changeme",
            "secret",
            "password",
            "test",
            "example",
            "your-secret-here",
            "00000000",
            "12345678",
        }
        or s.startswith("change_me")
        or set(s) == {"x"}
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PAYINBOX_", hide_input_in_errors=True, extra="ignore", env_file=".env"
    )
    environment: Literal["development", "production"] = "production"
    host: str = "0.0.0.0"
    port: int = Field(8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    database_url: SecretStr = Field(validation_alias="PAYINBOX_DATABASE_URL")
    razorpay_webhook_secrets: Annotated[list[SecretStr], NoDecode] = Field(
        validation_alias="PAYINBOX_RAZORPAY_WEBHOOK_SECRETS"
    )
    max_body_bytes: int = Field(1048576, ge=1024, le=10485760)
    db_pool_size: int = Field(5, ge=1, le=50)
    db_max_overflow: int = Field(10, ge=0, le=100)
    db_connect_timeout_seconds: int = Field(5, ge=1, le=60)

    @field_validator("database_url")
    @classmethod
    def url(cls, v: SecretStr) -> SecretStr:
        from urllib.parse import unquote, urlsplit

        s = v.get_secret_value()
        try:
            parts = urlsplit(s)
            if (
                s.startswith("postgresql+psycopg://")
                and parts.hostname
                and (parts.password is None or not placeholder(unquote(parts.password)))
            ):
                return v
        except ValueError:
            pass
        raise ValueError(
            "PAYINBOX_DATABASE_URL requires a PostgreSQL psycopg URL without placeholders"
        )

    @field_validator("razorpay_webhook_secrets", mode="before")
    @classmethod
    def keys(cls, v: str) -> list[SecretStr]:
        keys = [k.strip() for k in v.split(",")]
        if len(set(keys)) != len(keys) or any(len(k) < 16 or placeholder(k) for k in keys):
            raise ValueError(
                "PAYINBOX_RAZORPAY_WEBHOOK_SECRETS needs unique real keys, minimum 16 chars"
            )
        return [SecretStr(k) for k in keys]

    processing_max_attempts: int = Field(default=5, ge=1, le=20)
    worker_poll_interval_seconds: float = Field(default=1.0, ge=0.1, le=60)
    shutdown_grace_seconds: int = Field(default=30, ge=1, le=300)
