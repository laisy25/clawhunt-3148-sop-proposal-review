"""Test helpers: fixed fictional actors, a valid document and the walk helpers."""

from __future__ import annotations

from typing import Any
from uuid import UUID

ORG_ID = "11111111-1111-4111-8111-111111111111"
SITE_ID = "22222222-2222-4222-8222-222222222222"
OTHER_SITE_ID = "22222222-2222-4222-8222-222222222299"
TEMPLATE_ID = "33333333-3333-4333-8333-333333333331"
OTHER_TEMPLATE_ID = "44444444-4444-4444-8444-444444444442"

SUBMITTER = "aaaaaaaa-0000-4000-8000-000000000001"
OWNER = "bbbbbbbb-0000-4000-8000-000000000002"
STRANGER = "cccccccc-0000-4000-8000-000000000003"
OTHER_OWNER = "dddddddd-0000-4000-8000-000000000004"

SUBMITTER_ROLES = "member"
OWNER_ROLES = "member,sop_owner"


def headers(
    actor: str,
    roles: str = SUBMITTER_ROLES,
    *,
    org_id: str = ORG_ID,
    site_id: str = SITE_ID,
) -> dict[str, str]:
    return {
        "X-Actor-Id": actor,
        "X-Actor-Roles": roles,
        "X-Org-Id": org_id,
        "X-Site-Id": site_id,
    }


def document(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "template_id": TEMPLATE_ID,
        "title": "签到台排队超过 15 分钟时的分流步骤",
        "problem_statement": "周五下午签到台单队列排队超过 15 分钟，会员在门口滞留。",
        "proposed_change": "把签到拆成预登记与现场两条队列，现场队列超过 8 人时开第二条。",
        "expected_impact": "高峰期平均等待从 15 分钟降到 6 分钟。",
        "priority": "high",
        "affected_step_no": 3,
        "tags": ["签到", "排队"],
        "evidence_links": ["https://example.invalid/evidence/queue-2026-11"],
    }
    payload.update(overrides)
    return payload


def create_proposal(
    client,
    *,
    actor: str = SUBMITTER,
    roles: str = SUBMITTER_ROLES,
    payload: dict[str, Any] | None = None,
    site_id: str = SITE_ID,
) -> dict[str, Any]:
    response = client.post(
        "/api/sop-proposals",
        json=payload or document(),
        headers=headers(actor, roles, site_id=site_id),
    )
    assert response.status_code == 201, response.text
    return response.json()


def transition(
    client,
    proposal_id: str,
    action: str,
    *,
    actor: str = SUBMITTER,
    roles: str = SUBMITTER_ROLES,
    note: str | None = None,
    target_version_no: str | None = None,
):
    body: dict[str, Any] = {"action": action}
    if note is not None:
        body["note"] = note
    if target_version_no is not None:
        body["target_version_no"] = target_version_no
    return client.post(
        f"/api/sop-proposals/{proposal_id}/transitions",
        json=body,
        headers=headers(actor, roles),
    )


def events(client, proposal_id: str, *, actor: str = SUBMITTER) -> list[dict[str, Any]]:
    response = client.get(
        f"/api/sop-proposals/{proposal_id}/events", headers=headers(actor)
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


def proposal(client, proposal_id: str, *, actor: str = SUBMITTER) -> dict[str, Any]:
    response = client.get(f"/api/sop-proposals/{proposal_id}", headers=headers(actor))
    assert response.status_code == 200, response.text
    return response.json()


#: Path from ``draft`` to every reachable status, as (action, actor, roles, extra).
_STEPS: dict[str, list[tuple[str, str, str, dict[str, Any]]]] = {
    "draft": [],
    "submitted": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
    ],
    "in_review": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
        ("start_review", OWNER, OWNER_ROLES, {}),
    ],
    "needs_revision": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
        ("start_review", OWNER, OWNER_ROLES, {}),
        ("request_revision", OWNER, OWNER_ROLES, {"note": "再补一份排队数据"}),
    ],
    "accepted": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
        ("start_review", OWNER, OWNER_ROLES, {}),
        ("accept", OWNER, OWNER_ROLES, {"note": "同意，纳入下个版本"}),
    ],
    "rejected": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
        ("start_review", OWNER, OWNER_ROLES, {}),
        ("reject", OWNER, OWNER_ROLES, {"note": "与现行 SOP 冲突"}),
    ],
    "scheduled": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
        ("start_review", OWNER, OWNER_ROLES, {}),
        ("accept", OWNER, OWNER_ROLES, {}),
        ("schedule", OWNER, OWNER_ROLES, {"target_version_no": "12"}),
    ],
    "released": [
        ("submit", SUBMITTER, SUBMITTER_ROLES, {}),
        ("start_review", OWNER, OWNER_ROLES, {}),
        ("accept", OWNER, OWNER_ROLES, {}),
        ("schedule", OWNER, OWNER_ROLES, {"target_version_no": "12"}),
        ("release", OWNER, OWNER_ROLES, {"note": "版本 12 已发布"}),
    ],
    "withdrawn": [
        ("withdraw", SUBMITTER, SUBMITTER_ROLES, {}),
    ],
}


def reach_state(client, proposal_id: str, state: str) -> dict[str, Any]:
    """Walk a proposal to ``state`` through legal transitions only."""
    for action, actor, roles, extra in _STEPS[state]:
        response = transition(
            client, proposal_id, action, actor=actor, roles=roles, **extra
        )
        assert response.status_code == 200, f"{action} failed: {response.text}"
    return proposal(client, proposal_id)


def as_uuid(value: str) -> UUID:
    return UUID(value)
