#!/usr/bin/env python
"""Collect the evidence files that ship with the repository.

Writes:

    evidence/tests.txt    full ``python -m pytest`` output (UTF-8, LF)
    evidence/alembic.txt  upgrade -> downgrade -1 -> upgrade -> check transcript
    evidence/openapi.json the generated OpenAPI document
    evidence/schema.txt   tables, constraints, indexes and the audit-table ACL

Everything runs against the real cluster pointed at by ``SOP_ADMIN_DSN`` /
``SOP_APP_DSN``; nothing is mocked.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
EVIDENCE = REPO / "evidence"
APP_ROLE = os.environ.get("SOP_APP_DB_ROLE", "sop3148_app")
MIG_DB = "sop3148_mig"


def write(name: str, content: str) -> None:
    EVIDENCE.mkdir(exist_ok=True)
    path = EVIDENCE / name
    path.write_text(content.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    print(f"wrote {path.relative_to(REPO)} ({len(content)} bytes)")


def run_tests() -> None:
    env = dict(os.environ)
    env.pop("SOP_TEST_SKIP_BOOTSTRAP", None)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    header = (
        "SOP improvement proposal register (S6-SOPR-013)\n"
        f"collected: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
        f"command:   python -m pytest\n"
        f"exit:      {proc.returncode}\n"
        f"python:    {sys.version.splitlines()[0]}\n"
        + "-" * 78
        + "\n"
    )
    write("tests.txt", header + proc.stdout + proc.stderr)
    if proc.returncode != 0:
        raise SystemExit("pytest failed; fix the suite before collecting evidence")


def run_alembic() -> None:
    admin = os.environ.get("SOP_ADMIN_DSN")
    if not admin:
        raise SystemExit("SOP_ADMIN_DSN is required to collect alembic evidence")
    from sqlalchemy.engine import make_url

    url = make_url(admin)
    mig_dsn = url.set(database=MIG_DB).render_as_string(hide_password=False)
    owner = mig_dsn.replace("+psycopg", "") if "+psycopg" in mig_dsn else mig_dsn

    engine = create_engine(mig_dsn, future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS sop_proposal_event, sop_improvement_proposal, "
                "sop_template_owner, alembic_version CASCADE"
            )
        )

    lines: list[str] = []
    env = dict(os.environ)
    env["SOP_ADMIN_DSN"] = mig_dsn
    env["SOP_APP_DB_ROLE"] = APP_ROLE
    steps = [("upgrade", "head"), ("downgrade", "-1"), ("upgrade", "head"), ("check",)]
    for step in steps:
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", *step],
            cwd=str(REPO),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        lines.append(f"$ alembic {' '.join(step)}")
        lines.append(f"exit: {proc.returncode}")
        lines.append((proc.stdout or "").strip())
        if proc.stderr:
            lines.append((proc.stderr or "").strip())
        lines.append("-" * 78)
        if proc.returncode != 0:
            engine.dispose()
            write("alembic.txt", "\n".join(lines))
            raise SystemExit(f"alembic {' '.join(step)} failed")

    with engine.connect() as conn:
        tables = sorted(
            conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public' ORDER BY table_name"
                )
            ).scalars()
        )
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        grants = [
            (row[0], row[1])
            for row in conn.execute(
                text(
                    "SELECT table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type) "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = :role AND table_schema = 'public' "
                    "GROUP BY table_name ORDER BY table_name"
                ),
                {"role": APP_ROLE},
            )
        ]
    lines.append(f"database: {MIG_DB}")
    lines.append(f"alembic_version: {version}")
    lines.append(f"tables: {', '.join(tables)}")
    for table, privileges in grants:
        lines.append(f"grants {APP_ROLE} on {table}: {privileges}")
    engine.dispose()
    write("alembic.txt", "\n".join(lines) + "\n")
    print(f"        (migration host: {owner.split('@')[-1]})")


def run_openapi() -> None:
    os.environ.setdefault("SOP_APP_DSN", "sqlite://")  # schema generation needs no DB
    from app.main import create_app

    document = create_app().openapi()
    write("openapi.json", json.dumps(document, ensure_ascii=False, indent=2) + "\n")


def run_schema() -> None:
    admin = os.environ.get("SOP_ADMIN_DSN")
    if not admin:
        raise SystemExit("SOP_ADMIN_DSN is required to collect schema evidence")
    engine = create_engine(admin, future=True)
    lines: list[str] = []
    with engine.connect() as conn:
        lines.append("PostgreSQL schema dump (application database)")
        lines.append(f"version: {conn.execute(text('SHOW server_version')).scalar_one()}")
        lines.append("")
        for table in ("sop_improvement_proposal", "sop_proposal_event", "sop_template_owner"):
            lines.append(f"== {table}")
            for row in conn.execute(
                text(
                    "SELECT column_name, data_type, is_nullable, column_default "
                    "FROM information_schema.columns WHERE table_name = :t "
                    "ORDER BY ordinal_position"
                ),
                {"t": table},
            ):
                lines.append(
                    f"   {row[0]:24} {row[1]:26} null={row[2]:3} default={row[3]}"
                )
            lines.append("")
        lines.append("== check constraints")
        for row in conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid IN ('sop_improvement_proposal'::regclass, "
                "'sop_proposal_event'::regclass) AND contype = 'c' ORDER BY conname"
            )
        ):
            lines.append(f"   {row[0]}\n      {row[1]}")
        lines.append("")
        lines.append("== indexes")
        for row in conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' "
                "AND tablename IN ('sop_improvement_proposal', 'sop_proposal_event', "
                "'sop_template_owner') ORDER BY indexname"
            )
        ):
            lines.append(f"   {row[1]}")
        lines.append("")
        lines.append(f"== grants for runtime role {APP_ROLE}")
        for row in conn.execute(
            text(
                "SELECT table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type) "
                "FROM information_schema.role_table_grants WHERE grantee = :role "
                "AND table_schema = 'public' GROUP BY table_name ORDER BY table_name"
            ),
            {"role": APP_ROLE},
        ):
            lines.append(f"   {row[0]:28} {row[1]}")
        lines.append("")
        lines.append("== can the runtime role rewrite history?")
        for privilege, statement in (
            ("UPDATE event", "SELECT has_table_privilege(:role, 'sop_proposal_event', 'UPDATE')"),
            ("DELETE event", "SELECT has_table_privilege(:role, 'sop_proposal_event', 'DELETE')"),
            ("TRUNCATE event", "SELECT has_table_privilege(:role, 'sop_proposal_event', 'TRUNCATE')"),
            (
                "DELETE proposal",
                "SELECT has_table_privilege(:role, 'sop_improvement_proposal', 'DELETE')",
            ),
        ):
            allowed = conn.execute(text(statement), {"role": APP_ROLE}).scalar_one()
            lines.append(f"   {privilege:16} -> {'ALLOWED' if allowed else 'denied'}")
    engine.dispose()
    write("schema.txt", "\n".join(lines) + "\n")


def main() -> int:
    run_tests()
    run_alembic()
    run_schema()
    run_openapi()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
