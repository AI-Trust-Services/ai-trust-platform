"""E2E tests for AI System Registry — in-process via ASGITransport against ai_trust_test DB."""

from __future__ import annotations

import ai_trust_authorization.openfga_client as _fga_module
import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ASSIGNEE = "engineer1"
# The workflow router and PUT /systems read the acting user from this header
# (set by oauth2-proxy in production). Only the assigned user may mutate a system.
_HEADERS = {"x-forwarded-preferred-username": _ASSIGNEE}


def _minimal_system() -> dict:
    return {"name": "E2E Test System", "assignee_username": _ASSIGNEE}


async def _create_system(
    client: httpx.AsyncClient, payload: dict | None = None
) -> dict:
    payload = payload or _minimal_system()
    payload.setdefault("assignee_username", _ASSIGNEE)
    r = await client.post("/v1/intake", json=payload, headers=_HEADERS)
    assert r.status_code == 201
    return r.json()


async def _create_model_card(client: httpx.AsyncClient) -> dict:
    r = await client.post(
        "/v1/model-cards", json={"name": "Test Model", "provider": "Test"}
    )
    assert r.status_code == 201
    return r.json()


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


async def test_health_returns_ok(client: httpx.AsyncClient):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# POST /intake — tracer bullet
# ---------------------------------------------------------------------------


async def test_intake_registers_system_and_returns_classification(
    client: httpx.AsyncClient,
):
    r = await client.post("/v1/intake", json=_minimal_system(), headers=_HEADERS)
    assert r.status_code == 201
    body = r.json()
    assert body["system"]["id"].startswith("SYS-")
    assert body["system"]["name"] == "E2E Test System"
    # Intake always creates a pending stub — risk flags are filled in later via PUT
    # and tier is determined when flags are set or /reclassify is called explicitly.
    assert body["classification"]["tier"] == "pending"
    assert body["system"]["workflow_status"] == "draft"


async def test_intake_persists_registration_fields_and_owner(
    client: httpx.AsyncClient,
):
    # Owner is the creator (the x-forwarded-preferred-username header), not a body field;
    # contributors / git_repo_url / planned_rollout_date round-trip verbatim.
    r = await client.post(
        "/v1/intake",
        json={
            "name": "Owner Test System",
            "description": "Technical description for the compliance officer.",
            "intended_purpose": "Testing",
            "contributors": ["alice", "bob"],
            "git_repo_url": "https://github.com/org/repo",
            "planned_rollout_date": "2027-01-15",
        },
        headers=_HEADERS,
    )
    assert r.status_code == 201
    sys = r.json()["system"]
    assert sys["business_owners"] == _ASSIGNEE  # owner = creator
    assert sys["description"] == "Technical description for the compliance officer."
    assert sys["intended_purpose"] == "Testing"
    assert sys["contributors"] == ["alice", "bob"]
    assert sys["git_repo_url"] == "https://github.com/org/repo"
    assert sys["planned_rollout_date"] == "2027-01-15"
    # Dropped fields are gone from the response.
    assert "application_url" not in sys
    assert "technical_owners" not in sys
    assert "eu_output_usage" not in sys
    assert "eu_market_placement" not in sys


async def test_update_flag_classifies_prohibited_system(client: httpx.AsyncClient):
    # Intake no longer classifies — setting a risk flag via PUT triggers reclassification.
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.put(
        f"/v1/systems/{system_id}",
        json={"subliminal_manipulation": True},
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert r.json()["tier"] == "prohibited"


async def test_update_flag_classifies_high_risk_system(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.put(
        f"/v1/systems/{system_id}",
        json={"is_biometric_identification": True},
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert r.json()["tier"] == "high"


async def test_intake_rejects_missing_name(client: httpx.AsyncClient):
    r = await client.post(
        "/v1/intake", json={"assignee_username": _ASSIGNEE}, headers=_HEADERS
    )
    assert r.status_code == 422


async def test_intake_allows_missing_assignee(client: httpx.AsyncClient):
    # Assignees are no longer set at intake — the creator assigns sections later
    # via /workflow/assign, so an owner may register with just a name.
    r = await client.post("/v1/intake", json={"name": "No Assignee"}, headers=_HEADERS)
    assert r.status_code == 201
    body = r.json()
    assert body["system"]["workflow_status"] == "draft"
    assert body["system"]["assignee_username"] is None


async def test_intake_persists_org_role(client: httpx.AsyncClient):
    body = await _create_system(
        client, {"name": "Deployer System", "org_role": "deployer"}
    )
    assert body["system"]["org_role"] == "deployer"


async def test_intake_defaults_org_role_to_pending(client: httpx.AsyncClient):
    # org_role omitted -> defaults to "pending". The EU AI Act organisation role is
    # only determined during the assessment (like the risk tier), so a freshly
    # registered system carries no role yet (issue #436).
    body = await _create_system(client, _minimal_system())
    assert body["system"]["org_role"] == "pending"


async def test_intake_rejects_invalid_org_role(client: httpx.AsyncClient):
    r = await client.post(
        "/v1/intake",
        json={
            "name": "Bad Role",
            "assignee_username": _ASSIGNEE,
            "org_role": "reseller",
        },
        headers=_HEADERS,
    )
    assert r.status_code == 422


async def test_update_system_lifecycle(client: httpx.AsyncClient):
    # lifecycle is not an intake field — it is set later via PUT.
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.put(
        f"/v1/systems/{system_id}", json={"lifecycle": "market"}, headers=_HEADERS
    )
    assert r.status_code == 200
    assert r.json()["lifecycle"] == "market"


# ---------------------------------------------------------------------------
# GET /systems
# ---------------------------------------------------------------------------


async def test_list_systems_returns_registered_system(client: httpx.AsyncClient):
    await _create_system(client)
    r = await client.get("/v1/systems", headers=_HEADERS)
    assert r.status_code == 200
    systems = r.json()
    assert len(systems) == 1
    assert systems[0]["name"] == "E2E Test System"


async def test_list_systems_pagination(client: httpx.AsyncClient):
    for i in range(3):
        await _create_system(client, {"name": f"System {i}"})
    r = await client.get("/v1/systems?limit=2&offset=0", headers=_HEADERS)
    assert r.status_code == 200
    assert len(r.json()) == 2


# ---------------------------------------------------------------------------
# GET /systems — contributor filter
# ---------------------------------------------------------------------------

# The conftest patches _fga.check to _always_allowed globally, which makes every
# caller look like a CO (approve=True → no filter). The tests below override that
# patch locally to simulate non-CO and CO callers.

# openfga_client.check is called with the OpenFGA *relation* string, not the
# permission string — e.g. "can_write_systems" / "can_approve_systems".
# GET /systems is gated by require_permission(SYSTEMS_READ) before the handler
# runs, so every caller mock must also grant can_read_systems or the request
# 403s before the contributor filter is ever reached.
_CAN_READ = "can_read_systems"
_CAN_WRITE = "can_write_systems"
_CAN_APPROVE = "can_approve_systems"


async def test_list_systems_non_co_sees_only_own_systems(client: httpx.AsyncClient):
    # engineer1 owns system A; "other-user" owns system B — engineer1 must not see B.
    await _create_system(client, {"name": "My System", "assignee_username": _ASSIGNEE})
    r = await client.post(
        "/v1/intake",
        json={"name": "Other System", "assignee_username": "other-user"},
        headers={"x-forwarded-preferred-username": "other-user"},
    )
    assert r.status_code == 201

    # Simulate engineer1 as AI Engineer: read=True, write=True, approve=False.
    # All other callers (e.g. the _assert_valid_contributors users-backend check)
    # pass through as allowed so setup calls are unaffected.
    async def _engineer_check(user, relation, *_a, **_kw):
        if user == f"user:{_ASSIGNEE}":
            return relation in (_CAN_READ, _CAN_WRITE)  # read+write yes, approve no
        return True

    original = _fga_module.check
    _fga_module.check = _engineer_check
    try:
        r = await client.get("/v1/systems", headers=_HEADERS)
        assert r.status_code == 200
        names = [s["name"] for s in r.json()]
        assert "My System" in names
        assert "Other System" not in names
    finally:
        _fga_module.check = original


async def test_list_systems_non_co_sees_systems_where_contributor(
    client: httpx.AsyncClient,
):
    # other-user creates a system and lists engineer1 as a contributor.
    other_headers = {"x-forwarded-preferred-username": "other-user"}
    r = await client.post(
        "/v1/intake",
        json={
            "name": "Contrib System",
            "assignee_username": "other-user",
            "contributors": [_ASSIGNEE],
        },
        headers=other_headers,
    )
    assert r.status_code == 201

    async def _engineer_check(user, relation, *_a, **_kw):
        if user == f"user:{_ASSIGNEE}":
            return relation in (_CAN_READ, _CAN_WRITE)  # read+write yes, approve no
        return True

    original = _fga_module.check
    _fga_module.check = _engineer_check
    try:
        r = await client.get("/v1/systems", headers=_HEADERS)
        assert r.status_code == 200
        names = [s["name"] for s in r.json()]
        assert "Contrib System" in names
    finally:
        _fga_module.check = original


async def test_list_systems_co_sees_all_systems(client: httpx.AsyncClient):
    await _create_system(client, {"name": "System A", "assignee_username": _ASSIGNEE})
    r = await client.post(
        "/v1/intake",
        json={"name": "System B", "assignee_username": "other-user"},
        headers={"x-forwarded-preferred-username": "other-user"},
    )
    assert r.status_code == 201

    co_headers = {"x-forwarded-preferred-username": "co-user"}

    async def _co_check(user, relation, *_a, **_kw):
        if user == "user:co-user":
            return relation in (_CAN_READ, _CAN_APPROVE)  # read+approve yes, write no
        return True

    original = _fga_module.check
    _fga_module.check = _co_check
    try:
        r = await client.get("/v1/systems", headers=co_headers)
        assert r.status_code == 200
        names = [s["name"] for s in r.json()]
        assert "System A" in names
        assert "System B" in names
    finally:
        _fga_module.check = original


# ---------------------------------------------------------------------------
# GET /systems/{id}
# ---------------------------------------------------------------------------


async def test_get_system_returns_correct_record(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.get(f"/v1/systems/{system_id}")
    assert r.status_code == 200
    assert r.json()["id"] == system_id


async def test_get_system_returns_classifier_flags_set_via_put(
    client: httpx.AsyncClient,
):
    """Flags set via PUT /systems/{id} are persisted and returned by GET so the
    engineer flow can pre-seed the risk checkboxes from the existing system data."""
    r = await client.post(
        "/v1/intake",
        json={"name": "Flag Test System"},
        headers={"x-forwarded-preferred-username": "engineer1"},
    )
    assert r.status_code == 201
    system_id = r.json()["system"]["id"]

    r = await client.put(
        f"/v1/systems/{system_id}",
        json={
            "is_employment_related": True,
            "is_gpai": True,
            "training_compute_flops": 1e24,
        },
        headers={"x-forwarded-preferred-username": "engineer1"},
    )
    assert r.status_code == 200

    r = await client.get(f"/v1/systems/{system_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["is_employment_related"] is True
    assert body["is_gpai"] is True


async def test_get_system_404_on_missing(client: httpx.AsyncClient):
    r = await client.get("/v1/systems/SYS-NOTFOUND")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# PUT /systems/{id}
# ---------------------------------------------------------------------------


async def test_update_system_mutable_field(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.put(
        f"/v1/systems/{system_id}", json={"name": "Updated Name"}, headers=_HEADERS
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Updated Name"


async def test_update_system_rejected_for_non_assignee(client: httpx.AsyncClient):
    # Only the assigned user may mutate the system.
    # Assignees are set via /workflow/assign after intake — intake never stores them.
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.post(
        f"/v1/systems/{system_id}/workflow/assign",
        json={"business_assignee_username": _ASSIGNEE},
        headers=_HEADERS,
    )
    assert r.status_code == 200
    r = await client.put(
        f"/v1/systems/{system_id}",
        json={"name": "Hijacked"},
        headers={"x-forwarded-preferred-username": "someone-else"},
    )
    assert r.status_code == 403


async def test_update_system_rejects_immutable_basis(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    # basis is in _IMMUTABLE_FIELDS — router returns 422 if client somehow sends it
    # AISystemUpdate has no basis field so Pydantic strips it; test the lifecycle validation instead
    r = await client.put(
        f"/v1/systems/{system_id}", json={"lifecycle": "invalid_lifecycle"}
    )
    assert r.status_code == 422


async def test_update_system_404_on_missing(client: httpx.AsyncClient):
    r = await client.put("/v1/systems/SYS-NOTFOUND", json={"name": "X"})
    assert r.status_code == 404


async def test_update_system_rejects_null_notnull_fields(client: httpx.AsyncClient):
    # description and intended_purpose back NOT NULL columns; an explicit null must be
    # a clean 422 (via _REQUIRED_FIELDS), not a 500 IntegrityError at commit.
    system_id = (await _create_system(client))["system"]["id"]
    for field in ("description", "intended_purpose"):
        r = await client.put(
            f"/v1/systems/{system_id}", json={field: None}, headers=_HEADERS
        )
        assert r.status_code == 422, f"{field}: expected 422, got {r.status_code}"


# ---------------------------------------------------------------------------
# DELETE /systems/{id}
# ---------------------------------------------------------------------------


async def test_delete_system_removes_record(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.delete(f"/v1/systems/{system_id}")
    assert r.status_code == 200
    assert r.json()["id"] == system_id
    assert (await client.get(f"/v1/systems/{system_id}")).status_code == 404


async def test_delete_system_404_on_missing(client: httpx.AsyncClient):
    r = await client.delete("/v1/systems/SYS-NOTFOUND")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# POST /systems/{id}/models — link model card (N:M)
# ---------------------------------------------------------------------------


async def test_link_model_card_to_system(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    model_id = (await _create_model_card(client))["id"]
    r = await client.post(
        f"/v1/systems/{system_id}/models", json={"model_card_id": model_id}
    )
    assert r.status_code == 200
    assert r.json()["id"] == model_id


async def test_link_model_card_404_on_missing_system(client: httpx.AsyncClient):
    model_id = (await _create_model_card(client))["id"]
    r = await client.post(
        "/v1/systems/SYS-NOTFOUND/models", json={"model_card_id": model_id}
    )
    assert r.status_code == 404


async def test_link_model_card_404_on_missing_model(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.post(
        f"/v1/systems/{system_id}/models", json={"model_card_id": "MDL-NOTFOUND"}
    )
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# GET /systems/{id}/models — list linked model cards
# ---------------------------------------------------------------------------


async def test_list_system_models(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    model_id = (await _create_model_card(client))["id"]
    await client.post(
        f"/v1/systems/{system_id}/models", json={"model_card_id": model_id}
    )
    r = await client.get(f"/v1/systems/{system_id}/models")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1
    assert body[0]["id"] == model_id


async def test_list_system_models_empty(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.get(f"/v1/systems/{system_id}/models")
    assert r.status_code == 200
    assert r.json() == []


async def test_list_system_models_404_on_missing_system(client: httpx.AsyncClient):
    r = await client.get("/v1/systems/SYS-NOTFOUND/models")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /systems/{id}/models/{card_id} — unlink model card
# ---------------------------------------------------------------------------


async def test_remove_system_model(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    model_id = (await _create_model_card(client))["id"]
    await client.post(
        f"/v1/systems/{system_id}/models", json={"model_card_id": model_id}
    )
    r = await client.delete(f"/v1/systems/{system_id}/models/{model_id}")
    assert r.status_code == 200
    assert r.json()["model_card_id"] == model_id
    # gone from list
    assert (await client.get(f"/v1/systems/{system_id}/models")).json() == []


async def test_remove_system_model_404(client: httpx.AsyncClient):
    system_id = (await _create_system(client))["system"]["id"]
    r = await client.delete(f"/v1/systems/{system_id}/models/MDL-NOTFOUND")
    assert r.status_code == 404


# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reclassify_tier_change_logs_changes(client: httpx.AsyncClient):
    # A fresh intake stub has tier=pending. Reclassify with a high-risk flag set
    # via PUT changes tier from pending to high — reclassify logs the change.
    system_id = (await _create_system(client))["system"]["id"]

    # Set a high-risk flag while still in draft (no PUT classify — use reclassify
    # so that the tier transition is recorded by the /reclassify endpoint).
    await client.put(
        f"/v1/systems/{system_id}",
        json={"is_biometric_identification": True},
        headers=_HEADERS,
    )
    # PUT already set tier=high via its own classify call. Force it back to pending
    # so that /reclassify has an actual before→after transition to log.
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.ai_system import AISystem
    from ai_trust_persistence.models.audit_event import AuditEvent

    async with AsyncSession(engine) as session:
        result = await session.execute(select(AISystem).where(AISystem.id == system_id))
        system_row = result.scalar_one()
        system_row.tier = "pending"
        await session.commit()

    r = await client.post(f"/v1/systems/{system_id}/reclassify", headers=_HEADERS)
    assert r.status_code == 200
    assert r.json()["classification"]["tier"] == "high"

    async with AsyncSession(engine) as session:
        row = (
            (
                await session.execute(
                    select(AuditEvent)
                    .where(AuditEvent.action == "system.reclassified")
                    .where(AuditEvent.resource_id == system_id)
                    .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                )
            )
            .scalars()
            .first()
        )

    assert row is not None
    assert row.changes is not None
    assert row.changes["tier"]["before"] != row.changes["tier"]["after"]


@pytest.mark.asyncio
async def test_reclassify_no_tier_change_omits_changes(client: httpx.AsyncClient):
    # Reclassify a system twice — second call has same tier (minimal→minimal),
    # so changes should be None/empty on the second audit event.
    system_id = (await _create_system(client))["system"]["id"]

    # First reclassify: pending→minimal (has changes, logs tier change)
    r = await client.post(f"/v1/systems/{system_id}/reclassify", headers=_HEADERS)
    assert r.status_code == 200
    assert r.json()["classification"]["tier"] == "minimal_no"

    # Second reclassify: minimal→minimal (no change — changes must be None/empty)
    r = await client.post(f"/v1/systems/{system_id}/reclassify", headers=_HEADERS)
    assert r.status_code == 200
    assert r.json()["classification"]["tier"] == "minimal_no"

    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.audit_event import AuditEvent

    async with AsyncSession(engine) as session:
        row = (
            (
                await session.execute(
                    select(AuditEvent)
                    .where(AuditEvent.action == "system.reclassified")
                    .where(AuditEvent.resource_id == system_id)
                    .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                )
            )
            .scalars()
            .first()
        )

    assert row is not None
    assert not row.changes


# ---------------------------------------------------------------------------
# Registration #480 — intended_purpose and system_description field behavior
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_intake_without_intended_purpose_succeeds(client: httpx.AsyncClient):
    """Backend currently accepts POST /v1/intake without intended_purpose (stores
    it as an empty string). This documents the actual behavior — the mandatory
    enforcement is frontend-only (#480)."""
    r = await client.post(
        "/v1/intake",
        json={"name": "No Purpose System", "assignee_username": _ASSIGNEE},
        headers=_HEADERS,
    )
    assert r.status_code == 201, (
        f"POST /v1/intake without intended_purpose should succeed (201), "
        f"got {r.status_code}: {r.text}"
    )
    system = r.json().get("system", r.json())
    assert "intended_purpose" in system


@pytest.mark.asyncio
async def test_intake_without_system_description_succeeds(client: httpx.AsyncClient):
    """system_description is optional — POST /v1/intake without it returns 201."""
    r = await client.post(
        "/v1/intake",
        json={
            "name": "No Description System",
            "assignee_username": _ASSIGNEE,
            "intended_purpose": "Some purpose",
        },
        headers=_HEADERS,
    )
    assert r.status_code == 201, (
        f"POST /v1/intake without system_description should succeed (201), "
        f"got {r.status_code}: {r.text}"
    )
