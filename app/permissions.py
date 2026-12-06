"""Authorization for proposal actions.

Two capabilities, checked in this order inside the service:

1. **submitter** -- ``proposal.submitter_id == actor``.  Used by ``submit`` and
   ``withdraw``.
2. **sop_owner** -- the actor must (a) hold a SOP-owner role *and* (b) own the
   proposal's template.  Both halves are required: a role alone is not a scope.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .errors import Forbidden
from .iam import SOP_OWNER_ROLES, Principal
from .models import SopImprovementProposal, SopTemplateOwner


def ensure_submitter(principal: Principal, proposal: SopImprovementProposal) -> None:
    if proposal.submitter_id != principal.actor_id:
        raise Forbidden(
            "only the submitter may modify or withdraw this proposal",
            code="not_submitter",
            details={
                "proposal_id": str(proposal.id),
                "submitter_id": str(proposal.submitter_id),
            },
        )


def owns_template(session: Session, principal: Principal, template_id: UUID) -> bool:
    stmt = (
        select(SopTemplateOwner.id)
        .where(SopTemplateOwner.org_id == principal.org_id)
        .where(SopTemplateOwner.template_id == template_id)
        .where(SopTemplateOwner.actor_id == principal.actor_id)
        .limit(1)
    )
    return session.execute(stmt).first() is not None


def ensure_sop_owner(
    session: Session, principal: Principal, proposal: SopImprovementProposal
) -> None:
    if not principal.has_any_role(SOP_OWNER_ROLES):
        raise Forbidden(
            "this action requires the SOP owner role",
            code="sop_owner_role_required",
            details={"roles": sorted(principal.roles)},
        )
    if not owns_template(session, principal, proposal.template_id):
        raise Forbidden(
            "this action requires ownership of the proposal's SOP template",
            code="template_not_owned",
            details={
                "template_id": str(proposal.template_id),
                "actor_id": str(principal.actor_id),
            },
        )


def ensure_capability(
    session: Session,
    principal: Principal,
    proposal: SopImprovementProposal,
    capability: str,
) -> None:
    if capability == "submitter":
        ensure_submitter(principal, proposal)
        return
    if capability == "sop_owner":
        ensure_sop_owner(session, principal, proposal)
        return
    raise AssertionError(f"unknown capability {capability!r}")
