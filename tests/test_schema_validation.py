"""JSON Schema validation on create and patch (failures are 422).

The business document is validated by ``jsonschema`` against the frozen
S6-SOPR-012 contract, so the rules live in one file that the front-end can load
too.  PATCH is validated after merging onto the stored document.
"""

from __future__ import annotations

import pytest

from tests.helpers import (
    OWNER,
    OWNER_ROLES,
    SUBMITTER,
    TEMPLATE_ID,
    create_proposal,
    document,
    events,
    headers,
    proposal,
    reach_state,
    transition,
)

CREATE_URL = "/api/sop-proposals"


def _post(client, payload):
    return client.post(CREATE_URL, json=payload, headers=headers(SUBMITTER))


def _errors(response) -> list[dict]:
    detail = response.json()["detail"]
    assert detail["code"] == "schema_validation_failed"
    return detail["details"]["errors"]


def test_missing_required_field_is_422(client, seeded):
    payload = document()
    payload.pop("title")
    response = _post(client, payload)
    assert response.status_code == 422, response.text
    errors = _errors(response)
    assert any("title" in error["message"] for error in errors)


def test_unknown_property_is_422(client, seeded):
    response = _post(client, document(secret_field="should not pass"))
    assert response.status_code == 422
    assert any("Additional properties" in error["message"] for error in _errors(response))


def test_priority_enum_is_enforced(client, seeded):
    response = _post(client, document(priority="critical"))
    assert response.status_code == 422
    assert any(error["validator"] == "enum" for error in _errors(response))


def test_title_length_is_enforced(client, seeded):
    response = _post(client, document(title="短"))
    assert response.status_code == 422
    assert any(error["pointer"] == "/title" for error in _errors(response))


def test_duplicate_tags_are_rejected(client, seeded):
    response = _post(client, document(tags=["签到", "签到"]))
    assert response.status_code == 422
    assert any(error["validator"] == "uniqueItems" for error in _errors(response))


def test_evidence_link_must_be_a_uri(client, seeded):
    response = _post(client, document(evidence_links=["not a url"]))
    assert response.status_code == 422
    assert any(error["pointer"] == "/evidence_links/0" for error in _errors(response))


def test_template_id_must_be_a_uuid(client, seeded):
    response = _post(client, document(template_id="template-12"))
    assert response.status_code == 422
    errors = _errors(response)
    assert any(error["pointer"] == "/template_id" for error in errors)


def test_patch_rejects_fields_owned_by_the_review_flow(client, seeded):
    created = create_proposal(client)
    response = client.patch(
        f"{CREATE_URL}/{created['id']}",
        json={"status": "accepted", "reviewer_id": OWNER},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "immutable_field"
    assert detail["details"]["fields"] == ["reviewer_id", "status"]
    assert proposal(client, created["id"])["status"] == "draft"


def test_patch_rejects_unknown_field(client, seeded):
    created = create_proposal(client)
    response = client.patch(
        f"{CREATE_URL}/{created['id']}",
        json={"colour": "red"},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_field"


def test_patch_cannot_produce_an_invalid_document(client, seeded):
    created = create_proposal(client)
    response = client.patch(
        f"{CREATE_URL}/{created['id']}",
        json={"title": ""},
        headers=headers(SUBMITTER),
    )
    assert response.status_code == 422
    assert any(error["pointer"] == "/title" for error in _errors(response))
    assert proposal(client, created["id"])["title"] == created["title"]


def test_patch_rejects_empty_body(client, seeded):
    created = create_proposal(client)
    response = client.patch(
        f"{CREATE_URL}/{created['id']}", json={}, headers=headers(SUBMITTER)
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "empty_patch"


def test_minimal_document_is_accepted(client, seeded):
    payload = {
        "template_id": TEMPLATE_ID,
        "title": "会员证补办流程缺少挂失步骤",
        "problem_statement": "会员挂失后仍能用旧卡进出，存在安全缺口。",
        "proposed_change": "在补办流程第 2 步前插入挂失登记与旧卡失效。",
        "priority": "medium",
    }
    response = _post(client, payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["affected_step_no"] is None
    assert body["expected_impact"] is None
    assert body["tags"] == []
    assert body["evidence_links"] == []


def test_request_body_must_be_an_object(client, seeded):
    response = client.post(CREATE_URL, json=["not", "an", "object"], headers=headers(SUBMITTER))
    assert response.status_code == 422
    # rejected before any row is written
    listed = client.get(CREATE_URL, headers=headers(SUBMITTER)).json()
    assert listed["total"] == 0


def test_transition_note_is_bounded(client, seeded):
    created = create_proposal(client)
    too_long = "x" * 2001
    response = transition(client, created["id"], "submit", note=too_long)
    assert response.status_code == 422
    assert len(events(client, created["id"])) == 1
