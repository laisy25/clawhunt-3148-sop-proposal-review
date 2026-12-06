"""Runtime configuration.

Every value comes from environment variables -- the repository contains no
DSN, password, token or tenant identifier.  `load_settings()` is called on
application start-up and by the scripts; tests point the environment at a
throw-away cluster.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID


class ConfigError(RuntimeError):
    """Raised when a required environment variable is missing or malformed."""


DEFAULT_ORG_ID = "11111111-1111-4111-8111-111111111111"
DEFAULT_SITE_ID = "22222222-2222-4222-8222-222222222222"


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _uuid_env(name: str, default: str) -> UUID:
    raw = _env(name, default)
    try:
        return UUID(str(raw))
    except (TypeError, ValueError) as exc:  # pragma: no cover - config guard
        raise ConfigError(f"{name} must be a UUID, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    app_dsn: str
    admin_dsn: str | None
    org_id: UUID
    site_id: UUID
    iam_mode: str
    statement_timeout_ms: int
    lock_timeout_ms: int


def load_settings() -> Settings:
    dsn = _env("SOP_APP_DSN")
    if not dsn:
        raise ConfigError("SOP_APP_DSN is required")
    iam_mode = _env("SOP_IAM_MODE", "stub") or "stub"
    if iam_mode != "stub":
        # The seam is deliberately explicit: only the header stub is shipped.
        raise ConfigError(f"SOP_IAM_MODE={iam_mode!r} is not implemented; use 'stub'")
    return Settings(
        app_dsn=dsn,
        admin_dsn=_env("SOP_ADMIN_DSN"),
        org_id=_uuid_env("SOP_DEFAULT_ORG_ID", DEFAULT_ORG_ID),
        site_id=_uuid_env("SOP_DEFAULT_SITE_ID", DEFAULT_SITE_ID),
        iam_mode=iam_mode,
        statement_timeout_ms=int(_env("SOP_STATEMENT_TIMEOUT_MS", "5000") or 5000),
        lock_timeout_ms=int(_env("SOP_LOCK_TIMEOUT_MS", "3000") or 3000),
    )
