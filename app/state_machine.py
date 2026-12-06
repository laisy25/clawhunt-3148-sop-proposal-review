"""The proposal review state machine.

Deliberately a pure, table-driven module: the legal graph, the capability each
action needs and the terminal states are data, so the routers, the service and
the tests all read the same source of truth.

     draft ──submit──────────► submitted ──start_review──► in_review
       │  ▲                       │                          │
       │  └──withdraw──┐          │                          ├─accept──► accepted ──schedule──► scheduled ──release──► released
       │               ▼          │                          ├─reject──► rejected
       └────────────► withdrawn ◄─┘                          └─request_revision──► needs_revision
                                                                                        │
                                                                        needs_revision ──submit──► submitted
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import Conflict

STATUSES: tuple[str, ...] = (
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

TERMINAL_STATUSES = frozenset({"rejected", "released", "withdrawn"})

SUBMITTER_ACTIONS = frozenset({"submit", "withdraw"})
SOP_OWNER_ACTIONS = frozenset(
    {"start_review", "accept", "reject", "request_revision", "schedule", "release"}
)
ACTIONS = SUBMITTER_ACTIONS | SOP_OWNER_ACTIONS

#: (from_status, action) -> to_status.  This dict *is* the specification.
TRANSITIONS: dict[tuple[str, str], str] = {
    ("draft", "submit"): "submitted",
    ("draft", "withdraw"): "withdrawn",
    ("submitted", "start_review"): "in_review",
    ("submitted", "withdraw"): "withdrawn",
    ("needs_revision", "submit"): "submitted",
    ("in_review", "accept"): "accepted",
    ("in_review", "reject"): "rejected",
    ("in_review", "request_revision"): "needs_revision",
    ("accepted", "schedule"): "scheduled",
    ("scheduled", "release"): "released",
}

#: Actions that mutate ``target_version_no`` and therefore need a payload field.
ACTIONS_REQUIRING_VERSION = frozenset({"schedule"})


class IllegalTransition(Conflict):
    """Raised with HTTP 409 when the requested edge is not in the graph."""

    def __init__(self, from_status: str, action: str) -> None:
        allowed = sorted(a for (status, a) in TRANSITIONS if status == from_status)
        super().__init__(
            f"action {action!r} is not allowed from status {from_status!r}",
            code="illegal_transition",
            details={
                "status": from_status,
                "action": action,
                "allowed_actions": allowed,
            },
        )
        self.from_status = from_status
        self.action = action


def is_legal(from_status: str, action: str) -> bool:
    return (from_status, action) in TRANSITIONS


def target_status(from_status: str, action: str) -> str:
    """Return the destination status or raise :class:`IllegalTransition`."""
    try:
        return TRANSITIONS[(from_status, action)]
    except KeyError:
        raise IllegalTransition(from_status, action) from None


def allowed_actions(from_status: str) -> tuple[str, ...]:
    return tuple(sorted(action for (status, action) in TRANSITIONS if status == from_status))


def is_terminal(status: str) -> bool:
    return status in TERMINAL_STATUSES


def action_capability(action: str) -> str:
    """``submitter`` or ``sop_owner``; unknown actions are rejected upstream."""
    if action in SUBMITTER_ACTIONS:
        return "submitter"
    if action in SOP_OWNER_ACTIONS:
        return "sop_owner"
    raise KeyError(action)


def describe() -> list[dict[str, object]]:
    """Machine-readable graph, served by ``GET /api/sop-proposals/meta``."""
    return [
        {
            "from": from_status,
            "action": action,
            "to": to_status,
            "capability": action_capability(action),
            "requires_target_version_no": action in ACTIONS_REQUIRING_VERSION,
        }
        for (from_status, action), to_status in sorted(TRANSITIONS.items())
    ]


def validate_table() -> None:
    """Structural invariants, cheap enough to assert at import time."""
    for (from_status, action), to_status in TRANSITIONS.items():
        if from_status not in STATUSES or to_status not in STATUSES:
            raise AssertionError(f"unknown status in {from_status}->{to_status!r}")
        if action not in ACTIONS:
            raise AssertionError(f"unknown action {action!r}")
        if from_status == to_status:
            raise AssertionError(f"self transition {from_status!r}")
    for status in TERMINAL_STATUSES:
        if any(source == status for (source, _action) in TRANSITIONS):
            raise AssertionError(f"terminal status {status!r} has outgoing edges")


validate_table()
