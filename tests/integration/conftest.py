"""
Integration test infrastructure.

Tests run against a live platform (kind, ai-trust-dev, or ai-trust-main).
Services are reached via kubectl port-forward — run `make forward-ports` in k8s/
before executing tests locally, or let `make test-int` handle it automatically.

Auth: X-Forwarded-Preferred-Username header set directly (bypasses oauth2-proxy).

Users:
- ADMIN_USER (platform_administrator) — has iam:manage only; used for role assignment.
- TEST_USER (business_owner) — created once per session; has systems:read/write,
  assessments:read/write, evidence:read/write/approve, alerts:read. Does NOT have
  systems:approve (separation of duties, #348): the owner submits an assessment but
  cannot issue its own risk classification. Used for all owner-side writes.
- CO_USER (ai_compliance_officer) — created once per session; has systems:approve.
  Used only for the compliance-officer steps the owner is forbidden from doing:
  reviewing (/co-answers) and issuing (/issue) a risk classification.
"""

from __future__ import annotations

import asyncio
import os
import secrets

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

# Password for every seeded test user. Tests authenticate via the
# X-Forwarded-Preferred-Username header, so nothing ever reads it back — a
# per-run random value keeps a known credential out of git. The fixed suffix
# guarantees upper/lower/digit/special in case a Keycloak password policy is
# ever enabled.
IT_TEST_PASSWORD = f"{secrets.token_urlsafe(16)}Aa1!"

# Test user with business_owner role — created once per session.
# business_owner has: systems:read/write, assessments:read/write,
# evidence:read/write/approve, alerts:read. It deliberately does NOT have
# systems:approve (#348 separation of duties) — issuance is done by CO_USER.
TEST_USER = "it-business-owner"
TEST_USER_PASSWORD = IT_TEST_PASSWORD
TEST_USER_EMAIL = "it-business-owner@integration-tests.example.com"

# Compliance-officer user — created once per session. ai_compliance_officer is the
# only built-in role with systems:approve, required for the /co-answers review step
# and the /issue step that drives a system to a non-pending tier.
CO_USER = "it-compliance-officer"
CO_USER_PASSWORD = IT_TEST_PASSWORD
CO_USER_EMAIL = "it-compliance-officer@integration-tests.example.com"

ADMIN_HEADERS = {"x-forwarded-preferred-username": ADMIN_USER}
TEST_USER_HEADERS = {"x-forwarded-preferred-username": TEST_USER}
CO_USER_HEADERS = {"x-forwarded-preferred-username": CO_USER}
# Assessment statuses only the compliance officer may delete (compliance
# _assert_may_delete); everything else is deleted by the system owner.
_CO_ONLY_DELETE_STATUSES = (
    "submitted",
    "pending_review",
    "under_review",
    "approved",
    "inactive",
)

# Track systems created during the session for cleanup: (system_id, owner_username).
# owner_username is used for the DELETE call — only the system owner can delete it.
_created_systems: list[tuple[str, str]] = []
# Keep the old list as an alias so existing test modules that append to it still work.
# Entries here are assumed to be owned by TEST_USER.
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
    """Create the session's test users in Keycloak once per session.

    - TEST_USER with business_owner (owner-side writes)
    - CO_USER with ai_compliance_officer (the /co-answers + /issue steps)

    Idempotent — if a user already exists (409) we skip creation and proceed to
    role assignment. Role assignment is always re-applied to handle the case where
    a previous run left the user with a different role.

    After all tests finish, deletes every AI system created during the session
    (cascades to assessments, obligations, requirements, evidence).
    """
    asyncio.run(_setup_test_users())
    yield
    asyncio.run(_cleanup_test_data())


async def _setup_test_users() -> None:
    async with httpx.AsyncClient(base_url=USERS_URL, timeout=15) as client:
        await _provision_user(
            client, TEST_USER, TEST_USER_EMAIL, TEST_USER_PASSWORD, "business_owner"
        )
        await _provision_user(
            client, CO_USER, CO_USER_EMAIL, CO_USER_PASSWORD, "ai_compliance_officer"
        )


async def _provision_user(
    client: httpx.AsyncClient,
    username: str,
    email: str,
    password: str,
    role: str,
) -> None:
    # Create user (idempotent — 409 means already exists)
    r = await client.post(
        "/v1/users",
        json={
            "username": username,
            "email": email,
            "firstName": "Integration",
            "lastName": "Test",
            "temporaryPassword": password,
        },
        headers=ADMIN_HEADERS,
    )
    assert r.status_code in (201, 409), f"Failed to create user {username}: {r.text}"

    # Fetch the user's Keycloak ID
    search_r = await client.get(
        "/v1/users", params={"search": username}, headers=ADMIN_HEADERS
    )
    assert search_r.status_code == 200, search_r.text
    users_list = search_r.json().get("users", search_r.json())
    user = next((u for u in users_list if u.get("username") == username), None)
    assert user is not None, f"Could not find user '{username}' after creation"
    user_id = user["id"]
    _created_user_ids.append(user_id)

    # Assign the role (single-role invariant: this replaces any existing role)
    role_r = await client.post(
        f"/v1/users/{user_id}/roles/{role}",
        headers=ADMIN_HEADERS,
    )
    assert role_r.status_code in (
        200,
        201,
        204,
    ), f"Failed to assign role {role} to {username}: {role_r.text}"


async def _cleanup_test_data() -> None:
    """Delete all AI systems and Keycloak users created during the test session.

    Deletes compliance assessments before the system (registry rejects DELETE with
    409 when assessments exist). Uses the correct owner header per system (registry
    rejects DELETE with 403 when the caller is not the owner).
    """
    # Merge _created_system_ids (legacy, assumed TEST_USER-owned) into _created_systems.
    all_systems: list[tuple[str, str]] = list(_created_systems) + [
        (sid, TEST_USER) for sid in _created_system_ids
    ]
    if all_systems:
        async with (
            httpx.AsyncClient(base_url=COMPLIANCE_URL, timeout=15) as comp,
            httpx.AsyncClient(base_url=REGISTRY_URL, timeout=15) as reg,
        ):
            for system_id, owner in all_systems:
                # 1. Delete compliance assessments (409 guard on system delete).
                # Draft/returned → the owner; submitted/approved/historicized →
                # the CO (the system's assigned CO if set, else CO_USER).
                sys_r = await reg.get(
                    f"/v1/systems/{system_id}", headers=CO_USER_HEADERS
                )
                if sys_r.status_code == 404:
                    continue
                assigned_co = (
                    sys_r.json().get("compliance_officer_username")
                    if sys_r.status_code == 200
                    else None
                )
                co_headers = {"x-forwarded-preferred-username": assigned_co or CO_USER}
                asmt_r = await comp.get(
                    "/v1/assessments",
                    params={"ai_system_id": system_id},
                    headers=TEST_USER_HEADERS,
                )
                if asmt_r.status_code == 200:
                    for asmt in asmt_r.json():
                        co_only = asmt["status"] in _CO_ONLY_DELETE_STATUSES
                        d = await comp.delete(
                            f"/v1/assessments/{asmt['id']}",
                            headers=co_headers
                            if co_only
                            else {"x-forwarded-preferred-username": owner},
                        )
                        if d.status_code not in (200, 404):
                            print(
                                f"Warning: cleanup of assessment {asmt['id']} "
                                f"returned {d.status_code}: {d.text}"
                            )
                # 2. Delete the system as its owner.
                r = await reg.delete(
                    f"/v1/systems/{system_id}",
                    headers={"x-forwarded-preferred-username": owner},
                )
                if r.status_code not in (200, 204, 404):
                    print(
                        f"Warning: cleanup of system {system_id} returned {r.status_code}: {r.text}"
                    )
        _created_systems.clear()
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
    tier: str = "pending",
    **extra_fields: object,
) -> dict:
    # Intake always creates a "pending" stub — a real tier is determined through the
    # assessment flow (questionnaire pipeline → owner submits → CO issues). The
    # default is "pending": callers that only need a system to exist get the cheap
    # intake stub; callers that need a real tier pass tier="high" / "prohibited" /
    # "minimal_no" (the CO-issuable tiers) and the full flow runs below.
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

        # Owner-confirm every applicable question. The submit gate (#498) requires
        # every NON-GATED question owner-confirmed. The stub prefill leaves each
        # question either blank, a sentinel ("NOT_ENOUGH_INFORMATION" / "CONFLICT" /
        # scalar "NOT_APPLICABLE"), or a real answer ("NO", a valid array). Only a
        # real, non-sentinel answer can be confirmed (#532), so blank AND sentinel
        # answers must be overwritten with a valid value first. The stub gives
        # sentinels a null confidence, so overwriting them does NOT trip the
        # mandatory-comment gate (_changed_from_ai is False when confidence is None).
        #
        # appliesWhen gating: answering a parent reveals/hides children, so repeat
        # (answer every currently-ungated unconfirmed question, confirm it) until a
        # full pass confirms nothing new. Gated questions reject /answer with 422
        # ("locked by a dependency condition") and are excluded from the submit gate,
        # so they are skipped, not confirmed.
        #
        # Answer shapes: the 4 MULTISELECT questions take a JSON-array *string* (the
        # endpoint field is a str); "NOT_APPLICABLE" is a valid "none of the above"
        # selection and avoids depending on volatile option enums. All others are
        # PREDEFINED scalars and take "NO".
        import json as _json

        _MULTISELECT_KEYS = {"Scope_2", "Prohibited_1", "High_Risk_1", "High_Risk_2"}

        def _is_confirmable(q: dict) -> bool:
            ans = q.get("answer")
            if not ans or not str(ans).strip():
                return False
            s = str(ans).strip()
            # Mirror the backend's _has_confirmable_answer logic exactly.
            _SCALAR_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT", "NOT_APPLICABLE"}
            _ARRAY_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT"}
            if s in _SCALAR_SENTINELS:
                return False
            if s.startswith("["):
                try:
                    import json as _j

                    items = [v for v in _j.loads(s) if isinstance(v, str)]
                    return any(
                        v.strip() and v.strip() not in _ARRAY_SENTINELS for v in items
                    )
                except (ValueError, TypeError):
                    return False
            return True

        for _ in range(10):  # bounded; gating depth is shallow, a few passes suffice
            state_r = await registry_client.get(
                f"/v1/systems/{system_id}/assessment/state",
                headers=TEST_USER_HEADERS,
            )
            assert state_r.status_code == 200, state_r.text
            progressed = False
            for q in state_r.json().get("questions", []):
                if q.get("owner_confirmed"):
                    continue
                qkey = q["question_key"]
                if not _is_confirmable(q):
                    answer = (
                        _json.dumps(["NOT_APPLICABLE"])
                        if qkey in _MULTISELECT_KEYS
                        else "NO"
                    )
                    ans_r = await registry_client.post(
                        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
                        json={"answer": answer},
                        headers=TEST_USER_HEADERS,
                    )
                    # 422 = gated ("locked by a dependency condition"); excluded from
                    # the submit gate, so leave it unconfirmed and move on.
                    if ans_r.status_code == 422:
                        continue
                    assert ans_r.status_code == 200, (
                        f"answer {qkey} failed: {ans_r.text}"
                    )
                confirm_r = await registry_client.post(
                    f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
                    headers=TEST_USER_HEADERS,
                )
                assert confirm_r.status_code == 200, (
                    f"confirm {qkey} failed: {confirm_r.text}"
                )
                progressed = True
            if not progressed:
                break

        # Owner submits to the compliance officer.
        submit_r = await registry_client.post(
            f"/v1/systems/{system_id}/assessment/submit",
            json={"note": "Integration test setup"},
            headers=TEST_USER_HEADERS,
        )
        assert submit_r.status_code == 200, f"assessment/submit failed: {submit_r.text}"

        # From here the actor is the COMPLIANCE OFFICER, not the owner — the owner
        # (business_owner) lacks systems:approve by design (#348 separation of duties),
        # so /co-answers and /issue must run as CO_USER.
        #
        # CO confirms all questions via PUT /co-answers (the #498 gate requires
        # co_confirmed_keys to cover every ungated question before issue). Sending ALL
        # question keys is safe — the /issue gate recomputes gated questions from the
        # effective answers and excludes them, so over-confirming is harmless.
        co_state_r = await registry_client.get(
            f"/v1/systems/{system_id}/assessment/state",
            headers=CO_USER_HEADERS,
        )
        assert co_state_r.status_code == 200, co_state_r.text
        all_keys = [q["question_key"] for q in co_state_r.json().get("questions", [])]
        co_r = await registry_client.put(
            f"/v1/systems/{system_id}/assessment/co-answers",
            json={"answers": {}, "confirmed_keys": all_keys},
            headers=CO_USER_HEADERS,
        )
        assert co_r.status_code == 200, f"co-answers failed: {co_r.text}"

        # CO issues the classification with the requested tier.
        issue_r = await registry_client.post(
            f"/v1/systems/{system_id}/assessment/issue",
            json={"tier": tier, "transparency": False, "confirmed": True},
            headers=CO_USER_HEADERS,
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
            "temporaryPassword": IT_TEST_PASSWORD,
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
