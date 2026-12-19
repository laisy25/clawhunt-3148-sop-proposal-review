"""Acceptance criterion 2 (and the rest of the permission surface).

Authorization is checked before state reasoning, so an outsider always gets 403
and never learns whether the move would have been legal.  A role alone is not a
scope: the actor must also own the proposal's template.
"""

from __future__ import annotations

from tests.helpers import (
    ORG_ID,
    OTHER_OWNER,
    OTHER_TEMPLATE_ID,
    OWNER,
    OWNER_ROLES,
    SITE_ID,
    STRANGER,
    SUBMITTER,
    SUBMITTER_ROLES,
    create_proposal,
    events,
    proposal,
    reach_state,
    transition,
)

MEMBER_HEADERS = {"X-Actor-Id": STRANGER, "X-Actor-Roles": SUBMITTER_ROLES}


def test_non_sop_owner_accept_returns_403(client, seeded):
    """AC 2: a plain member cannot accept, even on an in_review proposal."""
    created = create_proposal(client)
    reach_state(client, created["id"], "in_review")
    before = events(client, created["id"])

    response = transition(
        client, created["id"], "accept", actor=STRANGER, roles=SUBMITTER_ROLES
    )

    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "sop_owner_role_required"
    assert proposal(client, created["id"])["status"] == "in_review"
    assert len(events(client, created["id"])) == len(before)


def test_sop_owner_of_another_template_returns_403(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "in_review")
    previous = events(client, created["id"])

    response = transition(
        client, created["id"], "accept", actor=OTHER_OWNER, roles=OWNER_ROLES
    )

    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "template_not_owned"
    assert detail["details"]["template_id"] == created["template_id"]
    assert proposal(client, created["id"])["status"] == "in_review"
    assert len(events(client, created["id"])) == len(previous)


def test_non_sop_owner_needs_revision_returns_403(client, seeded):
    """The order's send-back action ``needs_revision`` is SOP-owner-only.

    Both halves of the capability are checked: a plain member lacks the role,
    and a SOP owner scoped to another template lacks the scope.
    """
    created = create_proposal(client)
    reach_state(client, created["id"], "in_review")
    before = events(client, created["id"])

    no_role = transition(
        client, created["id"], "needs_revision", actor=STRANGER, roles=SUBMITTER_ROLES
    )
    assert no_role.status_code == 403, no_role.text
    assert no_role.json()["detail"]["code"] == "sop_owner_role_required"

    other_template = transition(
        client, created["id"], "needs_revision", actor=OTHER_OWNER, roles=OWNER_ROLES
    )
    assert other_template.status_code == 403, other_template.text
    assert other_template.json()["detail"]["code"] == "template_not_owned"

    assert proposal(client, created["id"])["status"] == "in_review"
    assert len(events(client, created["id"])) == len(before)


def test_request_revision_alias_requires_sop_owner(client, seeded):
    """The compatibility alias cannot bypass the capability check."""
    created = create_proposal(client)
    reach_state(client, created["id"], "in_review")
    before = events(client, created["id"])

    response = transition(
        client, created["id"], "request_revision", actor=STRANGER, roles=SUBMITTER_ROLES
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "sop_owner_role_required"
    assert proposal(client, created["id"])["status"] == "in_review"
    assert len(events(client, created["id"])) == len(before)


def test_owner_role_without_scope_cannot_schedule(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "accepted")

    response = transition(
        client,
        created["id"],
        "schedule",
        actor=STRANGER,
        roles=OWNER_ROLES,
        target_version_no="12",
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "template_not_owned"
    assert proposal(client, created["id"])["status"] == "accepted"


def test_owner_role_missing_on_submitter_cannot_start_review(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "submitted")

    response = transition(
        client, created["id"], "start_review", actor=SUBMITTER, roles=SUBMITTER_ROLES
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "sop_owner_role_required"


def test_stranger_cannot_withdraw_someone_elses_proposal(client, seeded):
    created = create_proposal(client)
    response = transition(client, created["id"], "withdraw", actor=STRANGER)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_submitter"
    assert proposal(client, created["id"])["status"] == "draft"


def test_stranger_cannot_patch_someone_elses_proposal(client, seeded):
    created = create_proposal(client)
    response = client.patch(
        f"/api/sop-proposals/{created['id']}",
        json={"title": "被改掉的标题"},
        headers=MEMBER_HEADERS,
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_submitter"
    assert proposal(client, created["id"])["title"] != "被改掉的标题"


def test_stranger_cannot_submit_someone_elses_draft(client, seeded):
    created = create_proposal(client)
    response = transition(client, created["id"], "submit", actor=STRANGER)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_submitter"
    assert proposal(client, created["id"])["status"] == "draft"


def test_sop_owner_can_review_after_being_scoped(client, seeded):
    """Control case: the same actor succeeds once the template scope exists."""
    created = create_proposal(client)
    reach_state(client, created["id"], "submitted")
    response = transition(
        client, created["id"], "start_review", actor=OWNER, roles=OWNER_ROLES
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "in_review"
    assert response.json()["reviewer_id"] == OWNER


def test_missing_actor_header_returns_401(client, seeded):
    response = client.get("/api/sop-proposals")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "actor_required"


def test_other_tenant_sees_nothing(client, seeded):
    created = create_proposal(client)
    response = client.get(
        f"/api/sop-proposals/{created['id']}",
        headers={"X-Actor-Id": SUBMITTER, "X-Org-Id": "99999999-9999-4999-8999-999999999999"},
    )
    assert response.status_code == 404
    listed = client.get(
        "/api/sop-proposals",
        headers={"X-Actor-Id": SUBMITTER, "X-Org-Id": "99999999-9999-4999-8999-999999999999"},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 0
