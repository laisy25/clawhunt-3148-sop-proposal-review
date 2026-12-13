"""SOP improvement proposal register, append-only event trail, template owners.

Revision ID: 3148a1_sop_proposal
Revises: none
Create Date: 2026-12-06

The migration also pins the database-level half of the append-only guarantee:
the runtime role may ``SELECT, INSERT`` on ``sop_proposal_event`` and nothing
else, so "no rewriting history" is enforced by PostgreSQL, not by application
discipline.  The role name comes from ``SOP_APP_DB_ROLE``; when it is unset the
GRANT/REVOKE block is skipped (single-role local setups).
"""

from __future__ import annotations

import os
import re

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "3148a1_sop_proposal"
down_revision = None
branch_labels = None
depends_on = None

STATUSES = (
    "draft",
    "submitted",
    "in_review",
    "accepted",
    "rejected",
    "needs_revision",
    "scheduled",
    "released",
    "withdrawn",
)
PRIORITIES = ("low", "medium", "high", "urgent")

_ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _app_role() -> str | None:
    role = (os.environ.get("SOP_APP_DB_ROLE") or "").strip()
    if not role:
        return None
    if not _ROLE_RE.match(role):
        raise ValueError(f"SOP_APP_DB_ROLE is not a plain identifier: {role!r}")
    return role


def _status_in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.create_table(
        "sop_improvement_proposal",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("problem_statement", sa.Text(), nullable=False),
        sa.Column("proposed_change", sa.Text(), nullable=False),
        sa.Column("expected_impact", sa.Text(), nullable=True),
        sa.Column(
            "priority",
            sa.String(length=16),
            server_default=sa.text("'medium'"),
            nullable=False,
        ),
        sa.Column("affected_step_no", sa.Integer(), nullable=True),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "evidence_links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'draft'"),
            nullable=False,
        ),
        sa.Column("submitter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reviewer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("target_version_no", sa.String(length=32), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_sop_improvement_proposal"),
        sa.UniqueConstraint("id", "org_id", name="uq_sop_proposal_id_org"),
        sa.CheckConstraint(
            f"status IN ({_status_in(STATUSES)})", name="ck_sop_proposal_status"
        ),
        sa.CheckConstraint(
            f"priority IN ({_status_in(PRIORITIES)})", name="ck_sop_proposal_priority"
        ),
        sa.CheckConstraint(
            "target_version_no IS NULL OR length(btrim(target_version_no)) > 0",
            name="ck_sop_proposal_target_version_not_blank",
        ),
        sa.CheckConstraint(
            "status <> 'scheduled' OR target_version_no IS NOT NULL",
            name="ck_sop_proposal_scheduled_needs_version",
        ),
    )
    op.create_index(
        "ix_sop_proposal_org_status",
        "sop_improvement_proposal",
        ["org_id", "status"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_sop_proposal_template",
        "sop_improvement_proposal",
        ["org_id", "template_id", "status"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_sop_proposal_org_site",
        "sop_improvement_proposal",
        ["org_id", "site_id", "created_at"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_sop_proposal_org_priority",
        "sop_improvement_proposal",
        ["org_id", "priority", "created_at"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "sop_proposal_event",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        # clock_timestamp() (not now()) so several rows written in one
        # transaction still order deterministically.
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("proposal_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["sop_improvement_proposal.id"],
            name="fk_sop_event_proposal",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sop_proposal_event"),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN (" + _status_in(STATUSES) + ")",
            name="ck_sop_event_from_status",
        ),
        sa.CheckConstraint(
            f"to_status IN ({_status_in(STATUSES)})", name="ck_sop_event_to_status"
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status <> to_status",
            name="ck_sop_event_status_changes",
        ),
    )
    op.create_index(
        "ix_sop_event_proposal",
        "sop_proposal_event",
        ["proposal_id", "created_at"],
    )

    op.create_table(
        "sop_template_owner",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sop_template_owner"),
        sa.UniqueConstraint(
            "org_id", "template_id", name="uq_sop_template_owner_scope"
        ),
    )
    op.create_index(
        "ix_sop_template_owner_actor", "sop_template_owner", ["org_id", "actor_id"]
    )

    role = _app_role()
    if role:
        bind = op.get_bind()
        identity = f'"{role}"'
        bind.execute(sa.text(f"GRANT USAGE ON SCHEMA public TO {identity}"))
        # No DELETE on any table.  The runtime never hard-deletes a proposal
        # (removal is ``deleted_at``), and DELETE on the proposal table would
        # let the runtime role erase audit rows through the event table's
        # ``ON DELETE CASCADE`` -- i.e. rewrite history without ever touching
        # ``sop_proposal_event``.  Append-only therefore starts here.
        bind.execute(
            sa.text(
                "GRANT SELECT, INSERT, UPDATE "
                f"ON sop_improvement_proposal, sop_template_owner TO {identity}"
            )
        )
        bind.execute(
            sa.text(f"GRANT SELECT, INSERT ON sop_proposal_event TO {identity}")
        )
        bind.execute(
            sa.text(
                "REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER "
                f"ON sop_proposal_event FROM {identity}"
            )
        )


def downgrade() -> None:
    role = _app_role()
    if role:
        bind = op.get_bind()
        identity = f'"{role}"'
        bind.execute(
            sa.text(
                "REVOKE ALL ON sop_improvement_proposal, sop_proposal_event, "
                f"sop_template_owner FROM {identity}"
            )
        )
    op.drop_index("ix_sop_template_owner_actor", table_name="sop_template_owner")
    op.drop_table("sop_template_owner")
    op.drop_index("ix_sop_event_proposal", table_name="sop_proposal_event")
    op.drop_table("sop_proposal_event")
    op.drop_index("ix_sop_proposal_org_priority", table_name="sop_improvement_proposal")
    op.drop_index("ix_sop_proposal_org_site", table_name="sop_improvement_proposal")
    op.drop_index("ix_sop_proposal_template", table_name="sop_improvement_proposal")
    op.drop_index("ix_sop_proposal_org_status", table_name="sop_improvement_proposal")
    op.drop_table("sop_improvement_proposal")
