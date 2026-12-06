#!/usr/bin/env python
"""Drive a *running* server through the whole review cycle and record it.

Usage::

    uvicorn app.main:app --host 127.0.0.1 --port 8099
    python scripts/live_demo.py http://127.0.0.1:8099

Writes ``evidence/live-run.txt`` with real HTTP status codes and response
bodies.  The script also seeds the SOP-owner scope over ``SOP_ADMIN_DSN``
(that row normally comes from S2-IAM) so the demo can exercise 403 and 200.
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
TEMPLATE_ID = "33333333-3333-4333-8333-333333333333"
SUBMITTER = "aaaaaaaa-0000-4000-8000-000000000001"
OWNER = "bbbbbbbb-0000-4000-8000-000000000002"
STRANGER = "cccccccc-0000-4000-8000-000000000003"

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

    def call(self, method: str, path: str, *, actor: str, roles: str, body=None, expect=200) -> dict:
        response = self.client.request(
            method, path, headers=headers(actor, roles), json=body
        )
        marker = "OK " if response.status_code == expect else "FAIL"
        if response.status_code != expect:
            self.failures += 1
        self.lines.append(f"{marker} {method} {path} -> {response.status_code} (expected {expect})")
        pretty = json.dumps(response.json(), ensure_ascii=False, indent=2)
        self.lines.append(pretty[:4000])
        self.lines.append("")
        return response.json()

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


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
    seed_scope()
    rec = Recorder(base)

    rec.lines.append("SOP improvement proposal register (S6-SOPR-013) -- live HTTP run")
    rec.lines.append(f"collected: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    rec.lines.append(f"base url:  {rec.base}")
    rec.lines.append("-" * 78)
    rec.lines.append("")

    rec.call("GET", "/healthz", actor=SUBMITTER, roles="member")

    created = rec.call(
        "POST", "/api/sop-proposals", actor=SUBMITTER, roles="member", body=DOCUMENT, expect=201
    )
    proposal_id = created["id"]

    rec.call(
        "PATCH",
        f"/api/sop-proposals/{proposal_id}",
        actor=SUBMITTER,
        roles="member",
        body={"priority": "urgent", "title": "签到台排队超过 15 分钟时的双队列分流"},
    )

    rec.note("-- non-owner tries to accept before review started (expect 403)")
    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=STRANGER,
        roles="member",
        body={"action": "accept"},
        expect=403,
    )

    rec.note("-- draft cannot be accepted even by the owner (expect 409)")
    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=OWNER,
        roles="member,sop_owner",
        body={"action": "accept"},
        expect=409,
    )

    for action, actor, roles in (
        ("submit", SUBMITTER, "member"),
        ("start_review", OWNER, "member,sop_owner"),
    ):
        rec.call(
            "POST",
            f"/api/sop-proposals/{proposal_id}/transitions",
            actor=actor,
            roles=roles,
            body={"action": action, "note": f"live demo: {action}"},
        )

    rec.note("-- a plain member cannot accept (expect 403)")
    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=STRANGER,
        roles="member",
        body={"action": "accept"},
        expect=403,
    )

    rec.note("-- the SOP owner of the template accepts")
    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=OWNER,
        roles="member,sop_owner",
        body={"action": "accept", "note": "同意，纳入 12 版"},
    )

    rec.note("-- schedule without a target version (expect 422)")
    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=OWNER,
        roles="member,sop_owner",
        body={"action": "schedule"},
        expect=422,
    )

    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=OWNER,
        roles="member,sop_owner",
        body={"action": "schedule", "target_version_no": "12"},
    )
    rec.call(
        "POST",
        f"/api/sop-proposals/{proposal_id}/transitions",
        actor=OWNER,
        roles="member,sop_owner",
        body={"action": "release", "note": "12 版已发布"},
    )

    rec.call("GET", f"/api/sop-proposals/{proposal_id}/events", actor=SUBMITTER, roles="member")
    rec.call(
        "GET",
        f"/api/sop-proposals?status=released&priority=urgent&page=1&page_size=5",
        actor=SUBMITTER,
        roles="member",
    )
    rec.call("GET", "/api/sop-proposals/meta", actor=SUBMITTER, roles="member")

    EVIDENCE.mkdir(exist_ok=True)
    path = EVIDENCE / "live-run.txt"
    path.write_text("\n".join(rec.lines) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {path} ({'all calls as expected' if rec.failures == 0 else f'{rec.failures} unexpected status'})")
    return 0 if rec.failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
