"""Request/response shapes and JSON Schema validation.

The business fields of a proposal are validated against the frozen
S6-SOPR-012 contract in ``docs/schema/sop_improvement_proposal.schema.json``
(Draft 2020-12).  PATCH is validated *after* being merged onto the stored
document, so a patch can never leave an invalid row behind.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict, Field

from . import state_machine
from .errors import NotFound, Unprocessable
from .models import SopImprovementProposal, SopProposalEvent

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "schema"
    / "sop_improvement_proposal.schema.json"
)

BUSINESS_FIELDS: tuple[str, ...] = (
    "template_id",
    "title",
    "problem_statement",
    "proposed_change",
    "expected_impact",
    "priority",
    "affected_step_no",
    "tags",
    "evidence_links",
)

#: Fields a client may never write directly; they belong to the review flow.
IMMUTABLE_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "org_id",
        "site_id",
        "status",
        "submitter_id",
        "reviewer_id",
        "decision_note",
        "target_version_no",
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
        "deleted_at",
    }
)

UUID_FIELDS = frozenset({"template_id"})

MAX_NOTE_LENGTH = 2000


@lru_cache(maxsize=1)
def proposal_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(
        proposal_schema(), format_checker=FormatChecker()
    )


def _pointer(parts: list[Any]) -> str:
    if not parts:
        return "/"
    return "/" + "/".join(str(part) for part in parts)


def _raise_schema_error(errors) -> None:
    details = [
        {
            "pointer": _pointer(list(error.absolute_path)),
            "message": error.message,
            "validator": error.validator,
        }
        for error in sorted(errors, key=lambda err: list(err.absolute_path))
    ]
    first = details[0]
    raise Unprocessable(
        f"proposal document failed JSON Schema validation at {first['pointer']}: "
        f"{first['message']}",
        code="schema_validation_failed",
        details={"schema": "sop_improvement_proposal@S6-SOPR-012", "errors": details},
    )


def document_from_model(proposal: SopImprovementProposal) -> dict[str, Any]:
    return {
        "template_id": str(proposal.template_id),
        "title": proposal.title,
        "problem_statement": proposal.problem_statement,
        "proposed_change": proposal.proposed_change,
        "expected_impact": proposal.expected_impact,
        "priority": proposal.priority,
        "affected_step_no": proposal.affected_step_no,
        "tags": list(proposal.tags or []),
        "evidence_links": list(proposal.evidence_links or []),
    }


def _normalize(document: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(document)
    for field in UUID_FIELDS:
        value = normalized.get(field)
        if isinstance(value, UUID):
            normalized[field] = str(value)
    return normalized


def validate_document(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a complete business document (create or merged patch)."""
    if not isinstance(payload, dict):
        raise Unprocessable("request body must be a JSON object", code="body_not_object")
    document = _normalize(payload)
    errors = list(_validator().iter_errors(document))
    if errors:
        _raise_schema_error(errors)
    return {
        "template_id": UUID(document["template_id"]),
        "title": document["title"].strip(),
        "problem_statement": document["problem_statement"],
        "proposed_change": document["proposed_change"],
        "expected_impact": document.get("expected_impact"),
        "priority": document["priority"],
        "affected_step_no": document.get("affected_step_no"),
        "tags": list(document.get("tags") or []),
        "evidence_links": list(document.get("evidence_links") or []),
    }


def apply_patch(payload: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Reject unknown/immutable keys, then validate the merged document."""
    if not isinstance(payload, dict):
        raise Unprocessable("request body must be a JSON object", code="body_not_object")
    if not payload:
        raise Unprocessable("patch body is empty", code="empty_patch")
    immutable = sorted(key for key in payload if key in IMMUTABLE_FIELDS)
    if immutable:
        raise Unprocessable(
            "fields owned by the review flow cannot be written by PATCH",
            code="immutable_field",
            details={"fields": immutable},
        )
    unknown = sorted(key for key in payload if key not in BUSINESS_FIELDS)
    if unknown:
        raise Unprocessable(
            "unknown fields in patch body",
            code="unknown_field",
            details={"fields": unknown},
        )
    merged = dict(current)
    merged.update(payload)
    return validate_document(merged)


#: Accepted ``action`` tokens, in the order the order lists them: the eight
#: canonical actions first, then compatibility aliases.  Enforced equal to
#: ``state_machine.ACCEPTED_ACTIONS`` by the OpenAPI sync test.
ACTION_TOKENS: tuple[str, ...] = (
    "submit",
    "withdraw",
    "start_review",
    "accept",
    "reject",
    "needs_revision",
    "schedule",
    "release",
    "request_revision",
)


class TransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(
        min_length=1,
        max_length=32,
        description=(
            "状态机动作：submit / withdraw / start_review / accept / reject / "
            "needs_revision / schedule / release。退回修改用 needs_revision；"
            "request_revision 是兼容别名，进入判定前归一为 needs_revision，"
            "权限、审计 action 与错误详情都记规范名。"
        ),
        json_schema_extra={
            "enum": list(ACTION_TOKENS),
            "x-action-aliases": dict(state_machine.ACTION_ALIASES),
        },
    )
    note: str | None = Field(default=None, max_length=MAX_NOTE_LENGTH)
    target_version_no: str | None = Field(default=None, max_length=32)


def proposal_to_dict(proposal: SopImprovementProposal) -> dict[str, Any]:
    return {
        "id": str(proposal.id),
        "org_id": str(proposal.org_id),
        "site_id": str(proposal.site_id),
        "template_id": str(proposal.template_id),
        "title": proposal.title,
        "problem_statement": proposal.problem_statement,
        "proposed_change": proposal.proposed_change,
        "expected_impact": proposal.expected_impact,
        "priority": proposal.priority,
        "affected_step_no": proposal.affected_step_no,
        "tags": list(proposal.tags or []),
        "evidence_links": list(proposal.evidence_links or []),
        "status": proposal.status,
        "submitter_id": str(proposal.submitter_id),
        "reviewer_id": str(proposal.reviewer_id) if proposal.reviewer_id else None,
        "decision_note": proposal.decision_note,
        "target_version_no": proposal.target_version_no,
        "created_at": proposal.created_at.isoformat() if proposal.created_at else None,
        "created_by": str(proposal.created_by),
        "updated_at": proposal.updated_at.isoformat() if proposal.updated_at else None,
        "updated_by": str(proposal.updated_by) if proposal.updated_by else None,
        "deleted_at": proposal.deleted_at.isoformat() if proposal.deleted_at else None,
    }


def event_to_dict(event: SopProposalEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "proposal_id": str(event.proposal_id),
        "from_status": event.from_status,
        "to_status": event.to_status,
        "action": event.action,
        "actor_id": str(event.actor_id),
        "note": event.note,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def ensure_found(proposal: SopImprovementProposal | None, proposal_id: UUID) -> SopImprovementProposal:
    if proposal is None:
        raise NotFound(
            "proposal not found", details={"proposal_id": str(proposal_id)}
        )
    return proposal
