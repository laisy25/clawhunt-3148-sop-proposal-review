"""Engine and session plumbing.

One engine per process, built from ``SOP_APP_DSN``.  ``reset_engine_cache()``
exists for the test suite (which provisions the database *before* the app is
imported) and for long-lived processes that rotate credentials.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import load_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        settings = load_settings()
        _engine = create_engine(
            settings.app_dsn,
            future=True,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args={
                "options": (
                    f"-c statement_timeout={settings.statement_timeout_ms}"
                    f" -c lock_timeout={settings.lock_timeout_ms}"
                )
            },
        )
        _session_factory = sessionmaker(
            bind=_engine, expire_on_commit=False, autoflush=False, future=True
        )
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


def reset_engine_cache() -> None:
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Iterator[Session]:
    """FastAPI dependency.  Commits are explicit inside the service layer."""
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
