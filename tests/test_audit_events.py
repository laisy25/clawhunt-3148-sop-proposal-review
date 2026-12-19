"""Acceptance criterion 3: every transition appends exactly one audit event.

``sop_proposal_event`` records ``from_status`` and ``to_status`` for the move,
plus who did it and the reviewer's note.
"""

from __future__ import annotations

import pytest

from tests.helpers import (
    OWNER,
    OWNER_ROLES,
    SUBMITTER,
    SUBMITTER_ROLES,
    create_proposal,
    events,
    reach_state,
    transition,
)
from tests.test_state_machine_legal import LEGAL_CASES


@pytest.mark.parametrize("start_state,action,expected,actor,roles,extra", LEGAL_CASES)
def test_transition_appends_one_event_with_correct_statuses(
    client, seeded, start_state, action, expected, actor, roles, extra
):
    created = create_proposal(client)
    reach_state(client, created["id"], start_state)
    before = events(client, created["id"])

    response = transition(
        client, created["id"], action, actor=actor, roles=roles, **extra
    )
    assert response.status_code == 200, response.text

    after = events(client, created["id"])
    assert len(after) == len(before) + 1
    event = after[-1]
    assert event["proposal_id"] == created["id"]
    assert event["from_status"] == start_state
    assert event["to_status"] == expected
    assert event["action"] == action
    assert event["actor_id"] == actor
    assert event["note"] == extra.get("note")


def test_creation_appends_one_event_from_null_to_draft(client, seeded):
    created = create_proposal(client)
    trail = events(client, created["id"])
    assert len(trail) == 1
    assert trail[0]["from_status"] is None
    assert trail[0]["to_status"] == "draft"
    assert trail[0]["action"] == "create"
    assert trail[0]["actor_id"] == SUBMITTER


def test_event_trail_follows_the_whole_review_cycle(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "released")

    trail = [(event["from_status"], event["to_status"], event["action"]) for event in events(client, created["id"])]
    assert trail == [
        (None, "draft", "create"),
        ("draft", "submitted", "submit"),
        ("submitted", "in_review", "start_review"),
        ("in_review", "accepted", "accept"),
        ("accepted", "scheduled", "schedule"),
        ("scheduled", "released", "release"),
    ]
    # each row carries its own actor; the reviewer is bound from start_review on
    actors = [event["actor_id"] for event in events(client, created["id"])]
    assert actors[:3] == [SUBMITTER, SUBMITTER, OWNER]


def test_revision_loop_is_fully_audited(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "needs_revision")
    response = transition(
        client,
        created["id"],
        "submit",
        actor=SUBMITTER,
        roles=SUBMITTER_ROLES,
        note="补上了排队数据",
    )
    assert response.status_code == 200, response.text

    trail = [(event["from_status"], event["to_status"], event["action"]) for event in events(client, created["id"])]
    assert trail[-2:] == [
        ("in_review", "needs_revision", "needs_revision"),
        ("needs_revision", "submitted", "submit"),
    ]


def test_alias_transition_is_audited_once_as_needs_revision(client, seeded):
    """``request_revision`` is normalised: one row, canonical action, correct from/to."""
    created = create_proposal(client)
    reach_state(client, created["id"], "in_review")
    before = events(client, created["id"])

    response = transition(
        client,
        created["id"],
        "request_revision",
        actor=OWNER,
        roles=OWNER_ROLES,
        note="改用订单动作名回退",
    )
    assert response.status_code == 200, response.text

    after = events(client, created["id"])
    assert len(after) == len(before) + 1
    event = after[-1]
    assert event["from_status"] == "in_review"
    assert event["to_status"] == "needs_revision"
    assert event["action"] == "needs_revision"
    assert event["actor_id"] == OWNER
    assert event["note"] == "改用订单动作名回退"


def test_failed_transition_writes_no_event(client, seeded):
    created = create_proposal(client)
    before = events(client, created["id"])
    response = transition(client, created["id"], "accept", actor=OWNER, roles=OWNER_ROLES)
    assert response.status_code == 409
    assert len(events(client, created["id"])) == len(before)


def test_patch_does_not_append_a_transition_event(client, seeded):
    created = create_proposal(client)
    before = events(client, created["id"])
    response = client.patch(
        f"/api/sop-proposals/{created['id']}",
        json={"title": "签到台排队超过 15 分钟时的分流步骤（修订）"},
        headers={
            "X-Actor-Id": SUBMITTER,
            "X-Actor-Roles": SUBMITTER_ROLES,
        },
    )
    assert response.status_code == 200, response.text
    assert len(events(client, created["id"])) == len(before)
