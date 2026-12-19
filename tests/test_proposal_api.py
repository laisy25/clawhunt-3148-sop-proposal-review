"""API behaviour: create / patch / list / transitions / contract."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app import state_machine
from app.schemas import ACTION_TOKENS
from tests.helpers import (
    ORG_ID,
    OTHER_SITE_ID,
    OTHER_TEMPLATE_ID,
    OWNER,
    OWNER_ROLES,
    SITE_ID,
    SUBMITTER,
    SUBMITTER_ROLES,
    TEMPLATE_ID,
    create_proposal,
    document,
    events,
    headers,
    proposal,
    reach_state,
    transition,
)


def test_create_returns_201_draft_and_binds_submitter(client, seeded):
    response = client.post(
        "/api/sop-proposals", json=document(), headers=headers(SUBMITTER)
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "draft"
    assert body["submitter_id"] == SUBMITTER
    assert body["created_by"] == SUBMITTER
    assert body["org_id"] == ORG_ID
    assert body["site_id"] == SITE_ID
    assert body["reviewer_id"] is None
    assert body["target_version_no"] is None
    assert body["priority"] == "high"
    assert body["tags"] == ["签到", "排队"]
    assert len(events(client, body["id"])) == 1


def test_create_uses_site_from_headers(client, seeded):
    response = client.post(
        "/api/sop-proposals",
        json=document(),
        headers=headers(SUBMITTER, site_id=OTHER_SITE_ID),
    )
    assert response.status_code == 201
    assert response.json()["site_id"] == OTHER_SITE_ID


def test_patch_draft_updates_fields(client, seeded):
    created = create_proposal(client)
    response = client.patch(
        f"/api/sop-proposals/{created['id']}",
        json={
            "title": "签到台排队超过 15 分钟时的双队列分流",
            "priority": "urgent",
            "affected_step_no": 4,
        },
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "签到台排队超过 15 分钟时的双队列分流"
    assert body["priority"] == "urgent"
    assert body["affected_step_no"] == 4
    assert body["updated_by"] == SUBMITTER
    assert body["status"] == "draft"


def test_patch_needs_revision_is_allowed(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "needs_revision")
    response = client.patch(
        f"/api/sop-proposals/{created['id']}",
        json={"proposed_change": "改为预登记队列 + 现场队列，现场超过 8 人开第二条。"},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "needs_revision"


def test_template_id_can_be_corrected_in_draft(client, seeded):
    """A draft is unreviewed, so fixing the template is a normal edit."""
    created = create_proposal(client)
    response = client.patch(
        f"/api/sop-proposals/{created['id']}",
        json={"template_id": OTHER_TEMPLATE_ID},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 200, response.text
    assert response.json()["template_id"] == OTHER_TEMPLATE_ID


def test_template_id_is_frozen_once_the_proposal_leaves_draft(client, seeded):
    """The template *is* the review scope: repointing it would move approval.

    ``ensure_sop_owner`` authorises the owner of ``proposal.template_id``, and
    the transition-only audit trail cannot record a silent repoint, so a
    submitter must withdraw and re-file instead of re-homing a reviewed
    proposal under a different owner.
    """
    created = create_proposal(client)
    pid = created["id"]

    # submitted / in_review are read-only as a whole: 409 before any field
    # reasoning, for template_id and for ordinary fields alike.
    transition(client, pid, "submit")
    for step in (None, "start_review"):
        if step:
            transition(client, pid, step, actor=OWNER, roles=OWNER_ROLES)
        for payload in ({"template_id": OTHER_TEMPLATE_ID}, {"title": "改名试试"}):
            response = client.patch(
                f"/api/sop-proposals/{pid}", json=payload, headers=headers(SUBMITTER)
            )
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "status_not_editable"

    # needs_revision is editable again, but the template stays frozen: 422.
    transition(
        client, pid, "needs_revision", actor=OWNER, roles=OWNER_ROLES, note="补数据"
    )
    before = events(client, pid)

    response = client.patch(
        f"/api/sop-proposals/{pid}",
        json={"template_id": OTHER_TEMPLATE_ID},
        headers=headers(SUBMITTER),
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "immutable_field"
    assert detail["details"]["fields"] == ["template_id"]
    assert detail["details"]["status"] == "needs_revision"
    assert proposal(client, pid)["template_id"] == TEMPLATE_ID
    assert len(events(client, pid)) == len(before)

    # An ordinary field is *not* locked in needs_revision.
    response = client.patch(
        f"/api/sop-proposals/{pid}",
        json={"title": "补数据后的标题"},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 200, response.text
    assert response.json()["title"] == "补数据后的标题"


def test_framework_validation_errors_use_the_error_envelope(client, seeded):
    """Bad UUID / oversized note / unknown route still answer ``detail.code``."""
    created = create_proposal(client)

    oversized_note = client.post(
        f"/api/sop-proposals/{created['id']}/transitions",
        json={"action": "submit", "note": "x" * 2001},
        headers=headers(SUBMITTER),
    )
    assert oversized_note.status_code == 422
    assert oversized_note.json()["detail"]["code"] == "invalid_request"
    assert oversized_note.json()["detail"]["details"]["errors"][0]["pointer"] == "/body/note"

    bad_uuid = client.get("/api/sop-proposals/not-a-uuid", headers=headers(SUBMITTER))
    assert bad_uuid.status_code == 422
    assert bad_uuid.json()["detail"]["code"] == "invalid_request"
    assert bad_uuid.json()["detail"]["details"]["errors"][0]["pointer"] == "/path/proposal_id"

    unknown_route = client.get("/api/sop-proposals-not-a-route", headers=headers(SUBMITTER))
    assert unknown_route.status_code == 404
    assert unknown_route.json()["detail"]["code"] == "not_found"


@pytest.mark.parametrize("state", ["submitted", "in_review", "accepted", "scheduled"])
def test_patch_is_rejected_outside_draft_and_needs_revision(client, seeded, state):
    created = create_proposal(client)
    reach_state(client, created["id"], state)
    response = client.patch(
        f"/api/sop-proposals/{created['id']}",
        json={"title": "评审之后偷偷改标题"},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "status_not_editable"
    assert detail["details"]["editable_statuses"] == ["draft", "needs_revision"]
    assert proposal(client, created["id"])["title"] != "评审之后偷偷改标题"


def test_list_filters_by_status_priority_template_and_site(client, seeded):
    draft = create_proposal(client, payload=document(title="甲方案草稿"))
    create_proposal(client, payload=document(title="乙方案高优", priority="urgent"))
    third = create_proposal(
        client,
        payload=document(
            title="丙方案其他模板",
            template_id=OTHER_TEMPLATE_ID,
            priority="low",
        ),
    )
    create_proposal(
        client,
        payload=document(title="丁方案其他站点"),
        site_id=OTHER_SITE_ID,
    )
    reach_state(client, draft["id"], "submitted")

    by_status = client.get(
        "/api/sop-proposals", params={"status": "submitted"}, headers=headers(SUBMITTER)
    ).json()
    assert [item["id"] for item in by_status["items"]] == [draft["id"]]

    by_priority = client.get(
        "/api/sop-proposals", params={"priority": "low"}, headers=headers(SUBMITTER)
    ).json()
    assert [item["id"] for item in by_priority["items"]] == [third["id"]]

    by_template = client.get(
        "/api/sop-proposals",
        params={"template_id": OTHER_TEMPLATE_ID},
        headers=headers(SUBMITTER),
    ).json()
    assert [item["id"] for item in by_template["items"]] == [third["id"]]

    by_site = client.get(
        "/api/sop-proposals",
        params={"site_id": OTHER_SITE_ID},
        headers=headers(SUBMITTER),
    ).json()
    assert len(by_site["items"]) == 1
    assert by_site["items"][0]["site_id"] == OTHER_SITE_ID


def test_list_accepts_multiple_statuses(client, seeded):
    first = create_proposal(client)
    second = create_proposal(client)
    reach_state(client, second["id"], "submitted")
    response = client.get(
        "/api/sop-proposals",
        params={"status": "draft,submitted"},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert first["id"] in {item["id"] for item in response.json()["items"]}


def test_list_paginates_newest_first(client, seeded):
    created = [create_proposal(client) for _ in range(5)]
    page1 = client.get(
        "/api/sop-proposals", params={"page": 1, "page_size": 2}, headers=headers(SUBMITTER)
    ).json()
    page3 = client.get(
        "/api/sop-proposals", params={"page": 3, "page_size": 2}, headers=headers(SUBMITTER)
    ).json()
    assert page1["total"] == 5
    assert page1["pages"] == 3
    assert len(page1["items"]) == 2
    assert len(page3["items"]) == 1
    assert page1["items"][0]["id"] == created[-1]["id"]
    assert {item["id"] for item in page1["items"]}.isdisjoint(
        {item["id"] for item in page3["items"]}
    )


@pytest.mark.parametrize(
    "params,code",
    [
        ({"status": "archived"}, "invalid_status_filter"),
        ({"priority": "blocker"}, "invalid_priority_filter"),
        ({"page": 0}, "invalid_page"),
        ({"page_size": 0}, "invalid_page_size"),
        ({"page_size": 101}, "invalid_page_size"),
    ],
)
def test_list_rejects_bad_filters(client, seeded, params, code):
    response = client.get("/api/sop-proposals", params=params, headers=headers(SUBMITTER))
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code


def test_get_unknown_proposal_returns_404(client, seeded):
    response = client.get(
        "/api/sop-proposals/00000000-0000-4000-8000-000000000999",
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


def test_soft_deleted_proposal_is_hidden(client, seeded, owner_session):
    created = create_proposal(client)
    owner_session.execute(
        text("UPDATE sop_improvement_proposal SET deleted_at = now() WHERE id = :id"),
        {"id": created["id"]},
    )
    owner_session.commit()

    assert (
        client.get(f"/api/sop-proposals/{created['id']}", headers=headers(SUBMITTER)).status_code
        == 404
    )
    listed = client.get("/api/sop-proposals", headers=headers(SUBMITTER)).json()
    assert listed["total"] == 0


def test_unknown_action_returns_422(client, seeded):
    created = create_proposal(client)
    response = transition(client, created["id"], "approve")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "unknown_action"
    assert "accept" in detail["details"]["allowed_actions"]
    # the accepted vocabulary is the eight canonical actions plus the alias
    assert "needs_revision" in detail["details"]["allowed_actions"]
    assert "request_revision" in detail["details"]["allowed_actions"]
    assert detail["details"]["action_aliases"] == {"request_revision": "needs_revision"}


def test_openapi_documents_needs_revision_and_alias(client):
    """The OpenAPI schema advertises the order's action name and the alias.

    Pydantic keeps ``action`` as a plain string (unknown tokens are answered by
    the service with 422 ``unknown_action``, not by the framework), so the
    enum/alias hints are attached as schema extras and must stay in sync with
    the state machine's accepted vocabulary.
    """
    spec = client.get("/openapi.json").json()
    action_schema = spec["components"]["schemas"]["TransitionRequest"]["properties"]["action"]
    assert set(action_schema["enum"]) == set(state_machine.ACCEPTED_ACTIONS)
    assert set(action_schema["enum"]) == set(ACTION_TOKENS)
    assert "needs_revision" in action_schema["enum"]
    assert "request_revision" in action_schema["enum"]
    assert action_schema["x-action-aliases"] == {"request_revision": "needs_revision"}
    assert "needs_revision" in action_schema["description"]

    transitions = spec["paths"]["/api/sop-proposals/{proposal_id}/transitions"]["post"]
    assert transitions["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TransitionRequest"
    }
    assert "needs_revision" in spec["info"]["description"]


def test_schedule_requires_target_version(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "accepted")
    response = transition(
        client, created["id"], "schedule", actor=OWNER, roles=OWNER_ROLES
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "target_version_required"
    assert proposal(client, created["id"])["status"] == "accepted"


@pytest.mark.parametrize("version", ["latest", "v1.2.3.4.5", "-1"])
def test_schedule_rejects_malformed_version(client, seeded, version):
    created = create_proposal(client)
    reach_state(client, created["id"], "accepted")
    response = transition(
        client,
        created["id"],
        "schedule",
        actor=OWNER,
        roles=OWNER_ROLES,
        target_version_no=version,
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_target_version"


def test_release_keeps_target_version_after_publish(client, seeded):
    created = create_proposal(client)
    reach_state(client, created["id"], "scheduled")
    released = transition(
        client, created["id"], "release", actor=OWNER, roles=OWNER_ROLES, note="12 版已发布"
    )
    assert released.status_code == 200
    body = released.json()
    assert body["status"] == "released"
    assert body["target_version_no"] == "12"
    assert body["reviewer_id"] == OWNER


def test_events_endpoint_404_for_unknown_proposal(client, seeded):
    response = client.get(
        "/api/sop-proposals/00000000-0000-4000-8000-000000000999/events",
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 404


def test_openapi_contract_exposes_the_four_endpoints(client):
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    assert "post" in paths["/api/sop-proposals"]
    assert "get" in paths["/api/sop-proposals"]
    assert "patch" in paths["/api/sop-proposals/{proposal_id}"]
    assert "post" in paths["/api/sop-proposals/{proposal_id}/transitions"]
    # the frozen S6-SOPR-012 document is inlined in the request body
    body_schema = paths["/api/sop-proposals"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    assert body_schema["required"] == [
        "template_id",
        "title",
        "problem_statement",
        "proposed_change",
        "priority",
    ]
    assert body_schema["additionalProperties"] is False


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}
