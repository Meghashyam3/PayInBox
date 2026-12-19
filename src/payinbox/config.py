# SPDX-License-Identifier: Apache-2.0
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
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
    admin_api_key: SecretStr | None = None

    def require_admin(self) -> bytes:
        key = self.admin_api_key.get_secret_value() if self.admin_api_key else ""
        if len(key.strip()) < 32 or placeholder(key) or any(c.isspace() for c in key):
            raise ValueError(
                "PAYINBOX_ADMIN_API_KEY requires 32+ non-placeholder characters without whitespace"
            )
        return key.encode()

    host: str = "0.0.0.0"  # Compose publishes only on loopback.  # nosec B104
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

    forward_url: str = Field("", repr=False)
    forward_secret: SecretStr | None = None
    allow_insecure_targets: bool = False
    allow_private_targets: bool = False
    forward_connect_timeout_seconds: float = Field(3, ge=0.5, le=30)
    forward_read_timeout_seconds: float = Field(10, ge=1, le=120)
    forward_base_delay_seconds: float = Field(10, ge=1, le=3600)
    forward_backoff_factor: float = Field(2, ge=1.1, le=10)
    forward_max_delay_seconds: float = Field(3600, allow_inf_nan=False)
    forward_max_attempts: int = Field(15, ge=1, le=100)
    lease_seconds: int = 60
    worker_batch_size: int = Field(10, ge=1, le=100)

    @model_validator(mode="after")
    def validate_forward(self) -> Self:
        from payinbox.security import parse_target

        if self.environment == "production" and (
            self.allow_private_targets or self.allow_insecure_targets
        ):
            raise ValueError(
                "PAYINBOX_ALLOW_PRIVATE_TARGETS and "
                "PAYINBOX_ALLOW_INSECURE_TARGETS must be false in production"
            )
        if self.forward_url:
            try:
                parse_target(
                    self.forward_url, self.allow_insecure_targets, self.allow_private_targets
                )
            except ValueError as exc:
                raise ValueError(f"PAYINBOX_FORWARD_URL: {exc}") from None
        if self.forward_secret is not None:
            key = self.forward_secret.get_secret_value()
            if len(key.strip()) < 32 or placeholder(key):
                raise ValueError("PAYINBOX_FORWARD_SECRET needs 32+ non-placeholder characters")
        if (
            self.lease_seconds
            < self.forward_connect_timeout_seconds + self.forward_read_timeout_seconds + 15
        ):
            raise ValueError("PAYINBOX_LEASE_SECONDS must cover connect + read + 15")
        if self.forward_max_delay_seconds < self.forward_base_delay_seconds:
            raise ValueError("PAYINBOX_FORWARD_MAX_DELAY_SECONDS must cover base delay")
        return self

    def require_forwarding(self) -> bytes:
        if not self.forward_url or self.forward_secret is None:
            raise ValueError("Worker requires PAYINBOX_FORWARD_URL and PAYINBOX_FORWARD_SECRET")
        return self.forward_secret.get_secret_value().encode()

    reconcile_enabled: bool = True
    reconcile_interval_seconds: int = Field(300, ge=30, le=86400)
    reconcile_stale_after_seconds: int = Field(900, ge=0, le=604800)
    reconcile_max_age_seconds: int = Field(604800, ge=3600, le=2592000)
    reconcile_batch_size: int = Field(50, ge=1, le=500)
    reconcile_max_api_calls_per_run: int = Field(100, ge=1, le=10000)
    razorpay_key_id: str = Field("", repr=False)
    razorpay_key_secret: SecretStr | None = None
    razorpay_api_base_url: str = Field("https://api.razorpay.com", repr=False)
    razorpay_http_timeout_seconds: float = Field(10, ge=1, le=60)

    @model_validator(mode="after")
    def gateway_settings(self) -> Self:
        from urllib.parse import urlsplit

        dev = self.environment == "development"
        if dev and self.razorpay_key_id.strip().startswith("rzp_live_"):
            raise ValueError("PAYINBOX_RAZORPAY_KEY_ID refuses live keys in development")
        try:
            u = urlsplit(self.razorpay_api_base_url)
            if (
                u.hostname
                and u.username is None
                and u.port != 0
                and not u.query
                and not u.fragment
                and (u.scheme == "https" or (dev and u.scheme == "http"))
            ):
                return self
        except ValueError:
            pass
        raise ValueError(
            "PAYINBOX_RAZORPAY_API_BASE_URL requires HTTPS or development HTTP without credentials"
        )

    def gateway_auth(self) -> tuple[str, str]:
        if placeholder(self.razorpay_key_id):
            raise ValueError("PAYINBOX_RAZORPAY_KEY_ID required without placeholders")
        secret = self.razorpay_key_secret.get_secret_value() if self.razorpay_key_secret else ""
        if placeholder(secret):
            raise ValueError("PAYINBOX_RAZORPAY_KEY_SECRET required without placeholders")
        return self.razorpay_key_id, secret
