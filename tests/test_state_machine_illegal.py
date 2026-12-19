"""Acceptance criterion 1b: illegal edges are refused with 409 and change nothing.

Every case starts from a status the machine really reaches, so the 409 comes
from the transition table -- not from a malformed fixture.
"""

from __future__ import annotations

import pytest

from app import state_machine
from tests.helpers import (
    OWNER,
    OWNER_ROLES,
    SUBMITTER,
    SUBMITTER_ROLES,
    create_proposal,
    events,
    proposal,
    reach_state,
    transition,
)

ILLEGAL_CASES = [
    pytest.param("draft", "accept", OWNER, OWNER_ROLES, id="draft--accept"),
    pytest.param("draft", "start_review", OWNER, OWNER_ROLES, id="draft--start_review"),
    pytest.param("draft", "release", OWNER, OWNER_ROLES, id="draft--release"),
    pytest.param("draft", "needs_revision", OWNER, OWNER_ROLES, id="draft--needs_revision"),
    pytest.param("submitted", "accept", OWNER, OWNER_ROLES, id="submitted--accept"),
    pytest.param(
        "submitted", "needs_revision", OWNER, OWNER_ROLES, id="submitted--needs_revision"
    ),
    pytest.param("submitted", "schedule", OWNER, OWNER_ROLES, id="submitted--schedule"),
    pytest.param("in_review", "submit", SUBMITTER, SUBMITTER_ROLES, id="in_review--submit"),
    pytest.param(
        "in_review", "withdraw", SUBMITTER, SUBMITTER_ROLES, id="in_review--withdraw"
    ),
    pytest.param("needs_revision", "accept", OWNER, OWNER_ROLES, id="needs_revision--accept"),
    pytest.param(
        "needs_revision",
        "needs_revision",
        OWNER,
        OWNER_ROLES,
        id="needs_revision--needs_revision",
    ),
    pytest.param("accepted", "accept", OWNER, OWNER_ROLES, id="accepted--accept"),
    pytest.param(
        "accepted", "needs_revision", OWNER, OWNER_ROLES, id="accepted--needs_revision"
    ),
    pytest.param("scheduled", "submit", SUBMITTER, SUBMITTER_ROLES, id="scheduled--submit"),
    pytest.param("scheduled", "accept", OWNER, OWNER_ROLES, id="scheduled--accept"),
    pytest.param("released", "schedule", OWNER, OWNER_ROLES, id="released--schedule"),
    pytest.param("rejected", "submit", SUBMITTER, SUBMITTER_ROLES, id="rejected--submit"),
    pytest.param("withdrawn", "submit", SUBMITTER, SUBMITTER_ROLES, id="withdrawn--submit"),
    pytest.param(
        "withdrawn", "start_review", OWNER, OWNER_ROLES, id="withdrawn--start_review"
    ),
]


@pytest.mark.parametrize("start_state,action,actor,roles", ILLEGAL_CASES)
def test_illegal_transition_returns_409(
    client, seeded, start_state, action, actor, roles
):
    created = create_proposal(client)
    before = reach_state(client, created["id"], start_state)
    assert before["status"] == start_state
    event_count = len(events(client, created["id"]))

    response = transition(client, created["id"], action, actor=actor, roles=roles)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "illegal_transition"
    assert detail["details"]["status"] == start_state
    assert detail["details"]["action"] == action
    assert action not in detail["details"]["allowed_actions"]

    # nothing moved and nothing was audited
    assert proposal(client, created["id"])["status"] == start_state
    assert len(events(client, created["id"])) == event_count


def test_request_revision_alias_from_wrong_state_returns_409(client, seeded):
    """The alias is normalised *before* the table lookup, so wrong states still 409.

    The error reports the canonical action name and does not list it among the
    allowed actions; nothing moves and nothing is audited.
    """
    created = create_proposal(client)
    before = reach_state(client, created["id"], "submitted")
    assert before["status"] == "submitted"
    event_count = len(events(client, created["id"]))

    response = transition(
        client, created["id"], "request_revision", actor=OWNER, roles=OWNER_ROLES
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "illegal_transition"
    assert detail["details"]["status"] == "submitted"
    assert detail["details"]["action"] == "needs_revision"
    assert "needs_revision" not in detail["details"]["allowed_actions"]
    assert proposal(client, created["id"])["status"] == "submitted"
    assert len(events(client, created["id"])) == event_count


def test_illegal_transitions_cover_at_least_five_edges():
    """At least five *distinct* (status, action) pairs, none of them legal."""
    edges = {(case.values[0], case.values[1]) for case in ILLEGAL_CASES}
    assert len(ILLEGAL_CASES) >= 5
    assert len(edges) == len(ILLEGAL_CASES)  # no duplicated case
    assert len(edges) >= 5
    legal = {(from_status, action) for (from_status, action) in state_machine.TRANSITIONS}
    assert edges.isdisjoint(legal)
    # needs_revision is the order's action name: it is legal from in_review and
    # nowhere else, so the illegal set must not contain the legal in_review edge.
    assert ("in_review", "needs_revision") not in edges
    assert ("in_review", "needs_revision") in legal
