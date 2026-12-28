"""GET /me/organization-contacts — Landing Zone contact cards (CO + Org admin)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from ai_trust_authorization import get_current_user
from ai_trust_authorization.constants import ASSESSMENTS_APPROVE, IAM_MANAGE
from ai_trust_logging import get_logger
from app.keycloak import admin_client, current_realm
from app.permission_holders import users_with_permission
from app.schemas import OrganizationContact, OrganizationContactsResponse

router = APIRouter(tags=["organization"])
logger = get_logger(__name__)


async def _fetch_one(
    username: str, permission: str, realm: str
) -> OrganizationContact | None:
    def _fetch() -> dict | None:
        try:
            with admin_client(realm) as kc:
                resp = kc.get("/users", params={"username": username, "exact": "true"})
                resp.raise_for_status()
                users = resp.json()
            return users[0] if users else None
        except Exception:
            logger.warning(
                "organization.contact_fetch_failed",
                extra={"permission": permission, "username": username},
            )
            return None

    u = await asyncio.to_thread(_fetch)
    if not u:
        return None
    return OrganizationContact(
        username=u.get("username", ""),
        firstName=u.get("firstName", ""),
        lastName=u.get("lastName", ""),
        email=u.get("email", ""),
    )


async def _first_contact_with_permission(
    permission: str, realm: str
) -> OrganizationContact | None:
    """Return the alphabetically-first Keycloak-valid holder of `permission`.

    Resolved by permission, not role name (#387), so a custom role holding it
    counts. All holders are looked up in parallel so stale OpenFGA tuples (users
    deleted from Keycloak but not from OpenFGA) don't cause O(N) sequential latency.
    """
    usernames = sorted(await users_with_permission(permission))
    results = await asyncio.gather(
        *[_fetch_one(u, permission, realm) for u in usernames]
    )
    return next((r for r in results if r), None)


@router.get("/me/organization-contacts", response_model=OrganizationContactsResponse)
async def my_organization_contacts(
    _user: str = Depends(get_current_user),
) -> OrganizationContactsResponse:
    realm = current_realm()
    co, admin = await asyncio.gather(
        # The reviewer contact: whoever may approve assessments (same gate as the
        # overview CO landing); the admin contact: whoever manages IAM.
        _first_contact_with_permission(ASSESSMENTS_APPROVE, realm),
        _first_contact_with_permission(IAM_MANAGE, realm),
    )
    return OrganizationContactsResponse(
        compliance_officer=co,
        organization_admin=admin,
    )
