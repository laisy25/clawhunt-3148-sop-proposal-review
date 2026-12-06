"""Shared test bootstrap.

The suite runs against a *real* PostgreSQL 16 cluster: the acceptance criteria
include "``alembic upgrade head`` and ``downgrade -1`` succeed", and the audit
table's append-only guarantee is a database grant, so a SQLite stand-in would
test nothing.

Overrides:

    SOP_TEST_PG_HOST / SOP_TEST_PG_PORT
    SOP_TEST_ADMIN_DSN   superuser DSN (default postgres@127.0.0.1:55498/postgres)
    SOP_TEST_APP_DSN     runtime DSN   (default sop3148_app@127.0.0.1:55498/sop3148)
    SOP_TEST_SKIP_BOOTSTRAP=1   reuse an already provisioned database
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

HOST = os.environ.get("SOP_TEST_PG_HOST", "127.0.0.1")
PORT = os.environ.get("SOP_TEST_PG_PORT", "55498")
APP_DB = "sop3148"
MIG_DB = "sop3148_mig"
OWNER_ROLE = "sop3148_owner"
APP_ROLE = "sop3148_app"

ADMIN_DSN = os.environ.get(
    "SOP_TEST_ADMIN_DSN", f"postgresql+psycopg://postgres@{HOST}:{PORT}/postgres"
)


def role_dsn(role: str, database: str) -> str:
    url = make_url(ADMIN_DSN)
    if not url.drivername.endswith("+psycopg"):
        url = url.set(drivername="postgresql+psycopg")
    return url.set(username=role, password=None, database=database).render_as_string(
        hide_password=False
    )


APP_DSN = os.environ.get("SOP_TEST_APP_DSN") or role_dsn(APP_ROLE, APP_DB)
OWNER_DSN = role_dsn(OWNER_ROLE, APP_DB)
MIG_OWNER_DSN = role_dsn(OWNER_ROLE, MIG_DB)

DATA_TABLES = ("sop_proposal_event", "sop_improvement_proposal", "sop_template_owner")


def pytest_configure(config: pytest.Config) -> None:
    os.environ["SOP_APP_DSN"] = APP_DSN
    os.environ["SOP_ADMIN_DSN"] = OWNER_DSN
    os.environ["SOP_APP_DB_ROLE"] = APP_ROLE
    os.environ["SOP_IAM_MODE"] = "stub"
    os.environ["SOP_STATEMENT_TIMEOUT_MS"] = "15000"
    os.environ["SOP_LOCK_TIMEOUT_MS"] = "15000"
    os.environ.setdefault("SOP_DEFAULT_ORG_ID", "11111111-1111-4111-8111-111111111111")
    os.environ.setdefault("SOP_DEFAULT_SITE_ID", "22222222-2222-4222-8222-222222222222")


@pytest.fixture(scope="session", autouse=True)
def provisioned_database() -> None:
    if os.environ.get("SOP_TEST_SKIP_BOOTSTRAP") != "1":
        proc = subprocess.run(
            [
                sys.executable,
                "scripts/bootstrap_db.py",
                "--admin-dsn",
                ADMIN_DSN,
                "--reset",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise AssertionError(
                "bootstrap_db.py failed\nSTDOUT:\n"
                + proc.stdout
                + "\nSTDERR:\n"
                + proc.stderr
            )
    from app.db import reset_engine_cache

    reset_engine_cache()
    yield


@pytest.fixture(scope="session")
def admin_dsn() -> str:
    return ADMIN_DSN


@pytest.fixture(scope="session")
def owner_dsn() -> str:
    return OWNER_DSN


@pytest.fixture(scope="session")
def mig_owner_dsn() -> str:
    return MIG_OWNER_DSN


@pytest.fixture(scope="session")
def app_dsn() -> str:
    return APP_DSN


@pytest.fixture(scope="session")
def owner_engine():
    engine = create_engine(OWNER_DSN, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine():
    engine = create_engine(APP_DSN, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_tables(owner_engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(DATA_TABLES)} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture()
def owner_session(owner_engine):
    with Session(owner_engine) as session:
        yield session


@pytest.fixture()
def seeded(owner_session):
    """Seed the SOP-owner scope for the two fictional templates.

    ``OWNER`` owns ``TEMPLATE_ID``; ``OTHER_OWNER`` owns ``OTHER_TEMPLATE_ID``.
    """
    from app.seed import seed_template_owner
    from tests.helpers import ORG_ID, OTHER_OWNER, OTHER_TEMPLATE_ID, OWNER, TEMPLATE_ID

    org = UUID(ORG_ID)
    seed_template_owner(
        owner_session, org_id=org, template_id=UUID(TEMPLATE_ID), actor_id=UUID(OWNER)
    )
    seed_template_owner(
        owner_session,
        org_id=org,
        template_id=UUID(OTHER_TEMPLATE_ID),
        actor_id=UUID(OTHER_OWNER),
    )
    return owner_session
