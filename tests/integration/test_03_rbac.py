"""
IT-05: auditor cannot write systems (registry).
IT-06: ai_engineer cannot approve evidence (compliance).
IT-07: platform_administrator cannot read assessments.
IT-08: Admin stats endpoint calls users backend and returns user/role counts.
IT-20: AI Engineer can write systems (positive).
IT-21: Business Owner can write systems (positive).
IT-22: AI Engineer can start an assessment (positive).
IT-23: Business Owner can start an assessment (positive).
IT-24: Assignee can unassign themselves within an assessment.
IT-25: Person who assigned others can unassign those assignees.
IT-26: CO (any systems:approve holder) can return an assessment to the owner.
IT-27: CO can confirm and finish (issue) an assessment.
"""

from __future__ import annotations

import asyncio
import json as _json
import time

import httpx
import pytest

from conftest import (
    ADMIN_HEADERS,
    TEST_USER_HEADERS,
    register_system,
    create_assessment,
    assign_role,
    _headers,
    _created_systems,
)

_MULTISELECT_KEYS = {"Scope_2", "Prohibited_1", "High_Risk_1", "High_Risk_2"}
_SCALAR_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT", "NOT_APPLICABLE"}
_ARRAY_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT"}


def _is_confirmable(q: dict) -> bool:
    """Mirror the backend's _has_confirmable_answer — only overwrite sentinel/null answers.

    Real AI answers with concrete confidence MUST NOT be overwritten: doing so
    changes them from the AI original, triggering Rule C (_changed_from_ai=True)
    which requires a comment before confirming, causing a 422 on /confirm.
    """
    ans = q.get("answer")
    if not ans or not str(ans).strip():
        return False
    s = str(ans).strip()
    if s in _SCALAR_SENTINELS:
        return False
    if s.startswith("["):
        try:
            items = [v for v in _json.loads(s) if isinstance(v, str)]
            return any(v.strip() and v.strip() not in _ARRAY_SENTINELS for v in items)
        except (ValueError, TypeError):
            return False
    return True


async def _wait_for_prefill(registry: httpx.AsyncClient, base: str) -> None:
    """Poll GET /state until prefill_pending is False.

    The stub prefill runs as a background task; _on_batch may overwrite a
    manually-set answer with NOT_ENOUGH_INFORMATION if we don't wait.
    """
    deadline = time.time() + 30
    while time.time() < deadline:
        r = await registry.get(f"{base}/state", headers=TEST_USER_HEADERS)
        assert r.status_code == 200, f"get state: {r.text}"
        if not r.json().get("prefill_pending"):
            return
        await asyncio.sleep(1)


async def _confirm_all_questions(registry: httpx.AsyncClient, system_id: str) -> None:
    """Confirm all questions after waiting for prefill.

    Only overwrites sentinel/null answers — real AI answers are confirmed as-is
    to avoid triggering the mandatory-comment gate (Rule C). Re-fetches state each
    pass to handle appliesWhen gating."""
    base = f"/v1/systems/{system_id}/assessment"
    await _wait_for_prefill(registry, base)
    for _ in range(10):
        state_r = await registry.get(f"{base}/state", headers=TEST_USER_HEADERS)
        assert state_r.status_code == 200, f"get state: {state_r.text}"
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
                ans_r = await registry.post(
                    f"{base}/questions/{qkey}/answer",
                    json={"answer": answer},
                    headers=TEST_USER_HEADERS,
                )
                if ans_r.status_code == 422:
                    continue  # gated by appliesWhen; skip
                assert ans_r.status_code == 200, f"answer {qkey}: {ans_r.text}"
            conf_r = await registry.post(
                f"{base}/questions/{qkey}/confirm",
                headers=TEST_USER_HEADERS,
            )
            assert conf_r.status_code == 200, f"confirm {qkey}: {conf_r.text}"
            progressed = True
        if not progressed:
            break


# ---------------------------------------------------------------------------
# IT-05
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auditor_cannot_write_systems(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    test_user = "it-test-auditor"
    await assign_role(users, test_user, "auditor")

    r = await registry.post(
        "/v1/intake",
        json={"name": "Auditor Attempt", "assignee_username": test_user},
        headers=_headers(test_user),
    )
    assert r.status_code == 403, (
        f"auditor should get 403 on POST /v1/intake, got {r.status_code}: {r.text}"
    )


# ---------------------------------------------------------------------------
# IT-06
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ai_engineer_cannot_approve_evidence(
    registry: httpx.AsyncClient,
    compliance: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    engineer = "it-test-engineer"
    await assign_role(users, engineer, "ai_engineer")

    # Admin creates system + assessment + evidence. Use high tier so obligations
    # and requirements are generated (minimal tier yields no EU AI Act obligations).
    system = await register_system(registry, tier="high")
    await create_assessment(compliance, system["id"])

    reqs = await compliance.get(
        "/v1/requirements",
        params={"ai_system_id": system["id"]},
        headers=TEST_USER_HEADERS,
    )
    req_list = reqs.json()
    assert req_list, (
        "No requirements generated for high tier — check obligation templates"
    )
    req_id = req_list[0]["id"]

    ev_r = await compliance.post(
        "/v1/evidence",
        data={
            "title": "Engineer approval attempt",
            "evidence_type": "document",
            "requirement_ids": req_id,
        },
        headers=TEST_USER_HEADERS,
    )
    ev_id = ev_r.json()["id"]

    # Engineer tries to approve
    r = await compliance.post(
        f"/v1/evidence/{ev_id}/approve",
        headers=_headers(engineer),
    )
    assert r.status_code == 403, (
        f"ai_engineer should get 403 on evidence approve, got {r.status_code}: {r.text}"
    )


# ---------------------------------------------------------------------------
# IT-07
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_platform_administrator_cannot_read_assessments(
    compliance: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    admin_user = "it-test-platform-admin"
    await assign_role(users, admin_user, "platform_administrator")

    r = await compliance.get(
        "/v1/assessments",
        headers=_headers(admin_user),
    )
    assert r.status_code == 403, (
        f"platform_administrator should get 403 on GET /v1/assessments, "
        f"got {r.status_code}: {r.text}"
    )


# ---------------------------------------------------------------------------
# IT-08
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_stats_calls_users_backend(admin: httpx.AsyncClient):
    r = await admin.get("/v1/stats", headers=ADMIN_HEADERS)
    assert r.status_code == 200, (
        f"GET /v1/stats returned {r.status_code}: {r.text} — "
        f"admin→users internal HTTP call may be broken (check USERS_BACKEND_URL)"
    )
    body = r.json()
    assert body.get("user_count", 0) >= 1, (
        f"Expected at least 1 user (bootstrap admin), got user_count={body.get('user_count')}"
    )
    assert body.get("role_count", 0) >= 1, (
        f"Expected at least 1 role, got role_count={body.get('role_count')}"
    )


# ---------------------------------------------------------------------------
# IT-20 / IT-21 — positive write access
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,username",
    [
        ("ai_engineer", "it-rbac-engineer-write"),
        ("business_owner", "it-rbac-bo-write"),
    ],
)
async def test_role_can_write_systems(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
    role: str,
    username: str,
):
    await assign_role(users, username, role)

    r = await registry.post(
        "/v1/intake",
        json={
            "name": f"RBAC Write Test ({role})",
            "assignee_username": username,
            "intended_purpose": "RBAC positive write test",
        },
        headers=_headers(username),
    )
    assert r.status_code == 201, (
        f"{role} should be able to POST /v1/intake (201), got {r.status_code}: {r.text}"
    )
    system_id = r.json().get("system", r.json()).get("id")
    assert system_id, "No system id in response"
    # Track for cleanup with the correct owner — only the owner can delete the system.
    _created_systems.append((system_id, username))


# ---------------------------------------------------------------------------
# IT-22 / IT-23 — positive assessment start
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,username",
    [
        ("ai_engineer", "it-rbac-engineer-assess"),
        ("business_owner", "it-rbac-bo-assess"),
    ],
)
async def test_role_can_start_assessment(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
    role: str,
    username: str,
):
    await assign_role(users, username, role)

    # Register a system as that user.
    reg_r = await registry.post(
        "/v1/intake",
        json={
            "name": f"RBAC Assess Test ({role})",
            "assignee_username": username,
            "intended_purpose": "RBAC positive assessment test",
        },
        headers=_headers(username),
    )
    assert reg_r.status_code == 201, reg_r.text
    system_id = reg_r.json().get("system", reg_r.json()).get("id")
    # Track for cleanup with the correct owner — only the owner can delete the system.
    _created_systems.append((system_id, username))

    # Open (start) the assessment.
    open_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/open",
        json={},
        headers=_headers(username),
    )
    assert open_r.status_code == 200, (
        f"{role} should be able to open an assessment (200), "
        f"got {open_r.status_code}: {open_r.text}"
    )
    assert open_r.json().get("workflow_status") == "draft", (
        f"Expected workflow_status=draft after open, got: {open_r.json().get('workflow_status')}"
    )


# ---------------------------------------------------------------------------
# IT-24 — assignee can unassign themselves
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assignee_can_unassign_themselves(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    assignee = "it-rbac-self-unassign"
    await assign_role(users, assignee, "ai_engineer")

    system = await register_system(
        registry,
        name="Self-Unassign IT Test",
        **{"contributors": [assignee]},
    )
    system_id = system["id"]

    # Open assessment and pick a question.
    open_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/open",
        json={},
        headers=TEST_USER_HEADERS,
    )
    assert open_r.status_code == 200, open_r.text
    question_key = open_r.json()["questions"][0]["question_key"]

    # Owner assigns the question to the contributor.
    await registry.post(
        f"/v1/systems/{system_id}/assessment/questions/{question_key}/assign",
        json={"assignee_username": assignee},
        headers=TEST_USER_HEADERS,
    )

    # Assignee unassigns themselves.
    r = await registry.delete(
        f"/v1/systems/{system_id}/assessment/questions/{question_key}/assign",
        headers=_headers(assignee),
    )
    assert r.status_code == 204, (
        f"Assignee should be able to unassign themselves (204), "
        f"got {r.status_code}: {r.text}"
    )


# ---------------------------------------------------------------------------
# IT-25 — owner (assigner) can unassign others
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assigner_can_unassign_others(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    assignee = "it-rbac-owner-unassign"
    await assign_role(users, assignee, "ai_engineer")

    system = await register_system(
        registry,
        name="Owner-Unassign IT Test",
        **{"contributors": [assignee]},
    )
    system_id = system["id"]

    open_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/open",
        json={},
        headers=TEST_USER_HEADERS,
    )
    assert open_r.status_code == 200, open_r.text
    question_key = open_r.json()["questions"][0]["question_key"]

    # Owner assigns to contributor.
    await registry.post(
        f"/v1/systems/{system_id}/assessment/questions/{question_key}/assign",
        json={"assignee_username": assignee},
        headers=TEST_USER_HEADERS,
    )

    # Owner (who assigned) unassigns.
    r = await registry.delete(
        f"/v1/systems/{system_id}/assessment/questions/{question_key}/assign",
        headers=TEST_USER_HEADERS,
    )
    assert r.status_code == 204, (
        f"Owner should be able to unassign an assignee (204), "
        f"got {r.status_code}: {r.text}"
    )


# ---------------------------------------------------------------------------
# IT-26 — CO can return (reject) an assessment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_co_can_return_assessment_to_owner(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    """Any user with systems:approve (CO role) can return a pending_review assessment."""
    co_user = "it-rbac-co-return"
    await assign_role(users, co_user, "ai_compliance_officer")

    system = await register_system(registry, name="CO Return RBAC Test")
    system_id = system["id"]

    # Owner confirms all and submits.
    await registry.post(
        f"/v1/systems/{system_id}/assessment/open",
        json={},
        headers=TEST_USER_HEADERS,
    )
    await _confirm_all_questions(registry, system_id)
    await registry.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=TEST_USER_HEADERS
    )
    sub_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "ready"},
        headers=TEST_USER_HEADERS,
    )
    assert (
        sub_r.status_code == 200 and sub_r.json()["workflow_status"] == "pending_review"
    )

    # CO returns the assessment.
    reject_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/reject",
        json={"note": "Needs more detail on data sources."},
        headers=_headers(co_user),
    )
    assert reject_r.status_code == 200, (
        f"CO should be able to return assessment (200), "
        f"got {reject_r.status_code}: {reject_r.text}"
    )
    assert reject_r.json()["workflow_status"] == "returned"


# ---------------------------------------------------------------------------
# IT-27 — CO can issue (approve) an assessment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_co_can_issue_classification(
    registry: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    """Any user with systems:approve (CO role) can issue the final classification."""
    co_user = "it-rbac-co-issue"
    await assign_role(users, co_user, "ai_compliance_officer")

    system = await register_system(registry, name="CO Issue RBAC Test")
    system_id = system["id"]

    # Owner confirms all and submits.
    await registry.post(
        f"/v1/systems/{system_id}/assessment/open",
        json={},
        headers=TEST_USER_HEADERS,
    )
    await _confirm_all_questions(registry, system_id)
    await registry.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=TEST_USER_HEADERS
    )
    sub_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "ready"},
        headers=TEST_USER_HEADERS,
    )
    assert sub_r.status_code == 200

    # CO confirms all questions then issues.
    state_r = await registry.get(
        f"/v1/systems/{system_id}/assessment/state",
        headers=_headers(co_user),
    )
    all_keys = [q["question_key"] for q in state_r.json().get("questions", [])]
    await registry.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {}, "confirmed_keys": all_keys},
        headers=_headers(co_user),
    )

    issue_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "minimal_no", "org_role": "provider", "confirmed": True},
        headers=_headers(co_user),
    )
    assert issue_r.status_code == 200, (
        f"CO should be able to issue classification (200), "
        f"got {issue_r.status_code}: {issue_r.text}"
    )
    assert issue_r.json()["workflow_status"] == "approved"
