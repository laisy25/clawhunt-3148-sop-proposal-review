"""Acceptance criterion 1a: every legal edge of the state machine is allowed.

The case list below is written out by hand rather than derived from
``state_machine.TRANSITIONS``: a test generated from the same table it is
supposed to verify would happily bless a wrong table.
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

LEGAL_CASES = [
    pytest.param(
        "draft", "submit", "submitted", SUBMITTER, SUBMITTER_ROLES, {}, id="draft--submit"
    ),
    pytest.param(
        "draft", "withdraw", "withdrawn", SUBMITTER, SUBMITTER_ROLES, {}, id="draft--withdraw"
    ),
    pytest.param(
        "submitted",
        "start_review",
        "in_review",
        OWNER,
        OWNER_ROLES,
        {"note": "开始评审"},
        id="submitted--start_review",
    ),
    pytest.param(
        "submitted",
        "withdraw",
        "withdrawn",
        SUBMITTER,
        SUBMITTER_ROLES,
        {},
        id="submitted--withdraw",
    ),
    pytest.param(
        "needs_revision",
        "submit",
        "submitted",
        SUBMITTER,
        SUBMITTER_ROLES,
        {"note": "已按意见补充数据"},
        id="needs_revision--submit",
    ),
    pytest.param(
        "in_review",
        "accept",
        "accepted",
        OWNER,
        OWNER_ROLES,
        {"note": "纳入 12 版"},
        id="in_review--accept",
    ),
    pytest.param(
        "in_review",
        "reject",
        "rejected",
        OWNER,
        OWNER_ROLES,
        {"note": "与现行流程冲突"},
        id="in_review--reject",
    ),
    pytest.param(
        "in_review",
        "request_revision",
        "needs_revision",
        OWNER,
        OWNER_ROLES,
        {"note": "补一份排队时长截图"},
        id="in_review--request_revision",
    ),
    pytest.param(
        "accepted",
        "schedule",
        "scheduled",
        OWNER,
        OWNER_ROLES,
        {"target_version_no": "12"},
        id="accepted--schedule",
    ),
    pytest.param(
        "scheduled",
        "release",
        "released",
        OWNER,
        OWNER_ROLES,
        {"note": "版本 12 已发布"},
        id="scheduled--release",
    ),
]


@pytest.mark.parametrize("start_state,action,expected,actor,roles,extra", LEGAL_CASES)
def test_legal_transition_is_allowed(
    client, seeded, start_state, action, expected, actor, roles, extra
):
    created = create_proposal(client)
    before = reach_state(client, created["id"], start_state)
    assert before["status"] == start_state
    event_count = len(events(client, created["id"]))

    response = transition(
        client, created["id"], action, actor=actor, roles=roles, **extra
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["status"] == expected
    assert body["id"] == created["id"]
    assert len(events(client, created["id"])) == event_count + 1

    if action in state_machine.SOP_OWNER_ACTIONS:
        assert body["reviewer_id"] == actor
    if action in ("accept", "reject", "request_revision"):
        assert body["decision_note"] == extra["note"]
    if action == "schedule":
        assert body["target_version_no"] == "12"
    if action == "release":
        # releasing never drops the version binding recorded at schedule time
        assert body["target_version_no"] == "12"


def test_state_machine_is_fully_covered_by_legal_cases():
    covered = {(case.values[0], case.values[1]) for case in LEGAL_CASES}
    assert covered == set(state_machine.TRANSITIONS)


def test_published_graph_equals_enforced_graph(client):
    response = client.get("/api/sop-proposals/meta")
    assert response.status_code == 200
    published = {(row["from"], row["action"]): row["to"] for row in response.json()["transitions"]}
    assert published == state_machine.TRANSITIONS
    for status in state_machine.STATUSES:
        api_actions = {row["action"] for row in response.json()["transitions"] if row["from"] == status}
        assert api_actions == set(state_machine.allowed_actions(status))
