"""S2-IAM seam.

Until the identity ticket ships, the caller is described by request headers:

    X-Actor-Id:   UUID of the acting user (required -- 401 when missing)
    X-Actor-Roles: comma separated roles, e.g. "member,sop_owner"
    X-Org-Id / X-Site-Id: optional, fall back to SOP_DEFAULT_ORG_ID/SITE_ID

The *ownership* of a template is **not** taken from a header: it is looked up in
``sop_template_owner`` so a header cannot widen its own review scope.  Wiring the
real IAM means replacing :func:`resolve_principal` with an IAM client call that
returns the same :class:`Principal`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from fastapi import Request

from .config import DEFAULT_ORG_ID, DEFAULT_SITE_ID
from .errors import Unauthorized

SOP_OWNER_ROLES = frozenset({"sop_owner", "sop_admin"})


@dataclass(frozen=True)
class Principal:
    actor_id: UUID
    roles: frozenset[str] = field(default_factory=frozenset)
    org_id: UUID = UUID(DEFAULT_ORG_ID)
    site_id: UUID = UUID(DEFAULT_SITE_ID)

    def has_any_role(self, roles: frozenset[str]) -> bool:
        return bool(self.roles & roles)

    @property
    def is_sop_owner(self) -> bool:
        return self.has_any_role(SOP_OWNER_ROLES)


def _parse_uuid(value: str, *, header: str) -> UUID:
    try:
        return UUID(value.strip())
    except (AttributeError, TypeError, ValueError):
        raise Unauthorized(
            f"{header} must be a UUID, got {value!r}", code="invalid_actor"
        ) from None


def _header(request: Request, name: str) -> str | None:
    raw = request.headers.get(name)
    if raw is None:
        return None
    raw = raw.strip()
    return raw or None


def resolve_principal(request: Request) -> Principal:
    actor_raw = _header(request, "X-Actor-Id")
    if not actor_raw:
        raise Unauthorized(
            "X-Actor-Id is required (S2-IAM stub in front of the workbench)"
        )
    actor_id = _parse_uuid(actor_raw, header="X-Actor-Id")

    roles_raw = _header(request, "X-Actor-Roles") or "member"
    roles = frozenset(part.strip() for part in roles_raw.split(",") if part.strip())

    org_raw = _header(request, "X-Org-Id") or DEFAULT_ORG_ID
    site_raw = _header(request, "X-Site-Id") or DEFAULT_SITE_ID
    return Principal(
        actor_id=actor_id,
        roles=roles,
        org_id=_parse_uuid(org_raw, header="X-Org-Id"),
        site_id=_parse_uuid(site_raw, header="X-Site-Id"),
    )


async def get_principal(request: Request) -> Principal:
    """FastAPI dependency."""
    return resolve_principal(request)
