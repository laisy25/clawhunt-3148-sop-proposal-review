"""Append-only audit writes.

Every transition -- including creation -- appends exactly one
``sop_proposal_event`` row *in the same transaction* as the business update.
If the transaction rolls back, no event survives, so the trail can never claim
something that did not happen.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from .models import SopImprovementProposal, SopProposalEvent


def record_event(
    session: Session,
    proposal: SopImprovementProposal,
    *,
    from_status: str | None,
    to_status: str,
    action: str,
    actor_id: UUID,
    note: str | None = None,
) -> SopProposalEvent:
    event = SopProposalEvent(
        org_id=proposal.org_id,
        site_id=proposal.site_id,
        created_by=actor_id,
        updated_by=actor_id,
        proposal_id=proposal.id,
        from_status=from_status,
        to_status=to_status,
        action=action,
        actor_id=actor_id,
        note=note,
    )
    session.add(event)
    return event
