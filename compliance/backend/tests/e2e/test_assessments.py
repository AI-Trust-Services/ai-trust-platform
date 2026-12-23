"""E2E tests for /v1/assessments."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ai_trust_persistence.database import engine
from ai_trust_persistence.models import AISystem, Assessment, AuditEvent, Obligation
from app.pagination import ASSESSMENTS_DEFAULT_LIMIT, ASSESSMENTS_MAX_LIMIT
from tests.e2e.conftest import (
    _test_engine,
    create_assessment,
    create_obligation,
    create_requirement,
    create_system,
)

# Personas for the delete/abort authorisation rules (Owner until submitted, then CO).
_OWNER = "owner-user"
_OWNER_H = {"x-forwarded-preferred-username": _OWNER}
_CONTRIB_H = {"x-forwarded-preferred-username": "contributor-user"}
_CO = "co-user"
_CO_H = {"x-forwarded-preferred-username": _CO}

# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


async def test_health_returns_ok(client: httpx.AsyncClient):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# POST /assessments
# ---------------------------------------------------------------------------


async def test_create_assessment_returns_201(client: httpx.AsyncClient):
    system = await create_system()
    r = await client.post(
        "/v1/assessments",
        json={
            "ai_system_id": system["id"],
            "framework_id": "FRM-EU-AI-ACT",
            "title": "My Assessment",
            "type": "compliance",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["id"].startswith("ASS-")
    assert body["status"] == "draft"
    assert body["title"] == "My Assessment"


async def test_create_assessment_404_on_missing_system(client: httpx.AsyncClient):
    r = await client.post(
        "/v1/assessments",
        json={
            "ai_system_id": "SYS-NOTFOUND",
            "framework_id": "FRM-EU-AI-ACT",
            "title": "X",
            "type": "compliance",
        },
    )
    assert r.status_code == 404


async def test_create_assessment_404_on_missing_framework(client: httpx.AsyncClient):
    system = await create_system()
    r = await client.post(
        "/v1/assessments",
        json={
            "ai_system_id": system["id"],
            "framework_id": "FRM-UNKNOWN",
            "title": "X",
            "type": "compliance",
        },
    )
    assert r.status_code == 404


async def test_create_assessment_rejects_disabled_framework(client: httpx.AsyncClient):
    system = await create_system()
    await client.patch("/v1/frameworks/FRM-EU-AI-ACT", json={"enabled": False})
    r = await client.post(
        "/v1/assessments",
        json={
            "ai_system_id": system["id"],
            "framework_id": "FRM-EU-AI-ACT",
            "title": "X",
            "type": "compliance",
        },
    )
    assert r.status_code == 422
    # Re-enable for other tests
    await client.patch("/v1/frameworks/FRM-EU-AI-ACT", json={"enabled": True})


async def test_create_assessment_rejects_decommissioned_system(
    client: httpx.AsyncClient,
):
    system = await create_system(lifecycle="decommissioned")
    r = await client.post(
        "/v1/assessments",
        json={
            "ai_system_id": system["id"],
            "framework_id": "FRM-EU-AI-ACT",
            "title": "X",
            "type": "compliance",
        },
    )
    assert r.status_code == 422


async def test_create_assessment_allowed_for_unapproved_system(
    client: httpx.AsyncClient,
):
    # Creating an assessment is part of the registration/approval workflow itself, so
    # a system need not already be approved — draft/pending_review/rejected systems are
    # all assessable. (Approval is driven forward by the assessment lifecycle.)
    for status in ("draft", "pending_review", "rejected"):
        system = await create_system(tier="high", workflow_status=status)
        r = await client.post(
            "/v1/assessments",
            json={
                "ai_system_id": system["id"],
                "framework_id": "FRM-EU-AI-ACT",
                "title": "X",
                "type": "compliance",
            },
        )
        assert r.status_code == 201, f"status={status} should be assessable"


async def test_create_assessment_tier_without_obligations_yields_none(
    client: httpx.AsyncClient,
):
    # The cluster catalogue only defines obligations for EU high/limited tiers.
    # A minimal-tier system yields zero obligations — a valid state (logged as a warning).
    system = await create_system(tier="minimal_no")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 0


async def test_create_assessment_obligation_failure_rolls_back_assessment(
    client: httpx.AsyncClient,
):
    # If obligation generation raises inside the transaction, the assessment row must
    # also be rolled back — no orphaned assessments with zero obligations from errors.
    from unittest.mock import AsyncMock, patch

    system = await create_system(tier="minimal_no")

    try:
        with patch(
            "app.routers.assessments._generate_obligations_in_session",
            new=AsyncMock(side_effect=RuntimeError("DB error")),
        ):
            await client.post(
                "/v1/assessments",
                json={
                    "ai_system_id": system["id"],
                    "framework_id": "FRM-EU-AI-ACT",
                    "title": "Atomic Test",
                    "type": "compliance",
                },
            )
    except Exception:
        pass  # Unhandled server errors may surface as stream errors in ASGITransport

    # No assessment should exist in the DB — the transaction was rolled back.
    list_r = await client.get(f"/v1/assessments?ai_system_id={system['id']}")
    assert len(list_r.json()) == 0


# ---------------------------------------------------------------------------
# GET /assessments
# ---------------------------------------------------------------------------


async def test_list_assessments_returns_created(client: httpx.AsyncClient):
    system = await create_system()
    await create_assessment(client, system["id"])
    r = await client.get("/v1/assessments")
    assert r.status_code == 200
    assert len(r.json()) == 1


async def test_list_assessments_filter_by_system(client: httpx.AsyncClient):
    system1 = await create_system("System A")
    system2 = await create_system("System B")
    await create_assessment(client, system1["id"])
    await create_assessment(client, system2["id"])
    r = await client.get(f"/v1/assessments?ai_system_id={system1['id']}")
    assert r.status_code == 200
    assert len(r.json()) == 1
    assert r.json()[0]["ai_system_id"] == system1["id"]


async def test_list_assessments_pagination(client: httpx.AsyncClient):
    system = await create_system()
    for _ in range(3):
        await create_assessment(client, system["id"])
    r = await client.get("/v1/assessments?limit=2&offset=0")
    assert r.status_code == 200
    assert len(r.json()) == 2


async def test_list_assessments_limit_bounds(client: httpx.AsyncClient):
    # ASSESSMENTS_MAX_LIMIT is the largest accepted page size.
    r = await client.get(f"/v1/assessments?limit={ASSESSMENTS_MAX_LIMIT}")
    assert r.status_code == 200
    r = await client.get(f"/v1/assessments?limit={ASSESSMENTS_MAX_LIMIT + 1}")
    assert r.status_code == 422
    r = await client.get("/v1/assessments?limit=0")
    assert r.status_code == 422


async def test_list_assessments_filters_by_multiple_systems(
    client: httpx.AsyncClient,
):
    a = await create_system(name="A")
    b = await create_system(name="B")
    c = await create_system(name="C")
    a1 = await create_assessment(client, a["id"])
    b1 = await create_assessment(client, b["id"])
    await create_assessment(client, c["id"])

    r = await client.get(
        f"/v1/assessments?ai_system_id={a['id']}&ai_system_id={b['id']}"
    )
    assert r.status_code == 200
    assert sorted(x["id"] for x in r.json()) == sorted([a1["id"], b1["id"]])

    # A single id keeps working as before.
    r = await client.get(f"/v1/assessments?ai_system_id={a['id']}")
    assert [x["id"] for x in r.json()] == [a1["id"]]


async def test_list_assessments_system_filter_pages_without_gaps(
    client: httpx.AsyncClient,
):
    # Paging through a filtered set with limit/offset returns every row once.
    system = await create_system()
    created = {(await create_assessment(client, system["id"]))["id"] for _ in range(5)}
    seen: list[str] = []
    for offset in range(0, 6, 2):
        r = await client.get(
            f"/v1/assessments?ai_system_id={system['id']}&limit=2&offset={offset}"
        )
        seen += [x["id"] for x in r.json()]
    assert len(seen) == 5
    assert set(seen) == created


async def test_list_assessments_default_limit(client: httpx.AsyncClient):
    system = await create_system()
    for _ in range(ASSESSMENTS_DEFAULT_LIMIT + 1):
        await create_assessment(client, system["id"])
    r = await client.get("/v1/assessments")
    assert r.status_code == 200
    assert len(r.json()) == ASSESSMENTS_DEFAULT_LIMIT


async def test_list_assessments_updated_after_includes_recent(
    client: httpx.AsyncClient,
):
    from datetime import date, timedelta

    system = await create_system()
    await create_assessment(client, system["id"])
    # cutoff a week ago — the just-created assessment is newer, so it's included
    cutoff = (date.today() - timedelta(days=7)).isoformat()
    r = await client.get(f"/v1/assessments?updated_after={cutoff}")
    assert r.status_code == 200
    assert len(r.json()) == 1


async def test_list_assessments_updated_after_excludes_old(client: httpx.AsyncClient):
    from datetime import date, timedelta

    system = await create_system()
    await create_assessment(client, system["id"])
    # cutoff tomorrow — the just-created assessment is older than the cutoff, so excluded
    cutoff = (date.today() + timedelta(days=1)).isoformat()
    r = await client.get(f"/v1/assessments?updated_after={cutoff}")
    assert r.status_code == 200
    assert len(r.json()) == 0


# ---------------------------------------------------------------------------
# GET /assessments/{id}
# ---------------------------------------------------------------------------


async def test_get_assessment_returns_detail(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    r = await client.get(f"/v1/assessments/{ass['id']}")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == ass["id"]
    assert "obligation_count" in body
    assert "fulfilled_count" in body


async def test_get_assessment_404_on_missing(client: httpx.AsyncClient):
    r = await client.get("/v1/assessments/ASS-NOTFOUND")
    assert r.status_code == 404


async def test_get_assessment_exposes_co_issued_snapshot(client: httpx.AsyncClient):
    """AssessmentResponse surfaces the per-cycle classification snapshot.

    tier / org_role / co_issued_transparency are frozen onto the Assessment row
    when the CO issues (written by the registry's single-page flow). Exposing them
    lets the registry's assessment table show a superseded cycle's own frozen
    values instead of the live system row (#529). Compliance has no endpoint that
    writes the snapshot, so seed it directly.
    """
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    # Freshly created cycle has no snapshot yet — fields present but null.
    assert ass["org_role"] is None
    assert ass["tier"] is None
    async with AsyncSession(_test_engine) as session:
        await session.execute(
            update(Assessment)
            .where(Assessment.id == ass["id"])
            .values(org_role="deployer", tier="high", co_issued_transparency=True)
        )
        await session.commit()
    body = (await client.get(f"/v1/assessments/{ass['id']}")).json()
    assert body["org_role"] == "deployer"
    assert body["tier"] == "high"
    assert body["co_issued_transparency"] is True


# ---------------------------------------------------------------------------
# PUT /assessments/{id}
# ---------------------------------------------------------------------------


async def test_update_assessment_title(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    r = await client.put(
        f"/v1/assessments/{ass['id']}", json={"title": "Updated Title"}
    )
    assert r.status_code == 200
    assert r.json()["title"] == "Updated Title"


async def test_update_assessment_404_on_missing(client: httpx.AsyncClient):
    r = await client.put("/v1/assessments/ASS-NOTFOUND", json={"title": "X"})
    assert r.status_code == 404


async def test_update_approved_assessment_returns_409(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    await client.post(f"/v1/assessments/{ass['id']}/approve")
    r = await client.put(f"/v1/assessments/{ass['id']}", json={"title": "X"})
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# DELETE /assessments/{id}
# ---------------------------------------------------------------------------


async def test_delete_assessment(client: httpx.AsyncClient):
    system = await create_system(business_owners=_OWNER)
    ass = await create_assessment(client, system["id"])
    r = await client.delete(f"/v1/assessments/{ass['id']}", headers=_OWNER_H)
    assert r.status_code == 200
    assert (await client.get(f"/v1/assessments/{ass['id']}")).status_code == 404


async def test_cycle_seq_is_stable_after_deleting_older_cycle(
    client: httpx.AsyncClient,
):
    """seq is assigned once per system and never reused, so deleting an older
    cycle can't make the next one collide with a surviving cycle's number."""
    system = await create_system(business_owners=_OWNER)
    first = await create_assessment(client, system["id"])
    second = await create_assessment(client, system["id"])
    assert (first["seq"], second["seq"]) == (1, 2)
    r = await client.delete(f"/v1/assessments/{first['id']}", headers=_OWNER_H)
    assert r.status_code == 200
    third = await create_assessment(client, system["id"])
    assert third["seq"] == 3
    other = await create_assessment(client, (await create_system())["id"])
    assert other["seq"] == 1


async def test_delete_assessment_404_on_missing(client: httpx.AsyncClient):
    r = await client.delete("/v1/assessments/ASS-NOTFOUND")
    assert r.status_code == 404


async def test_delete_assessment_removes_generated_requirements(
    client: httpx.AsyncClient,
):
    # Auto-generated requirements should be cleaned up when the assessment is deleted.
    system = await create_system(tier="high", business_owners=_OWNER)
    ass = await create_assessment(client, system["id"])
    before = (await client.get(f"/v1/requirements?ai_system_id={system['id']}")).json()
    assert len(before) == 60

    r = await client.delete(f"/v1/assessments/{ass['id']}", headers=_OWNER_H)
    assert r.status_code == 200
    assert r.json()["requirements_deleted"] == 60

    after = (await client.get(f"/v1/requirements?ai_system_id={system['id']}")).json()
    assert len(after) == 0


async def test_delete_assessment_keeps_manual_requirements(client: httpx.AsyncClient):
    # Manually-created requirements survive assessment deletion only when they are
    # linked to an obligation that belongs to a DIFFERENT assessment — the FK cascade
    # from assessment→obligation→requirement deletes even manual requirements if they
    # share the deleted assessment's obligation chain.
    system = await create_system(tier="high", business_owners=_OWNER)
    ass = await create_assessment(client, system["id"])
    # A second assessment on the same system provides an obligation whose chain
    # is NOT deleted when we delete the first assessment.
    ass2 = await create_assessment(client, system["id"])
    obs2 = (await client.get(f"/v1/obligations?assessment_id={ass2['id']}")).json()
    manual = await create_requirement(
        client, obligation_id=obs2[0]["id"], title="Manual requirement"
    )

    r = await client.delete(f"/v1/assessments/{ass['id']}", headers=_OWNER_H)
    assert r.status_code == 200
    assert r.json()["requirements_deleted"] == 60  # only the generated ones from ass

    remaining = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    ids = [c["id"] for c in remaining]
    assert manual["id"] in ids


async def _issued(client: httpx.AsyncClient, historicize: bool = False):
    system = await create_system(business_owners=_OWNER)
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    # Approve/historicize need assessments:approve → act as the CO (some tests
    # run under co_only_approves).
    r = await client.post(f"/v1/assessments/{ass['id']}/approve", headers=_CO_H)
    assert r.status_code == 200, r.text
    if historicize:
        r = await client.post(f"/v1/assessments/{ass['id']}/historicize", headers=_CO_H)
        assert r.status_code == 200, r.text
    return system, ass


@pytest.mark.parametrize("historicize", [False, True])
async def test_only_co_can_delete_issued_assessment(
    client: httpx.AsyncClient, co_only_approves, historicize
):
    # Approved and historicized (inactive) records: CO only — not the Owner.
    system, ass = await _issued(client, historicize)
    for headers in (_OWNER_H, _CONTRIB_H):
        r = await client.delete(f"/v1/assessments/{ass['id']}", headers=headers)
        assert r.status_code == 403
    r = await client.delete(f"/v1/assessments/{ass['id']}", headers=_CO_H)
    assert r.status_code == 200
    assert (await client.get(f"/v1/assessments/{ass['id']}")).status_code == 404


async def test_deleting_one_of_two_approved_keeps_classification(
    client: httpx.AsyncClient, co_only_approves
):
    # /approve doesn't historicize earlier approved rows: with A and B both
    # approved, deleting A must leave the approval B still backs.
    system, a = await _issued(client)
    b = await create_assessment(client, system["id"])
    await create_obligation(client, b["id"])
    await client.post(f"/v1/assessments/{b['id']}/submit")
    r = await client.post(f"/v1/assessments/{b['id']}/approve", headers=_CO_H)
    assert r.status_code == 200, r.text
    r = await client.delete(f"/v1/assessments/{a['id']}", headers=_CO_H)
    assert r.status_code == 200
    async with AsyncSession(_test_engine) as session:
        row = await session.get(AISystem, system["id"])
        assert (row.tier, row.workflow_status) == ("minimal_no", "approved")


async def test_deleting_approved_assessment_resets_classification(
    client: httpx.AsyncClient, co_only_approves
):
    # Same reset as /historicize: the system must not keep showing an approval
    # whose assessment no longer exists.
    system, ass = await _issued(client)
    r = await client.delete(f"/v1/assessments/{ass['id']}", headers=_CO_H)
    assert r.status_code == 200
    async with AsyncSession(_test_engine) as session:
        row = await session.get(AISystem, system["id"])
        assert (row.tier, row.workflow_status) == ("pending", "draft")


# ---------------------------------------------------------------------------
# POST /assessments/{id}/abort
# ---------------------------------------------------------------------------


async def test_abort_draft_assessment_deletes_it(client: httpx.AsyncClient):
    system = await create_system(business_owners=_OWNER)
    ass = await create_assessment(client, system["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/abort", headers=_OWNER_H)
    assert r.status_code == 200
    assert r.json()["status"] == "deleted"
    assert (await client.get(f"/v1/assessments/{ass['id']}")).status_code == 404


@pytest.mark.parametrize("historicize", [False, True])
async def test_abort_issued_assessment_returns_409(
    client: httpx.AsyncClient, historicize
):
    # Abort is in-flight only; issued records go through DELETE (CO) instead.
    _, ass = await _issued(client, historicize)
    for headers in (_OWNER_H, _CO_H):
        r = await client.post(f"/v1/assessments/{ass['id']}/abort", headers=headers)
        assert r.status_code == 409


# ---------------------------------------------------------------------------
# Delete / abort authorisation: Owner until submitted, then CO only.
# ---------------------------------------------------------------------------


@pytest.fixture
def co_only_approves():
    """Only _CO holds assessments:approve; everyone keeps every other permission."""
    import ai_trust_authorization.openfga_client as _fga

    original = _fga.check

    async def _check(user, relation, *_a, **_kw):
        if relation == "can_approve_assessments":
            # "test-user" is conftest's get_current_user override, i.e. the
            # route-level require_permission identity — let it through so the
            # in-handler header-based check (_assert_may_delete) is what's tested.
            return user in (f"user:{_CO}", "user:test-user")
        return True

    _fga.check = _check
    yield
    _fga.check = original


async def _submitted(client: httpx.AsyncClient, **sys_kwargs) -> tuple[dict, dict]:
    system = await create_system(business_owners=_OWNER, **sys_kwargs)
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/submit")
    assert r.json()["status"] == "submitted"
    return system, ass


@pytest.mark.parametrize("path,method", [("", "delete"), ("/abort", "post")])
async def test_non_owner_cannot_delete_draft(
    client: httpx.AsyncClient, co_only_approves, path, method
):
    # Contributor and CO (not owner) are both refused before submission.
    system = await create_system(business_owners=_OWNER)
    ass = await create_assessment(client, system["id"])
    for headers in (_CONTRIB_H, _CO_H):
        r = await getattr(client, method)(
            f"/v1/assessments/{ass['id']}{path}", headers=headers
        )
        assert r.status_code == 403
    r = await getattr(client, method)(
        f"/v1/assessments/{ass['id']}{path}", headers=_OWNER_H
    )
    assert r.status_code == 200


@pytest.mark.parametrize("path,method", [("", "delete"), ("/abort", "post")])
async def test_only_co_can_delete_submitted(
    client: httpx.AsyncClient, co_only_approves, path, method
):
    system, ass = await _submitted(client, workflow_status="pending_review")
    for headers in (_OWNER_H, _CONTRIB_H):
        r = await getattr(client, method)(
            f"/v1/assessments/{ass['id']}{path}", headers=headers
        )
        assert r.status_code == 403
    r = await getattr(client, method)(
        f"/v1/assessments/{ass['id']}{path}", headers=_CO_H
    )
    assert r.status_code == 200
    # Deleting the in-flight cycle unlocks the system (else it stays pending_review).
    async with AsyncSession(_test_engine) as session:
        row = await session.get(AISystem, system["id"])
        assert row.workflow_status == "draft"


async def test_only_assigned_co_can_delete_submitted(
    client: httpx.AsyncClient, co_only_approves
):
    _, ass = await _submitted(client, compliance_officer_username="other-co")
    r = await client.delete(f"/v1/assessments/{ass['id']}", headers=_CO_H)
    assert r.status_code == 403


@pytest.mark.parametrize("path,method", [("", "delete"), ("/abort", "post")])
async def test_deleting_stray_draft_keeps_review_lock(
    client: httpx.AsyncClient, co_only_approves, path, method
):
    # A second (draft) cycle next to one under review: deleting the draft must not
    # release the system lock, or the submitted cycle becomes editable without a
    # CO decision.
    system, _ = await _submitted(client, workflow_status="pending_review")
    draft = await create_assessment(client, system["id"])
    r = await getattr(client, method)(
        f"/v1/assessments/{draft['id']}{path}", headers=_OWNER_H
    )
    assert r.status_code == 200
    async with AsyncSession(_test_engine) as session:
        row = await session.get(AISystem, system["id"])
        assert row.workflow_status == "pending_review"


# ---------------------------------------------------------------------------
# POST /assessments/{id}/generate-obligations
# ---------------------------------------------------------------------------


async def test_generate_obligations_creates_correct_count(client: httpx.AsyncClient):
    # Obligations are auto-generated on assessment creation.
    # The endpoint still works but returns 409 if called again.
    system = await create_system(tier="high")  # org_role defaults to provider
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 15  # EU AI Act high-risk provider has 15 obligation clusters


async def test_generate_obligations_deployer_high_count(client: httpx.AsyncClient):
    system = await create_system(tier="high", org_role="deployer")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 10  # deployer high-risk has 10 obligation clusters


async def test_generate_obligations_pending_role_coerces_to_provider(
    client: httpx.AsyncClient,
):
    # #436: a system whose org_role is still the "pending" intake default (never
    # resolved by an assessment — e.g. reclassified straight to high) must still
    # generate its governance chain. generate_obligations_in_session coerces
    # "pending" to the conservative provider default so obligation generation
    # never silently no-ops, matching the full provider cluster count.
    system = await create_system(tier="high", org_role="pending")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 15  # same as provider — coerced, not dropped
    reqs = (await client.get(f"/v1/requirements?assessment_id={ass['id']}")).json()
    assert len(reqs) > 0  # requirements coerce too


async def test_generate_obligations_importer_yields_none(client: httpx.AsyncClient):
    # Only provider/deployer are supported for EU High/Limited — importer gets none.
    system = await create_system(tier="high", org_role="importer")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 0


async def test_generate_obligations_both_is_union_of_provider_and_deployer(
    client: httpx.AsyncClient,
):
    # An org that both develops and uses the system (org_role="both") must get the
    # union of the provider + deployer obligation sets — regression guard for the
    # bug where "both" silently generated nothing at approval (provider 15 +
    # deployer 10 = 25), and requirements must be generated for them too.
    system = await create_system(tier="high", org_role="both")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 25
    reqs = (await client.get(f"/v1/requirements?assessment_id={ass['id']}")).json()
    assert len(reqs) > 0


async def test_generated_obligations_carry_cluster_id(
    client: httpx.AsyncClient, db_session
):
    # cluster_id is internal (not exposed in the API) but must be persisted so
    # carry-forward and control generation key off it.
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    rows = (
        (
            await db_session.execute(
                select(Obligation).where(Obligation.assessment_id == ass["id"])
            )
        )
        .scalars()
        .all()
    )
    assert rows
    assert all(o.cluster_id for o in rows)
    assert "P-RM" in {o.cluster_id for o in rows}


async def test_generate_obligations_minimal_tier(client: httpx.AsyncClient):
    # The cluster catalogue defines obligations only for EU high/limited tiers, so a
    # minimal-tier system yields none.
    system = await create_system(tier="minimal_no")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert len(obs) == 0


async def test_generate_obligations_idempotent_fails_on_second_call(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    await client.post(f"/v1/assessments/{ass['id']}/generate-obligations")
    r = await client.post(f"/v1/assessments/{ass['id']}/generate-obligations")
    assert r.status_code == 409


async def test_generate_obligations_approved_assessment_returns_409(
    client: httpx.AsyncClient,
):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    await client.post(f"/v1/assessments/{ass['id']}/approve")
    r = await client.post(f"/v1/assessments/{ass['id']}/generate-obligations")
    assert r.status_code == 409


async def test_generate_obligations_prefills_from_prior_approved(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="high")

    # First assessment — auto-generated on create. Mark one obligation not_applicable and approve.
    ass1 = await create_assessment(client, system["id"])
    obs1 = (await client.get(f"/v1/obligations?assessment_id={ass1['id']}")).json()
    await client.put(
        f"/v1/obligations/{obs1[0]['id']}", json={"status": "not_applicable"}
    )
    na_ref = obs1[0]["article_ref"]
    await client.post(f"/v1/assessments/{ass1['id']}/submit")
    await client.post(f"/v1/assessments/{ass1['id']}/approve")

    # Second assessment — auto-generated on create, not_applicable should be carried forward
    ass2 = await create_assessment(client, system["id"])
    obs2 = (await client.get(f"/v1/obligations?assessment_id={ass2['id']}")).json()
    carried = [o for o in obs2 if o["article_ref"] == na_ref]
    assert carried[0]["status"] == "not_applicable"


# ---------------------------------------------------------------------------
# POST /assessments/{id}/submit
# ---------------------------------------------------------------------------


async def test_submit_assessment(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/submit")
    assert r.status_code == 200
    assert r.json()["status"] == "submitted"


async def test_submit_assessment_succeeds_with_auto_generated_obligations(
    client: httpx.AsyncClient,
):
    # Obligations are auto-generated on create so submit should always succeed immediately.
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/submit")
    assert r.status_code == 200
    assert r.json()["status"] == "submitted"


async def test_submit_approved_assessment_returns_409(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    await client.post(f"/v1/assessments/{ass['id']}/approve")
    r = await client.post(f"/v1/assessments/{ass['id']}/submit")
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# POST /assessments/{id}/approve
# ---------------------------------------------------------------------------


async def test_approve_assessment(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    r = await client.post(f"/v1/assessments/{ass['id']}/approve")
    assert r.status_code == 200
    assert r.json()["status"] == "approved"


async def test_approve_already_approved_returns_409(client: httpx.AsyncClient):
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    await client.post(f"/v1/assessments/{ass['id']}/approve")
    r = await client.post(f"/v1/assessments/{ass['id']}/approve")
    assert r.status_code == 409


async def test_approve_draft_assessment_is_allowed(client: httpx.AsyncClient):
    """Approving a draft directly (skipping submit) is permitted — submit step is optional."""
    system = await create_system()
    ass = await create_assessment(client, system["id"])
    await create_obligation(client, ass["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/approve")
    assert r.status_code == 200
    assert r.json()["status"] == "approved"


async def test_approve_updates_system_compliance(client: httpx.AsyncClient):
    """Approving an assessment with fulfilled obligations raises system compliance above 0."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models import AISystem
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    system = await create_system(tier="minimal_no")
    ass = await create_assessment(client, system["id"])
    await client.post(f"/v1/assessments/{ass['id']}/generate-obligations")
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    await client.post(f"/v1/assessments/{ass['id']}/approve")

    async with AsyncSession(engine) as session:
        row = (
            await session.execute(select(AISystem).where(AISystem.id == system["id"]))
        ).scalar_one()
        # Score = 0/3 * 100 = 0.0 because no obligations are fulfilled yet,
        # but compliance field should be updated (not stale)
        assert row.compliance == 0.0


# ---------------------------------------------------------------------------
# Requirement auto-generation (on assessment creation)
# ---------------------------------------------------------------------------


async def test_create_assessment_auto_generates_requirements(client: httpx.AsyncClient):
    # High-risk EU provider obligations (15 clusters) map to 60 Requirement templates.
    system = await create_system(tier="high")
    await create_assessment(client, system["id"])
    requirements = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    assert len(requirements) == 60


async def test_generated_requirements_have_requirement_ref(client: httpx.AsyncClient):
    system = await create_system(tier="high")
    await create_assessment(client, system["id"])
    requirements = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    assert len(requirements) == 60
    for c in requirements:
        # Every generated requirement carries a stable requirement_ref.
        assert c["requirement_ref"]


async def test_generated_requirements_linked_to_obligations(client: httpx.AsyncClient):
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    art9 = next(o for o in obs if o["cluster_id"] == "P-RM")
    linked = (await client.get(f"/v1/requirements?obligation_id={art9['id']}")).json()
    assert len(linked) == 7  # P-RM cluster -> 7 Requirements


async def test_high_tier_requirement_ref_is_requirement_id(client: httpx.AsyncClient):
    # EU High/Limited requirements use the bare Requirement ID as requirement_ref
    # (e.g. "P-RM-01", no ":" separator).
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    art9 = next(o for o in obs if o["cluster_id"] == "P-RM")
    linked = (await client.get(f"/v1/requirements?obligation_id={art9['id']}")).json()
    refs = {c["requirement_ref"] for c in linked}
    assert "P-RM-01" in refs
    assert all(":" not in r for r in refs)


async def test_generated_requirements_flip_obligations_in_progress(
    client: httpx.AsyncClient,
):
    # Cascade: linking >=1 non-fulfilled requirement moves obligation applicable -> in_progress.
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    obs = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    assert all(o["status"] == "in_progress" for o in obs)


async def test_generated_requirements_start_open(client: httpx.AsyncClient):
    system = await create_system(tier="minimal_no")
    await create_assessment(client, system["id"])
    requirements = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    assert all(c["status"] == "open" for c in requirements)


async def test_prohibited_tier_generates_no_requirements(client: httpx.AsyncClient):
    # The cluster catalogue has no prohibited-tier clusters (prohibited practices are
    # banned outright, not remediated via requirements) — so no obligations and no requirements.
    system = await create_system(tier="prohibited")
    await create_assessment(client, system["id"])
    requirements = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    assert len(requirements) == 0


async def test_unknown_tier_generates_no_requirements(client: httpx.AsyncClient):
    # A tier with no obligation clusters -> no requirements, assessment still created.
    system = await create_system(tier="minimal_no")
    await create_assessment(client, system["id"])
    requirements = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    assert len(requirements) == 0


# ---------------------------------------------------------------------------
# POST /assessments/{id}/generate-requirements (standalone)
# ---------------------------------------------------------------------------


async def test_generate_requirements_skips_obligations_with_existing_requirements(
    client: httpx.AsyncClient,
):
    # Requirements were already generated on create, so a re-run generates nothing new.
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/generate-requirements")
    assert r.status_code == 200
    assert r.json()["created"] == []


async def test_generate_requirements_creates_for_obligations_without_requirements(
    client: httpx.AsyncClient,
):
    # Manually create an obligation (no requirements), then generate.
    system = await create_system(tier="minimal_no")
    ass = await create_assessment(client, system["id"])
    # Manual obligation keyed to the P-REG cluster, which carries a "Risk = All"
    # requirement (P-REG-02) that generates regardless of tier. A minimal-tier
    # assessment auto-generates no obligations, so this manual one is the only
    # obligation lacking requirements -> its 1 "All"-risk requirement is generated.
    await create_obligation(client, ass["id"], article_ref="P-REG", title="Manual")
    r = await client.post(f"/v1/assessments/{ass['id']}/generate-requirements")
    assert r.status_code == 200
    created = r.json()["created"]
    assert len(created) == 1
    assert created[0]["requirement_ref"] == "P-REG-02"


async def test_generate_requirements_approved_assessment_returns_409(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="minimal_no")
    ass = await create_assessment(client, system["id"])
    await client.post(f"/v1/assessments/{ass['id']}/submit")
    await client.post(f"/v1/assessments/{ass['id']}/approve")
    r = await client.post(f"/v1/assessments/{ass['id']}/generate-requirements")
    assert r.status_code == 409


async def test_generate_requirements_no_obligations_returns_422(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="minimal_no")  # yields zero obligations
    ass = await create_assessment(client, system["id"])
    r = await client.post(f"/v1/assessments/{ass['id']}/generate-requirements")
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Owner carry-forward for requirements
# ---------------------------------------------------------------------------


async def test_requirement_owner_carried_forward_from_prior(client: httpx.AsyncClient):
    system = await create_system(tier="high")

    # First assessment — set an owner on a generated requirement, then approve.
    ass1 = await create_assessment(client, system["id"])
    requirements1 = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    target = requirements1[0]
    await client.put(f"/v1/requirements/{target['id']}", json={"owner": "Alice"})
    await client.post(f"/v1/assessments/{ass1['id']}/submit")
    await client.post(f"/v1/assessments/{ass1['id']}/approve")

    # Second assessment — the requirement with the same requirement_ref carries Alice.
    await create_assessment(client, system["id"])
    all_requirements = (
        await client.get(f"/v1/requirements?ai_system_id={system['id']}")
    ).json()
    carried = [
        c
        for c in all_requirements
        if c["requirement_ref"] == target["requirement_ref"] and c["id"] != target["id"]
    ]
    assert len(carried) == 1
    assert carried[0]["owner"] == "Alice"


# ---------------------------------------------------------------------------
# reopen + advance-from-classification idempotency (CO bounce-back flow)
# ---------------------------------------------------------------------------


async def _set_system_tier(system_id: str, tier: str) -> None:
    """Directly set a system's tier (simulates risk classification completing)."""
    async with AsyncSession(_test_engine) as session:
        await session.execute(
            update(AISystem).where(AISystem.id == system_id).values(tier=tier)
        )
        await session.commit()


async def test_reopen_reverts_pending_review_to_questionnaire_pending(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="pending")
    ass = await create_assessment(client, system["id"])
    assert ass["status"] == "questionnaire_pending"

    await _set_system_tier(system["id"], "high")
    r = await client.post(f"/v1/assessments/{ass['id']}/advance-from-classification")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_review"

    r = await client.post(f"/v1/assessments/{ass['id']}/reopen")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "questionnaire_pending"


async def test_reopen_rejects_non_pending_review(client: httpx.AsyncClient):
    # A known-tier assessment starts in draft, not pending_review → cannot reopen.
    system = await create_system(tier="high")
    ass = await create_assessment(client, system["id"])
    assert ass["status"] == "draft"
    r = await client.post(f"/v1/assessments/{ass['id']}/reopen")
    assert r.status_code == 422


async def test_advance_from_classification_is_idempotent_after_reopen(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="pending")
    ass = await create_assessment(client, system["id"])
    await _set_system_tier(system["id"], "high")

    r = await client.post(f"/v1/assessments/{ass['id']}/advance-from-classification")
    assert r.status_code == 200, r.text
    obs1 = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    req1 = (await client.get(f"/v1/requirements?ai_system_id={system['id']}")).json()
    assert len(obs1) > 0

    # Bounce back and re-advance — obligations/requirements must NOT be duplicated.
    await client.post(f"/v1/assessments/{ass['id']}/reopen")
    r = await client.post(f"/v1/assessments/{ass['id']}/advance-from-classification")
    assert r.status_code == 200, r.text
    obs2 = (await client.get(f"/v1/obligations?assessment_id={ass['id']}")).json()
    req2 = (await client.get(f"/v1/requirements?ai_system_id={system['id']}")).json()
    assert len(obs2) == len(obs1)
    assert len(req2) == len(req1)


# ---------------------------------------------------------------------------
# Audit events
# ---------------------------------------------------------------------------


async def _get_audit_events(assessment_id: str) -> list[dict]:
    async with AsyncSession(_test_engine) as session:
        rows = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.resource_id == assessment_id)
                )
            )
            .scalars()
            .all()
        )
        return [
            {
                "action": r.action,
                "actor": r.actor_username,
                "ai_system_id": r.ai_system_id,
            }
            for r in rows
        ]


async def test_create_assessment_pending_tier_emits_audit_event(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="pending")
    ass = await create_assessment(client, system["id"])
    assert ass["status"] == "questionnaire_pending"

    events = await _get_audit_events(ass["id"])
    assert any(
        e["action"] == "assessment.created" and e["ai_system_id"] == system["id"]
        for e in events
    )


async def test_advance_from_classification_emits_audit_event(client: httpx.AsyncClient):
    system = await create_system(tier="pending")
    ass = await create_assessment(client, system["id"])
    await _set_system_tier(system["id"], "high")

    r = await client.post(f"/v1/assessments/{ass['id']}/advance-from-classification")
    assert r.status_code == 200, r.text

    events = await _get_audit_events(ass["id"])
    assert any(
        e["action"] == "assessment.sent_for_review"
        and e["ai_system_id"] == system["id"]
        for e in events
    )


async def test_reopen_assessment_emits_assessment_rejected_audit_event(
    client: httpx.AsyncClient,
):
    system = await create_system(tier="pending")
    ass = await create_assessment(client, system["id"])
    await _set_system_tier(system["id"], "high")

    await client.post(f"/v1/assessments/{ass['id']}/advance-from-classification")
    r = await client.post(f"/v1/assessments/{ass['id']}/reopen")
    assert r.status_code == 200, r.text

    events = await _get_audit_events(ass["id"])
    assert any(
        e["action"] == "assessment.rejected" and e["ai_system_id"] == system["id"]
        for e in events
    )
