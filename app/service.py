"""Service layer: the only place that writes proposals.

Ordering of checks in :func:`apply_transition` is deliberate and tested:

1. unknown action            -> 422 ``unknown_action``
2. proposal missing          -> 404 ``not_found``
3. actor not allowed         -> 403 (before any state reasoning, so a stranger
                                 never learns whether the move would be legal)
4. illegal state machine edge-> 409 ``illegal_transition``
5. missing payload for the action -> 422 (``schedule`` needs a target version)

Row locks (``SELECT ... FOR UPDATE``) make concurrent double-clicks serialize:
the loser re-reads the new status and gets a 409 instead of emitting a duplicate
event.
"""

from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import state_machine
from .audit import record_event
from .errors import Conflict, NotFound, Unprocessable
from .iam import Principal
from .models import PROPOSAL_STATUSES, SopImprovementProposal, SopProposalEvent
from .permissions import ensure_capability, ensure_submitter
from .schemas import (
    apply_patch,
    document_from_model,
    event_to_dict,
    proposal_to_dict,
    validate_document,
)

VERSION_RE = re.compile(r"^[vV]?\d+(\.\d+){0,3}$")


def _lock(session: Session, proposal_id: UUID, org_id: UUID) -> SopImprovementProposal:
    stmt = (
        select(SopImprovementProposal)
        .where(SopImprovementProposal.id == proposal_id)
        .where(SopImprovementProposal.org_id == org_id)
        .where(SopImprovementProposal.deleted_at.is_(None))
        .with_for_update()
    )
    proposal = session.execute(stmt).scalar_one_or_none()
    if proposal is None:
        raise NotFound("proposal not found", details={"proposal_id": str(proposal_id)})
    return proposal


def create_proposal(
    session: Session, principal: Principal, payload: dict
) -> dict:
    document = validate_document(payload)
    proposal = SopImprovementProposal(
        org_id=principal.org_id,
        site_id=principal.site_id,
        created_by=principal.actor_id,
        updated_by=principal.actor_id,
        submitter_id=principal.actor_id,
        status="draft",
        **document,
    )
    session.add(proposal)
    session.flush()
    record_event(
        session,
        proposal,
        from_status=None,
        to_status="draft",
        action="create",
        actor_id=principal.actor_id,
    )
    session.commit()
    return proposal_to_dict(proposal)


def update_proposal(
    session: Session, principal: Principal, proposal_id: UUID, payload: dict
) -> dict:
    proposal = _lock(session, proposal_id, principal.org_id)
    ensure_submitter(principal, proposal)
    if proposal.status not in ("draft", "needs_revision"):
        raise Conflict(
            "only draft or needs_revision proposals can be edited",
            code="status_not_editable",
            details={
                "status": proposal.status,
                "editable_statuses": ["draft", "needs_revision"],
            },
        )
    document = apply_patch(payload, document_from_model(proposal))
    # The template *is* the review scope: ``ensure_sop_owner`` authorises
    # whoever owns ``proposal.template_id``.  Letting a submitter repoint the
    # proposal at another template after it left ``draft`` would silently move
    # the approval to a different owner, and the audit trail (transition-only)
    # would not record it.  Correcting the template is therefore a draft-only
    # edit; after that the submitter withdraws and files a new proposal.
    if document["template_id"] != proposal.template_id and proposal.status != "draft":
        raise Unprocessable(
            "template_id can only change while the proposal is a draft",
            code="immutable_field",
            details={
                "fields": ["template_id"],
                "status": proposal.status,
                "editable_statuses": ["draft"],
            },
        )
    for field, value in document.items():
        setattr(proposal, field, value)
    proposal.updated_by = principal.actor_id
    session.commit()
    return proposal_to_dict(proposal)


def apply_transition(
    session: Session,
    principal: Principal,
    proposal_id: UUID,
    *,
    action: str,
    note: str | None = None,
    target_version_no: str | None = None,
) -> dict:
    raw_action = (action or "").strip()
    # Aliases (``request_revision``) are normalised once, up front, so every
    # later step -- capability, transition table, decision_note, audit event --
    # sees the canonical action (``needs_revision``) and cannot drift apart.
    action = state_machine.canonical_action(raw_action)
    if action not in state_machine.ACTIONS:
        raise Unprocessable(
            f"unknown action {raw_action!r}",
            code="unknown_action",
            details={
                "action": raw_action,
                "allowed_actions": sorted(state_machine.ACCEPTED_ACTIONS),
                "action_aliases": dict(state_machine.ACTION_ALIASES),
            },
        )

    proposal = _lock(session, proposal_id, principal.org_id)
    ensure_capability(
        session, principal, proposal, state_machine.action_capability(action)
    )

    from_status = proposal.status
    to_status = state_machine.target_status(from_status, action)  # raises 409

    version: str | None = None
    if action in state_machine.ACTIONS_REQUIRING_VERSION:
        version = (target_version_no or "").strip()
        if not version:
            raise Unprocessable(
                "action 'schedule' requires target_version_no",
                code="target_version_required",
                details={"action": action},
            )
        if not VERSION_RE.match(version):
            raise Unprocessable(
                "target_version_no must look like 12, 1.4 or v2.0.1",
                code="invalid_target_version",
                details={"target_version_no": version},
            )

    if action in state_machine.SOP_OWNER_ACTIONS:
        proposal.reviewer_id = principal.actor_id
    if action in ("accept", "reject", "needs_revision"):
        proposal.decision_note = note
    if action == "schedule":
        proposal.target_version_no = version
    proposal.status = to_status
    proposal.updated_by = principal.actor_id

    record_event(
        session,
        proposal,
        from_status=from_status,
        to_status=to_status,
        action=action,
        actor_id=principal.actor_id,
        note=note,
    )
    session.commit()
    return proposal_to_dict(proposal)


def get_proposal(session: Session, principal: Principal, proposal_id: UUID) -> dict:
    stmt = (
        select(SopImprovementProposal)
        .where(SopImprovementProposal.id == proposal_id)
        .where(SopImprovementProposal.org_id == principal.org_id)
        .where(SopImprovementProposal.deleted_at.is_(None))
    )
    proposal = session.execute(stmt).scalar_one_or_none()
    if proposal is None:
        raise NotFound("proposal not found", details={"proposal_id": str(proposal_id)})
    return proposal_to_dict(proposal)


def list_events(session: Session, principal: Principal, proposal_id: UUID) -> list[dict]:
    get_proposal(session, principal, proposal_id)  # 404 + tenant scope
    stmt = (
        select(SopProposalEvent)
        .where(SopProposalEvent.proposal_id == proposal_id)
        .where(SopProposalEvent.org_id == principal.org_id)
        .order_by(SopProposalEvent.created_at.asc(), SopProposalEvent.id.asc())
    )
    return [event_to_dict(event) for event in session.execute(stmt).scalars()]


def _parse_status_filter(status: str | None) -> list[str]:
    if not status:
        return []
    values = [part.strip() for part in status.split(",") if part.strip()]
    unknown = [value for value in values if value not in PROPOSAL_STATUSES]
    if unknown:
        raise Unprocessable(
            "unknown status filter",
            code="invalid_status_filter",
            details={"unknown": unknown, "allowed": list(PROPOSAL_STATUSES)},
        )
    return values


def list_proposals(
    session: Session,
    principal: Principal,
    *,
    template_id: UUID | None = None,
    status: str | None = None,
    priority: str | None = None,
    site_id: UUID | None = None,
    submitter_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
    page_size_max: int = 100,
) -> dict:
    if page < 1:
        raise Unprocessable("page must be >= 1", code="invalid_page")
    if page_size < 1 or page_size > page_size_max:
        raise Unprocessable(
            f"page_size must be between 1 and {page_size_max}",
            code="invalid_page_size",
            details={"page_size_max": page_size_max},
        )
    statuses = _parse_status_filter(status)
    if priority is not None and priority not in ("low", "medium", "high", "urgent"):
        raise Unprocessable(
            "unknown priority filter",
            code="invalid_priority_filter",
            details={"priority": priority},
        )

    conditions = [
        SopImprovementProposal.org_id == principal.org_id,
        SopImprovementProposal.deleted_at.is_(None),
    ]
    if template_id is not None:
        conditions.append(SopImprovementProposal.template_id == template_id)
    if statuses:
        conditions.append(SopImprovementProposal.status.in_(statuses))
    if priority is not None:
        conditions.append(SopImprovementProposal.priority == priority)
    if site_id is not None:
        conditions.append(SopImprovementProposal.site_id == site_id)
    if submitter_id is not None:
        conditions.append(SopImprovementProposal.submitter_id == submitter_id)

    total = session.execute(
        select(func.count()).select_from(SopImprovementProposal).where(*conditions)
    ).scalar_one()

    stmt = (
        select(SopImprovementProposal)
        .where(*conditions)
        .order_by(
            SopImprovementProposal.created_at.desc(), SopImprovementProposal.id.desc()
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [proposal_to_dict(row) for row in session.execute(stmt).scalars()]
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }
