#!/usr/bin/env python
"""Record the ``needs_revision`` sample requests and responses (rework round 1).

Runs against a *live* uvicorn process and the real PostgreSQL database::

    uvicorn app.main:app --host 127.0.0.1 --port 8099
    python scripts/needs_revision_receipt.py http://127.0.0.1:8099

Writes ``evidence/needs-revision-receipt.txt``.  Every entry shows the request
body (plus the actor headers) and the raw response body, so the receipt can be
compared against the order wording:

1. the order's action name ``needs_revision`` (SOP owner, ``in_review``):
   ``200``, status -> ``needs_revision``, ``reviewer_id`` / ``decision_note``
   set, audit row ``in_review -> needs_revision`` with action ``needs_revision``;
2. the compatibility alias ``request_revision``: same ``200`` and same edge,
   audit row records the canonical ``needs_revision``;
3. non-owners sending ``needs_revision``: ``403`` for a plain member and for a
   SOP owner scoped to another template;
4. ``needs_revision`` from states that do not allow it (``draft``,
   ``accepted``, ``needs_revision`` itself) and the alias from ``accepted``:
   ``409`` with nothing moved and nothing audited.

The script seeds the SOP-owner scope over ``SOP_ADMIN_DSN`` (that row normally
comes from S2-IAM), like ``scripts/live_demo.py`` does.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import create_engine, text

REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "evidence"

ORG_ID = "11111111-1111-4111-8111-111111111111"
SITE_ID = "22222222-2222-4222-8222-222222222222"
TEMPLATE_ID = "33333333-3333-4333-8333-333333333331"
SUBMITTER = "aaaaaaaa-0000-4000-8000-000000000001"
OWNER = "bbbbbbbb-0000-4000-8000-000000000002"
STRANGER = "cccccccc-0000-4000-8000-000000000003"
OTHER_OWNER = "dddddddd-0000-4000-8000-000000000004"

OWNER_ROLES = "member,sop_owner"
MEMBER_ROLES = "member"

DOCUMENT = {
    "template_id": TEMPLATE_ID,
    "title": "签到台排队超过 15 分钟时的分流步骤",
    "problem_statement": "周五下午签到台单队列排队超过 15 分钟，会员在门口滞留。",
    "proposed_change": "把签到拆成预登记与现场两条队列，现场队列超过 8 人时开第二条。",
    "priority": "high",
    "affected_step_no": 3,
    "tags": ["签到", "排队"],
}


def headers(actor: str, roles: str) -> dict[str, str]:
    return {
        "X-Actor-Id": actor,
        "X-Actor-Roles": roles,
        "X-Org-Id": ORG_ID,
        "X-Site-Id": SITE_ID,
    }


class Recorder:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.client = httpx.Client(base_url=self.base, timeout=10.0, trust_env=False)
        self.lines: list[str] = []
        self.failures = 0

    def call(
        self,
        label: str,
        method: str,
        path: str,
        *,
        actor: str,
        roles: str,
        body: dict | None = None,
        expect: int = 200,
    ) -> dict:
        response = self.client.request(
            method, path, headers=headers(actor, roles), json=body
        )
        ok = response.status_code == expect
        if not ok:
            self.failures += 1
        marker = "OK  " if ok else "FAIL"
        self.lines.append(f"-- {label}")
        self.lines.append(
            f"{marker} {method} {path} -> {response.status_code} (expected {expect})"
        )
        self.lines.append(f"   X-Actor-Id: {actor}   X-Actor-Roles: {roles}")
        if body is not None:
            self.lines.append("   request : " + json.dumps(body, ensure_ascii=False))
        self.lines.append("   response:")
        self.lines.extend(
            "     " + line
            for line in json.dumps(response.json(), ensure_ascii=False, indent=2).splitlines()
        )
        self.lines.append("")
        return response.json() if response.content else {}

    def note(self, text: str) -> None:
        self.lines.append(text)
        self.lines.append("")


def seed_scope() -> None:
    admin = os.environ.get("SOP_ADMIN_DSN")
    if not admin:
        raise SystemExit("SOP_ADMIN_DSN is required to seed the owner scope")
    engine = create_engine(admin, future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sop_template_owner (id, org_id, template_id, actor_id) "
                "VALUES (gen_random_uuid(), :org, :template, :actor) "
                "ON CONFLICT (org_id, template_id) DO NOTHING"
            ),
            {"org": UUID(ORG_ID), "template": UUID(TEMPLATE_ID), "actor": UUID(OWNER)},
        )
    engine.dispose()


def last_event(client: httpx.Client, proposal_id: str) -> dict:
    response = client.get(
        f"/api/sop-proposals/{proposal_id}/events", headers=headers(SUBMITTER, MEMBER_ROLES)
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    return items[-1]


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
    seed_scope()
    rec = Recorder(base)

    rec.lines.append("SOP improvement proposal register (S6-SOPR-013) -- needs_revision receipt")
    rec.lines.append(f"collected: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    rec.lines.append(f"base url:  {rec.base}")
    rec.lines.append("server:    uvicorn + PostgreSQL 16 (real HTTP, real database)")
    rec.lines.append("-" * 78)
    rec.lines.append("")

    created = rec.call(
        "setup: create a draft proposal as the submitter",
        "POST",
        "/api/sop-proposals",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
        body=DOCUMENT,
        expect=201,
    )
    pid = created["id"]

    rec.call(
        "setup: submit",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
        body={"action": "submit", "note": "提交评审"},
    )
    rec.call(
        "setup: start review (the template's SOP owner)",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "start_review", "note": "开始评审"},
    )

    # -- 3) permissions: needs_revision is SOP-owner-only -------------------
    rec.note("== 3) non-owner tries needs_revision on an in_review proposal (expect 403)")
    no_role = rec.call(
        "plain member, no sop_owner role",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=STRANGER,
        roles=MEMBER_ROLES,
        body={"action": "needs_revision", "note": "越权退回"},
        expect=403,
    )
    assert no_role["detail"]["code"] == "sop_owner_role_required"

    wrong_scope = rec.call(
        "sop_owner role, but scoped to another template",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OTHER_OWNER,
        roles=OWNER_ROLES,
        body={"action": "needs_revision", "note": "越权退回"},
        expect=403,
    )
    assert wrong_scope["detail"]["code"] == "template_not_owned"

    # -- 1) the order's action name: needs_revision -------------------------
    rec.note("== 1) the order's action name: needs_revision (expect 200)")
    canonical = rec.call(
        "template SOP owner sends the order's action name",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "needs_revision", "note": "补一份排队时长截图"},
    )
    assert canonical["status"] == "needs_revision", canonical
    assert canonical["reviewer_id"] == OWNER
    assert canonical["decision_note"] == "补一份排队时长截图"

    rec.call(
        "audit trail after needs_revision (GET .../events)",
        "GET",
        f"/api/sop-proposals/{pid}/events",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
    )
    event = last_event(rec.client, pid)
    assert (event["from_status"], event["to_status"], event["action"]) == (
        "in_review",
        "needs_revision",
        "needs_revision",
    ), event

    rec.call(
        "the submitter edits the proposal in needs_revision",
        "PATCH",
        f"/api/sop-proposals/{pid}",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
        body={"title": "签到台排队超过 15 分钟时的双队列分流（修订）"},
    )

    # -- 2) the compatibility alias: request_revision -----------------------
    rec.note("== 2) the compatibility alias request_revision (expect 200, same edge)")
    rec.call(
        "setup: resubmit",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
        body={"action": "submit", "note": "已按意见补充"},
    )
    rec.call(
        "setup: start review again",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "start_review", "note": "再次评审"},
    )
    alias = rec.call(
        "SOP owner sends the legacy alias",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "request_revision", "note": "别名同样退回"},
    )
    assert alias["status"] == "needs_revision", alias
    event = last_event(rec.client, pid)
    assert (event["from_status"], event["to_status"], event["action"]) == (
        "in_review",
        "needs_revision",
        "needs_revision",
    ), event

    # -- 4) illegal transitions still 409 -----------------------------------
    rec.note("== 4) illegal transitions still 409 (state and audit unchanged)")
    self_loop = rec.call(
        "needs_revision while already in needs_revision",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "needs_revision", "note": "重复退回"},
        expect=409,
    )
    assert self_loop["detail"]["code"] == "illegal_transition"
    assert self_loop["detail"]["details"]["action"] == "needs_revision"
    assert "needs_revision" not in self_loop["detail"]["details"]["allowed_actions"]

    rec.call(
        "setup: resubmit after the alias",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
        body={"action": "submit", "note": "再次提交"},
    )
    rec.call(
        "setup: start review again",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "start_review", "note": "再次受理"},
    )
    rec.call(
        "setup: accept",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "accept", "note": "同意，纳入 12 版"},
    )
    accepted = rec.call(
        "needs_revision on an accepted proposal",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "needs_revision", "note": "已通过不能再退回"},
        expect=409,
    )
    assert accepted["detail"]["details"]["status"] == "accepted"
    assert accepted["detail"]["details"]["action"] == "needs_revision"

    alias_wrong_state = rec.call(
        "the alias from accepted is normalised and still 409",
        "POST",
        f"/api/sop-proposals/{pid}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "request_revision", "note": "别名也不能越状态"},
        expect=409,
    )
    assert alias_wrong_state["detail"]["details"]["action"] == "needs_revision"
    assert "needs_revision" not in alias_wrong_state["detail"]["details"]["allowed_actions"]

    second = rec.call(
        "setup: a second draft proposal for the draft-state case",
        "POST",
        "/api/sop-proposals",
        actor=SUBMITTER,
        roles=MEMBER_ROLES,
        body=DOCUMENT,
        expect=201,
    )
    draft = rec.call(
        "needs_revision on a draft proposal",
        "POST",
        f"/api/sop-proposals/{second['id']}/transitions",
        actor=OWNER,
        roles=OWNER_ROLES,
        body={"action": "needs_revision", "note": "未受理不能退回"},
        expect=409,
    )
    assert draft["detail"]["details"]["status"] == "draft"
    assert draft["detail"]["details"]["action"] == "needs_revision"

    EVIDENCE.mkdir(exist_ok=True)
    path = EVIDENCE / "needs-revision-receipt.txt"
    path.write_text("\n".join(rec.lines) + "\n", encoding="utf-8", newline="\n")
    print(
        f"wrote {path} "
        f"({'all calls as expected' if rec.failures == 0 else f'{rec.failures} unexpected status'})"
    )
    return 0 if rec.failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
