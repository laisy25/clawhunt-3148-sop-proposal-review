"""ORM models for the SOP improvement-proposal register.

Two business tables plus one ownership (scope) table:

* ``sop_improvement_proposal`` -- the proposal register.  Business fields follow
  the frozen S6-SOPR-012 JSON Schema (``docs/schema/...``); the review columns
  (``status``, ``reviewer_id``, ``decision_note``, ``target_version_no``) are
  owned by this ticket.
* ``sop_proposal_event`` -- append-only audit trail, one row per transition.
* ``sop_template_owner`` -- which actor is the SOP owner of which template.
  Stands in for the S2-IAM data scope until the real IAM is wired in.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PROPOSAL_STATUSES: tuple[str, ...] = (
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
PRIORITIES: tuple[str, ...] = ("low", "medium", "high", "urgent")


class Base(DeclarativeBase):
    pass


def _status_check(column: str, name: str, values: tuple[str, ...]) -> CheckConstraint:
    joined = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({joined})", name=name)


class BusinessColumns:
    """Columns every business table of the platform carries."""

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SopImprovementProposal(BusinessColumns, Base):
    __tablename__ = "sop_improvement_proposal"
    __table_args__ = (
        _status_check("status", "ck_sop_proposal_status", PROPOSAL_STATUSES),
        _status_check("priority", "ck_sop_proposal_priority", PRIORITIES),
        CheckConstraint(
            "target_version_no IS NULL OR length(btrim(target_version_no)) > 0",
            name="ck_sop_proposal_target_version_not_blank",
        ),
        CheckConstraint(
            "status <> 'scheduled' OR target_version_no IS NOT NULL",
            name="ck_sop_proposal_scheduled_needs_version",
        ),
        UniqueConstraint("id", "org_id", name="uq_sop_proposal_id_org"),
        Index(
            "ix_sop_proposal_org_status",
            "org_id",
            "status",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_sop_proposal_template",
            "org_id",
            "template_id",
            "status",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_sop_proposal_org_site",
            "org_id",
            "site_id",
            "created_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_sop_proposal_org_priority",
            "org_id",
            "priority",
            "created_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    template_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    problem_statement: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_change: Mapped[str] = mapped_column(Text, nullable=False)
    expected_impact: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'medium'")
    )
    affected_step_no: Mapped[int | None] = mapped_column(Integer)
    tags: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    evidence_links: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'draft'")
    )
    submitter_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    target_version_no: Mapped[str | None] = mapped_column(String(32))


class SopProposalEvent(BusinessColumns, Base):
    """Append-only.  The application role is granted INSERT/SELECT only."""

    __tablename__ = "sop_proposal_event"
    __table_args__ = (
        CheckConstraint(
            "from_status IS NULL OR from_status IN ("
            + ", ".join(f"'{value}'" for value in PROPOSAL_STATUSES)
            + ")",
            name="ck_sop_event_from_status",
        ),
        _status_check("to_status", "ck_sop_event_to_status", PROPOSAL_STATUSES),
        CheckConstraint(
            "from_status IS NULL OR from_status <> to_status",
            name="ck_sop_event_status_changes",
        ),
        Index("ix_sop_event_proposal", "proposal_id", "created_at"),
    )

    proposal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sop_improvement_proposal.id", ondelete="CASCADE"),
        nullable=False,
    )
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class SopTemplateOwner(Base):
    """S2-IAM seam: SOP owner scope per template (one owner per template)."""

    __tablename__ = "sop_template_owner"
    __table_args__ = (
        UniqueConstraint("org_id", "template_id", name="uq_sop_template_owner_scope"),
        Index("ix_sop_template_owner_actor", "org_id", "actor_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    template_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
