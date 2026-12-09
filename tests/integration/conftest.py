"""
Integration test infrastructure.

Tests run against a live platform (kind, ai-trust-test, or ai-trust-main).
Services are reached via kubectl port-forward — run `make forward-ports` in k8s/
before executing tests locally, or let `make test-int` handle it automatically.

Auth: X-Forwarded-Preferred-Username header set directly (bypasses oauth2-proxy).

Users:
- ADMIN_USER (platform_administrator) — has iam:manage only; used for role assignment.
- TEST_USER (business_owner) — created once per session; has systems:read/write/approve,
  assessments:read/write, evidence:read/write/approve, alerts:read.
  All write operations use TEST_USER. business_owner is chosen because it is the only
  built-in role that covers both systems:write (to register systems) and evidence:approve
  (to test the evidence→compliance cascade).
"""

from __future__ import annotations

import asyncio
import os

import httpx
import pytest
import pytest_asyncio

REGISTRY_URL = os.getenv("REGISTRY_URL", "http://localhost:8001")
COMPLIANCE_URL = os.getenv("COMPLIANCE_URL", "http://localhost:8007")
USERS_URL = os.getenv("USERS_URL", "http://localhost:8008")
AUDIT_URL = os.getenv("AUDIT_URL", "http://localhost:8009")
ADMIN_URL = os.getenv("ADMIN_URL", "http://localhost:8010")
# [MVP-off] monitoring + alerts are GenAI-observability services, disabled for the MVP.
# ALERTS_URL = os.getenv("ALERTS_URL", "http://localhost:8005")
# MONITORING_URL = os.getenv("MONITORING_URL", "http://localhost:8003")

ADMIN_USER = os.getenv("APP_ADMIN_USERNAME") or "admin"

# Test user with business_owner role — created once per session.
# business_owner has: systems:read/write/approve, assessments:read/write,
# evidence:read/write/approve, alerts:read.
# This role is used because it is the only built-in role that has BOTH
# systems:write (to register systems) and evidence:approve (to test cascades).
TEST_USER = "it-business-owner"
TEST_USER_PASSWORD = "IntegrationTest1!"
TEST_USER_EMAIL = "it-business-owner@integration-tests.example.com"

ADMIN_HEADERS = {"x-forwarded-preferred-username": ADMIN_USER}
TEST_USER_HEADERS = {"x-forwarded-preferred-username": TEST_USER}

# Track systems created during the session for cleanup.
_created_system_ids: list[str] = []
# Track Keycloak user IDs created during the session for cleanup.
_created_user_ids: list[str] = []


def _headers(username: str) -> dict[str, str]:
    return {"x-forwarded-preferred-username": username}


@pytest_asyncio.fixture
async def registry():
    async with httpx.AsyncClient(base_url=REGISTRY_URL, timeout=15) as c:
        yield c


@pytest_asyncio.fixture
async def compliance():
    async with httpx.AsyncClient(base_url=COMPLIANCE_URL, timeout=15) as c:
        yield c


@pytest_asyncio.fixture
async def users():
    async with httpx.AsyncClient(base_url=USERS_URL, timeout=15) as c:
        yield c


@pytest_asyncio.fixture
async def admin():
    async with httpx.AsyncClient(base_url=ADMIN_URL, timeout=15) as c:
        yield c


# ---------------------------------------------------------------------------
# Session-scoped test user setup and teardown
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def ensure_test_user():
    """Create TEST_USER in Keycloak with business_owner role once per session.

    Idempotent — if the user already exists (409) we skip creation and proceed
    to role assignment. Role assignment is always re-applied to handle the case
    where a previous run left the user with a different role.

    After all tests finish, deletes every AI system created during the session
    (cascades to assessments, obligations, requirements, evidence).
    """
    asyncio.run(_setup_test_user())
    yield
    asyncio.run(_cleanup_test_data())


async def _setup_test_user() -> None:
    async with httpx.AsyncClient(base_url=USERS_URL, timeout=15) as client:
        # Create user (idempotent — 409 means already exists)
        r = await client.post(
            "/v1/users",
            json={
                "username": TEST_USER,
                "email": TEST_USER_EMAIL,
                "firstName": "Integration",
                "lastName": "Test",
                "temporaryPassword": TEST_USER_PASSWORD,
            },
            headers=ADMIN_HEADERS,
        )
        assert r.status_code in (201, 409), f"Failed to create test user: {r.text}"

        # Fetch the user's Keycloak ID
        search_r = await client.get(
            "/v1/users", params={"search": TEST_USER}, headers=ADMIN_HEADERS
        )
        assert search_r.status_code == 200, search_r.text
        users_list = search_r.json().get("users", search_r.json())
        user = next((u for u in users_list if u.get("username") == TEST_USER), None)
        assert user is not None, (
            f"Could not find test user '{TEST_USER}' after creation"
        )
        user_id = user["id"]
        _created_user_ids.append(user_id)

        # Assign business_owner role
        role_r = await client.post(
            f"/v1/users/{user_id}/roles/business_owner",
            headers=ADMIN_HEADERS,
        )
        assert role_r.status_code in (
            200,
            201,
            204,
        ), f"Failed to assign role: {role_r.text}"


async def _cleanup_test_data() -> None:
    """Delete all AI systems and Keycloak users created during the test session."""
    if _created_system_ids:
        async with httpx.AsyncClient(base_url=REGISTRY_URL, timeout=15) as client:
            for system_id in _created_system_ids:
                r = await client.delete(
                    f"/v1/systems/{system_id}", headers=TEST_USER_HEADERS
                )
                if r.status_code not in (200, 204, 404):
                    print(
                        f"Warning: cleanup of system {system_id} returned {r.status_code}: {r.text}"
                    )
        _created_system_ids.clear()

    if _created_user_ids:
        async with httpx.AsyncClient(base_url=USERS_URL, timeout=15) as client:
            for user_id in _created_user_ids:
                r = await client.delete(f"/v1/users/{user_id}", headers=ADMIN_HEADERS)
                if r.status_code not in (200, 204, 404):
                    print(
                        f"Warning: cleanup of user {user_id} returned {r.status_code}: {r.text}"
                    )
        _created_user_ids.clear()


# ---------------------------------------------------------------------------
# Shared helpers — called by multiple test modules
# ---------------------------------------------------------------------------


async def register_system(
    registry_client: httpx.AsyncClient,
    name: str = "Integration Test System",
    tier: str = "minimal_no",
    **extra_fields: object,
) -> dict:
    # Intake always creates a "pending" stub — tier is determined through the
    # assessment flow (questionnaire pipeline → CO issues classification).
    payload: dict[str, object] = {"name": name, "assignee_username": TEST_USER}
    payload.update(extra_fields)
    r = await registry_client.post(
        "/v1/intake",
        json=payload,
        headers=TEST_USER_HEADERS,
    )
    assert r.status_code == 201, r.text
    body = r.json()
    system = body["system"] if "system" in body else body
    system_id = system["id"]
    _created_system_ids.append(system_id)

    if tier != "pending":
        # Drive the system to `tier` via the proper CO-issue flow:
        # open → owner-confirm answered questions → submit → CO-confirm all
        # non-gated questions (PUT /co-answers) → issue.
        open_r = await registry_client.post(
            f"/v1/systems/{system_id}/assessment/open",
            headers=TEST_USER_HEADERS,
        )
        assert open_r.status_code == 200, f"assessment/open failed: {open_r.text}"

        # Wait for the prefill pipeline to settle (stub mode is synchronous, but
        # give a live deployment a few seconds). Poll up to 15 s.
        import asyncio

        for _ in range(15):
            state_r = await registry_client.get(
                f"/v1/systems/{system_id}/assessment/state",
                headers=TEST_USER_HEADERS,
            )
            assert state_r.status_code == 200, state_r.text
            state = state_r.json()
            if not state.get("prefill_pending"):
                break
            await asyncio.sleep(1)

        # Owner-confirm every question that already has an answer.  Skipping
        # unanswered questions avoids the "N/A ≠ AI-original → changed → needs
        # comment" gate; the CO-confirm step below covers those instead.
        state_r = await registry_client.get(
            f"/v1/systems/{system_id}/assessment/state",
            headers=TEST_USER_HEADERS,
        )
        assert state_r.status_code == 200, state_r.text
        for q in state_r.json().get("questions", []):
            if not q.get("owner_confirmed") and q.get("answer"):
                await registry_client.post(
                    f"/v1/systems/{system_id}/assessment/questions"
                    f"/{q['question_key']}/confirm",
                    headers=TEST_USER_HEADERS,
                )

        # Submit to CO.
        submit_r = await registry_client.post(
            f"/v1/systems/{system_id}/assessment/submit",
            json={"note": "Integration test setup"},
            headers=TEST_USER_HEADERS,
        )
        assert submit_r.status_code == 200, f"assessment/submit failed: {submit_r.text}"

        # CO confirms all questions via PUT /co-answers (the #498 gate requires
        # co_confirmed_keys to cover every ungated question before issue).  Sending
        # ALL question keys is safe — the /issue gate recomputes gated questions from
        # the effective answers and excludes them, so over-confirming is harmless.
        co_state_r = await registry_client.get(
            f"/v1/systems/{system_id}/assessment/state",
            headers=TEST_USER_HEADERS,
        )
        assert co_state_r.status_code == 200, co_state_r.text
        all_keys = [
            q["question_key"]
            for q in co_state_r.json().get("questions", [])
        ]
        co_r = await registry_client.put(
            f"/v1/systems/{system_id}/assessment/co-answers",
            json={"answers": {}, "confirmed_keys": all_keys},
            headers=TEST_USER_HEADERS,
        )
        assert co_r.status_code == 200, f"co-answers failed: {co_r.text}"

        # CO issues the classification with the requested tier.
        issue_r = await registry_client.post(
            f"/v1/systems/{system_id}/assessment/issue",
            json={"tier": tier, "transparency": False, "confirmed": True},
            headers=TEST_USER_HEADERS,
        )
        assert issue_r.status_code == 200, f"assessment/issue failed: {issue_r.text}"
        system = (
            await registry_client.get(
                f"/v1/systems/{system_id}", headers=TEST_USER_HEADERS
            )
        ).json()
        assert system["tier"] == tier, (
            f"Expected tier '{tier}', got '{system['tier']}' after issue"
        )

    return system


async def create_assessment(
    compliance_client: httpx.AsyncClient,
    system_id: str,
) -> dict:
    r = await compliance_client.post(
        "/v1/assessments",
        json={
            "ai_system_id": system_id,
            "framework_id": "FRM-EU-AI-ACT",
            "title": "Integration Test Assessment",
            "type": "compliance",
        },
        headers=TEST_USER_HEADERS,
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _get_user_id(users_client: httpx.AsyncClient, username: str) -> str:
    """Look up a Keycloak user ID by username, creating the user if needed."""
    search_r = await users_client.get(
        "/v1/users", params={"search": username}, headers=ADMIN_HEADERS
    )
    assert search_r.status_code == 200, search_r.text
    users_list = search_r.json().get("users", search_r.json())
    user = next((u for u in users_list if u.get("username") == username), None)
    if user:
        return user["id"]

    # Create minimal user
    create_r = await users_client.post(
        "/v1/users",
        json={
            "username": username,
            "email": f"{username}@integration-tests.example.com",
            "firstName": "IT",
            "lastName": "Test",
            "temporaryPassword": "IntegrationTest1!",
        },
        headers=ADMIN_HEADERS,
    )
    assert create_r.status_code in (
        201,
        409,
    ), f"Failed to create user {username}: {create_r.text}"
    created_id = create_r.json()["id"]
    _created_user_ids.append(created_id)
    return created_id


async def assign_role(
    users_client: httpx.AsyncClient,
    username: str,
    role: str,
) -> None:
    user_id = await _get_user_id(users_client, username)
    r = await users_client.post(
        f"/v1/users/{user_id}/roles/{role}",
        headers=ADMIN_HEADERS,
    )
    assert r.status_code in (200, 201, 204), r.text
