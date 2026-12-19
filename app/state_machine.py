"""The proposal review state machine.

Deliberately a pure, table-driven module: the legal graph, the capability each
action needs and the terminal states are data, so the routers, the service and
the tests all read the same source of truth.

The graph, one line per source status (exactly the ten edges in ``TRANSITIONS``)::

    draft          --submit-->          submitted
    draft          --withdraw-->        withdrawn
    submitted      --start_review-->    in_review
    submitted      --withdraw-->        withdrawn
    in_review      --accept-->          accepted
    in_review      --reject-->          rejected
    in_review      --needs_revision-->  needs_revision
    needs_revision --submit-->          submitted
    accepted       --schedule-->        scheduled
    scheduled      --release-->         released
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
    {"start_review", "accept", "reject", "needs_revision", "schedule", "release"}
)
ACTIONS = SUBMITTER_ACTIONS | SOP_OWNER_ACTIONS

#: Compatibility aliases for actions named differently in earlier drafts.
#: The order (and the workbench built from it) calls the send-back action
#: ``needs_revision``; ``request_revision`` stays accepted and is normalised to
#: the canonical token *before* permissions and the transition table are
#: consulted, so both spellings share one edge, one capability and one audit
#: action name.  Aliases are never additional edges.
ACTION_ALIASES: dict[str, str] = {"request_revision": "needs_revision"}

#: Every action token the API accepts: the eight canonical actions plus aliases.
ACCEPTED_ACTIONS = ACTIONS | frozenset(ACTION_ALIASES)

#: (from_status, action) -> to_status.  This dict *is* the specification.
TRANSITIONS: dict[tuple[str, str], str] = {
    ("draft", "submit"): "submitted",
    ("draft", "withdraw"): "withdrawn",
    ("submitted", "start_review"): "in_review",
    ("submitted", "withdraw"): "withdrawn",
    ("needs_revision", "submit"): "submitted",
    ("in_review", "accept"): "accepted",
    ("in_review", "reject"): "rejected",
    ("in_review", "needs_revision"): "needs_revision",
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


def canonical_action(action: str) -> str:
    """Map an accepted alias to its canonical action; other tokens pass through."""
    return ACTION_ALIASES.get(action, action)


def is_legal(from_status: str, action: str) -> bool:
    return (from_status, canonical_action(action)) in TRANSITIONS


def target_status(from_status: str, action: str) -> str:
    """Return the destination status or raise :class:`IllegalTransition`.

    Aliases are normalised first; the error reports the canonical action name
    so a client that sent ``request_revision`` from the wrong state is told
    about ``needs_revision`` (and sees it in ``allowed_actions``).
    """
    canonical = canonical_action(action)
    try:
        return TRANSITIONS[(from_status, canonical)]
    except KeyError:
        raise IllegalTransition(from_status, canonical) from None


def allowed_actions(from_status: str) -> tuple[str, ...]:
    return tuple(sorted(action for (status, action) in TRANSITIONS if status == from_status))


def is_terminal(status: str) -> bool:
    return status in TERMINAL_STATUSES


def action_capability(action: str) -> str:
    """``submitter`` or ``sop_owner``; unknown actions are rejected upstream.

    Takes an alias as well as a canonical action: ``request_revision`` needs
    exactly the same ``sop_owner`` capability as ``needs_revision``.
    """
    canonical = canonical_action(action)
    if canonical in SUBMITTER_ACTIONS:
        return "submitter"
    if canonical in SOP_OWNER_ACTIONS:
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
    for action in ACTIONS:
        if not any(edge_action == action for (_source, edge_action) in TRANSITIONS):
            raise AssertionError(f"action {action!r} has no transition")
    for alias, canonical in ACTION_ALIASES.items():
        if alias in ACTIONS:
            raise AssertionError(f"alias {alias!r} shadows a canonical action")
        if canonical not in ACTIONS:
            raise AssertionError(f"alias {alias!r} points at unknown action {canonical!r}")
        if alias == canonical:
            raise AssertionError(f"alias {alias!r} is its own target")


validate_table()
