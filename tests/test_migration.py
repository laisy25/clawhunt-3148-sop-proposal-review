"""Acceptance criterion 4: ``alembic upgrade head`` and ``downgrade -1`` succeed.

Runs the real CLI against a dedicated database (``sop3148_mig``) so the upgrade
-> downgrade -> upgrade cycle never disturbs the application database used by
the other tests.  The same module checks that the migration matches the ORM
metadata and that the audit table really is append-only for the runtime role.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tests.helpers import SUBMITTER, create_proposal, events, headers

REPO = Path(__file__).resolve().parents[1]
APP_ROLE = "sop3148_app"
TABLES = ("sop_improvement_proposal", "sop_proposal_event", "sop_template_owner")


def run_alembic(owner_dsn: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["SOP_ADMIN_DSN"] = owner_dsn
    env["SOP_APP_DB_ROLE"] = APP_ROLE
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def public_tables(engine) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            )
        ).scalars()
        return set(rows)


@pytest.fixture()
def migration_engine(mig_owner_dsn):
    engine = create_engine(mig_owner_dsn, future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS sop_proposal_event, sop_improvement_proposal, "
                "sop_template_owner, alembic_version CASCADE"
            )
        )
    yield engine
    engine.dispose()


def test_upgrade_head_then_downgrade_one_then_upgrade_again(
    mig_owner_dsn, migration_engine
):
    upgrade = run_alembic(mig_owner_dsn, "upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr
    assert set(TABLES) <= public_tables(migration_engine)
    with migration_engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "3148a1_sop_proposal"

    downgrade = run_alembic(mig_owner_dsn, "downgrade", "-1")
    assert downgrade.returncode == 0, downgrade.stdout + downgrade.stderr
    remaining = public_tables(migration_engine)
    assert set(TABLES).isdisjoint(remaining)
    assert "alembic_version" in remaining  # the version table itself stays

    again = run_alembic(mig_owner_dsn, "upgrade", "head")
    assert again.returncode == 0, again.stdout + again.stderr
    assert set(TABLES) <= public_tables(migration_engine)


def test_upgrade_downgrade_cycle_is_repeatable(mig_owner_dsn, migration_engine):
    for cycle in range(2):
        assert run_alembic(mig_owner_dsn, "upgrade", "head").returncode == 0, cycle
        assert set(TABLES) <= public_tables(migration_engine)
        down = run_alembic(mig_owner_dsn, "downgrade", "-1")
        assert down.returncode == 0, down.stdout + down.stderr
        assert set(TABLES).isdisjoint(public_tables(migration_engine))


def test_migration_matches_orm_metadata(mig_owner_dsn, migration_engine):
    assert run_alembic(mig_owner_dsn, "upgrade", "head").returncode == 0
    check = run_alembic(mig_owner_dsn, "check")
    assert check.returncode == 0, (
        "alembic check reports drift between models and migration:\n"
        + check.stdout
        + check.stderr
    )


def test_schema_has_check_constraints_and_partial_indexes(mig_owner_dsn, migration_engine):
    assert run_alembic(mig_owner_dsn, "upgrade", "head").returncode == 0
    with migration_engine.connect() as conn:
        constraints = set(
            conn.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conrelid IN ('sop_improvement_proposal'::regclass, "
                    "'sop_proposal_event'::regclass)"
                )
            ).scalars()
        )
        indexes = set(
            conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename IN "
                    "('sop_improvement_proposal', 'sop_proposal_event')"
                )
            ).scalars()
        )
    assert {
        "ck_sop_proposal_status",
        "ck_sop_proposal_priority",
        "ck_sop_proposal_scheduled_needs_version",
        "ck_sop_event_status_changes",
    } <= constraints
    assert {
        "ix_sop_proposal_org_status",
        "ix_sop_proposal_template",
        "ix_sop_event_proposal",
    } <= indexes


def test_app_role_cannot_update_or_delete_audit_events(client, seeded, app_engine):
    created = create_proposal(client)
    assert len(events(client, created["id"])) == 1

    with app_engine.connect() as conn:
        allowed = conn.execute(
            text("SELECT count(*) FROM sop_proposal_event WHERE proposal_id = :pid"),
            {"pid": created["id"]},
        ).scalar_one()
    assert allowed == 1

    for statement in (
        "UPDATE sop_proposal_event SET to_status = 'released' WHERE proposal_id = :pid",
        "DELETE FROM sop_proposal_event WHERE proposal_id = :pid",
        "TRUNCATE sop_proposal_event",
        # The audit table is reachable through the proposal FK's ON DELETE
        # CASCADE, so "no DELETE on the audit table" is only half the story:
        # the runtime role must not be able to delete the proposal either.
        "DELETE FROM sop_improvement_proposal WHERE id = :pid",
    ):
        with pytest.raises(Exception) as excinfo:
            with app_engine.begin() as conn:
                conn.execute(text(statement), {"pid": created["id"]})
        message = str(excinfo.value).lower()
        assert "permission denied" in message or "insufficientprivilege" in message, (
            f"{statement} should be refused by the database, got: {excinfo.value}"
        )

    # Nothing was erased on the way through the failed attempts.
    assert len(events(client, created["id"])) == 1
    with app_engine.connect() as conn:
        remaining = conn.execute(
            text("SELECT count(*) FROM sop_proposal_event WHERE proposal_id = :pid"),
            {"pid": created["id"]},
        ).scalar_one()
    assert remaining == 1


def test_audit_event_timestamp_ordering_is_stable(client, seeded):
    """Events written in one transaction still order by clock_timestamp()."""
    created = create_proposal(client)
    from tests.helpers import reach_state

    reach_state(client, created["id"], "in_review")
    stamps = [event["created_at"] for event in events(client, created["id"])]
    assert stamps == sorted(stamps)
    assert len(set(stamps)) == len(stamps)
