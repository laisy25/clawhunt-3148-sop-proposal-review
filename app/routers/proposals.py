"""HTTP surface for the improvement-proposal register."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, status as http_status
from sqlalchemy.orm import Session

from .. import service, state_machine
from ..db import get_db
from ..iam import Principal, get_principal
from ..schemas import TransitionRequest, proposal_schema

MAX_PAGE_SIZE = 100

router = APIRouter(prefix="/api/sop-proposals", tags=["sop-proposals"])

SessionDep = Annotated[Session, Depends(get_db)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]


def _document_schema() -> dict[str, Any]:
    """The frozen S6-SOPR-012 contract, emitted into components as-is."""
    schema = {key: value for key, value in proposal_schema().items() if key not in {"$schema", "$id"}}
    return schema


_DOC_SCHEMA = _document_schema()
_CREATE_EXTRA = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": _DOC_SCHEMA}},
    }
}


@router.get("/meta")
def get_state_machine() -> dict[str, Any]:
    """Published graph: the front-end renders buttons from this, not from code.

    ``transitions`` publishes the canonical actions only.  ``actions`` lists
    every accepted input token and ``action_aliases`` maps the compatibility
    spellings (``request_revision``) to their canonical target; aliases never
    add an edge, they are normalised before permission and state checks.
    """
    return {
        "statuses": list(state_machine.STATUSES),
        "terminal_statuses": sorted(state_machine.TERMINAL_STATUSES),
        "actions": sorted(state_machine.ACCEPTED_ACTIONS),
        "action_aliases": dict(state_machine.ACTION_ALIASES),
        "transitions": state_machine.describe(),
    }


@router.post("", status_code=http_status.HTTP_201_CREATED, openapi_extra=_CREATE_EXTRA)
def create_proposal(
    session: SessionDep,
    principal: PrincipalDep,
    payload: Annotated[dict[str, Any], Body(...)],
) -> dict[str, Any]:
    return service.create_proposal(session, principal, payload)


@router.get("")
def list_proposals(
    session: SessionDep,
    principal: PrincipalDep,
    template_id: UUID | None = None,
    status: str | None = None,
    priority: str | None = None,
    site_id: UUID | None = None,
    submitter_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    return service.list_proposals(
        session,
        principal,
        template_id=template_id,
        status=status,
        priority=priority,
        site_id=site_id,
        submitter_id=submitter_id,
        page=page,
        page_size=page_size,
        page_size_max=MAX_PAGE_SIZE,
    )


@router.get("/{proposal_id}")
def get_proposal(
    session: SessionDep, principal: PrincipalDep, proposal_id: UUID
) -> dict[str, Any]:
    return service.get_proposal(session, principal, proposal_id)


@router.patch("/{proposal_id}", openapi_extra={
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": _DOC_SCHEMA}},
    }
})
def update_proposal(
    session: SessionDep,
    principal: PrincipalDep,
    proposal_id: UUID,
    payload: Annotated[dict[str, Any], Body(...)],
) -> dict[str, Any]:
    return service.update_proposal(session, principal, proposal_id, payload)


@router.post("/{proposal_id}/transitions")
def transition_proposal(
    session: SessionDep,
    principal: PrincipalDep,
    proposal_id: UUID,
    payload: TransitionRequest,
) -> dict[str, Any]:
    return service.apply_transition(
        session,
        principal,
        proposal_id,
        action=payload.action,
        note=payload.note,
        target_version_no=payload.target_version_no,
    )


@router.get("/{proposal_id}/events")
def list_events(
    session: SessionDep, principal: PrincipalDep, proposal_id: UUID
) -> dict[str, Any]:
    return {"items": service.list_events(session, principal, proposal_id)}
