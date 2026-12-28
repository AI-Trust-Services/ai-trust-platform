"""E2E tests for the permission-based user lookups (#387):
GET /v1/users/by-permission and GET /v1/users/directory.

OpenFGA is stubbed with the provisioned model (built-in roles as role#member
grants, see conftest) plus a custom role where a test needs one.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from tests.e2e.conftest import _make_kc_response


def _kc(username: str) -> dict:
    return {"username": username, "firstName": username.title(), "lastName": "X"}


def _mock_kc(mock_ctx, get):
    kc = MagicMock()
    mock_ctx.return_value.__enter__ = MagicMock(return_value=kc)
    mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
    kc.get.side_effect = get
    return kc


_CUSTOM_REVIEWER = "role:reviewer#member"


async def _subjects_with_custom_reviewer(relation: str, obj: str) -> list[str]:
    """Built-in CO plus a custom 'reviewer' role both grant systems:approve."""
    if relation == "can_approve_systems":
        return ["role:ai_compliance_officer#member", _CUSTOM_REVIEWER]
    if relation == "can_read_systems":
        return ["role:ai_engineer#member", "role:reviewer#member"]
    if relation == "can_write_systems":
        return ["role:ai_engineer#member", "role:reviewer#member"]
    if relation == "can_manage_iam":
        return ["role:platform_administrator#member"]
    return []


async def _members(role_obj: str) -> list[str]:
    return {
        "role:ai_compliance_officer": ["user:carol"],
        "role:reviewer": ["user:rita"],
        "role:ai_engineer": ["user:eve"],
        "role:platform_administrator": ["user:carol"],
    }.get(role_obj, [])


async def test_by_permission_includes_custom_role_holders(client: httpx.AsyncClient):
    with (
        patch(
            "ai_trust_authorization.openfga_client.read_permission_subjects",
            new=AsyncMock(side_effect=_subjects_with_custom_reviewer),
        ),
        patch(
            "ai_trust_authorization.openfga_client.read_role_members",
            new=AsyncMock(side_effect=_members),
        ),
        patch("app.routers.users.admin_client") as mock_ctx,
    ):
        _mock_kc(
            mock_ctx,
            lambda path, params=None: _make_kc_response(200, [_kc(params["username"])]),
        )
        r = await client.get("/v1/users/by-permission?permission=systems:approve")

    assert r.status_code == 200
    assert [u["username"] for u in r.json()] == ["carol", "rita"]
    assert r.json()[0] == {"username": "carol", "firstName": "Carol", "lastName": "X"}


async def test_by_permission_skips_users_missing_in_keycloak(
    client: httpx.AsyncClient,
):
    with (
        patch(
            "ai_trust_authorization.openfga_client.read_permission_subjects",
            new=AsyncMock(side_effect=_subjects_with_custom_reviewer),
        ),
        patch(
            "ai_trust_authorization.openfga_client.read_role_members",
            new=AsyncMock(side_effect=_members),
        ),
        patch("app.routers.users.admin_client") as mock_ctx,
    ):
        _mock_kc(
            mock_ctx,
            lambda path, params=None: _make_kc_response(
                200, [] if params["username"] == "carol" else [_kc(params["username"])]
            ),
        )
        r = await client.get("/v1/users/by-permission?permission=systems:approve")

    assert r.status_code == 200
    assert [u["username"] for u in r.json()] == ["rita"]


async def test_by_permission_rejects_unknown_permission(client: httpx.AsyncClient):
    r = await client.get("/v1/users/by-permission?permission=systems:fly")
    assert r.status_code == 422


async def test_directory_lists_all_users_with_their_permissions(
    client: httpx.AsyncClient,
):
    """Custom-role users and role-less users are included (the old per-built-in-
    role loop dropped both); service accounts are not."""
    kc_users = [
        _kc("carol"),
        _kc("rita"),
        _kc("eve"),
        _kc("newbie"),  # invited, no role yet
        _kc("service-account-users-backend"),
    ]
    with (
        patch(
            "ai_trust_authorization.openfga_client.read_permission_subjects",
            new=AsyncMock(side_effect=_subjects_with_custom_reviewer),
        ),
        patch(
            "ai_trust_authorization.openfga_client.read_role_members",
            new=AsyncMock(side_effect=_members),
        ),
        patch("app.routers.users.admin_client") as mock_ctx,
    ):
        _mock_kc(mock_ctx, lambda path, params=None: _make_kc_response(200, kc_users))
        r = await client.get("/v1/users/directory")

    assert r.status_code == 200
    by_name = {u["username"]: u for u in r.json()}
    assert set(by_name) == {"carol", "rita", "eve", "newbie"}
    assert by_name["carol"]["permissions"] == ["systems:approve"]
    # Only picker-relevant permissions (write, approve), in that order —
    # systems:read / iam:manage are never exposed.
    assert by_name["rita"]["permissions"] == ["systems:write", "systems:approve"]
    assert by_name["eve"]["permissions"] == ["systems:write"]
    assert by_name["newbie"]["permissions"] == []
    assert by_name["rita"]["firstName"] == "Rita"


async def test_directory_pages_through_keycloak(client: httpx.AsyncClient):
    from app.routers import users as users_router

    pages = {
        0: [_kc(f"u{i}") for i in range(users_router._DIRECTORY_PAGE)],
        users_router._DIRECTORY_PAGE: [_kc("last")],
    }
    with patch("app.routers.users.admin_client") as mock_ctx:
        kc = _mock_kc(
            mock_ctx,
            lambda path, params=None: _make_kc_response(200, pages[params["first"]]),
        )
        r = await client.get("/v1/users/directory")

    assert r.status_code == 200
    assert len(r.json()) == users_router._DIRECTORY_PAGE + 1
    assert kc.get.call_count == 2


async def test_internal_by_permission_returns_usernames_without_identity(
    client: httpx.AsyncClient,
):
    """Service-to-service route for the registry's contributor check: no caller
    identity needed, returns bare sorted usernames incl. custom-role holders."""
    with (
        patch(
            "ai_trust_authorization.openfga_client.read_permission_subjects",
            new=AsyncMock(side_effect=_subjects_with_custom_reviewer),
        ),
        patch(
            "ai_trust_authorization.openfga_client.read_role_members",
            new=AsyncMock(side_effect=_members),
        ),
    ):
        r = await client.get("/internal/users/by-permission?permission=systems:approve")

    assert r.status_code == 200
    assert r.json() == ["carol", "rita"]


async def test_internal_by_permission_rejects_unknown_permission(
    client: httpx.AsyncClient,
):
    r = await client.get("/internal/users/by-permission?permission=systems:fly")
    assert r.status_code == 422
