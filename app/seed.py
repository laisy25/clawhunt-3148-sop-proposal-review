"""Seed helpers (idempotent).

Only used by the scripts and the test suite: the ownership scope normally comes
from S2-IAM once it is wired in.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import SopTemplateOwner


def seed_template_owner(
    session: Session, *, org_id: UUID, template_id: UUID, actor_id: UUID
) -> SopTemplateOwner:
    stmt = (
        select(SopTemplateOwner)
        .where(SopTemplateOwner.org_id == org_id)
        .where(SopTemplateOwner.template_id == template_id)
        .where(SopTemplateOwner.actor_id == actor_id)
    )
    existing = session.execute(stmt).scalar_one_or_none()
    if existing is not None:
        return existing
    owner = SopTemplateOwner(org_id=org_id, template_id=template_id, actor_id=actor_id)
    session.add(owner)
    session.commit()
    return owner
