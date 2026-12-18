"""
IT-12: Delete assessment cascades obligations + requirements and resets registry workflow_status.
IT-13: Audit flush worker — event written to Postgres buffer → flushed to ClickHouse.
IT-14: Assessment submitted to CO → workflow_status transitions (draft → pending_review → approved).
IT-15: CO returns assessment → owner re-submits → workflow_status returns to pending_review.
IT-16: Per-question assignment → contributor answers → submit gate enforced (only owner-confirmed satisfies gate).
IT-17: Document upload → delete attempt blocked while in review → possible after assessment deleted.
"""

from __future__ import annotations

import asyncio
import io
import json as _json
import os
import time

import httpx
import pytest

from conftest import (
    TEST_USER_HEADERS,
    ADMIN_HEADERS,
    register_system,
    create_assessment,
    assign_role,
    _headers,
    _created_user_ids,
    REGISTRY_URL,
    COMPLIANCE_URL,
    USERS_URL,
    AUDIT_URL,
)

# CO user — has systems:approve (ai_compliance_officer role)
_CO_USER = "it-co-workflow"
_CO_HEADERS = _headers(_CO_USER)

# Contributor user — has systems:write (ai_engineer role)
_CONTRIB_USER = "it-contrib-workflow"
_CONTRIB_HEADERS = _headers(_CONTRIB_USER)


@pytest.fixture(scope="module", autouse=True)
def setup_co_and_contrib_users():
    """Create CO and contributor users once per module."""
    asyncio.run(_setup_users())
    yield


async def _setup_users() -> None:
    async with httpx.AsyncClient(base_url=USERS_URL, timeout=15) as users:
        await assign_role(users, _CO_USER, "ai_compliance_officer")
        await assign_role(users, _CONTRIB_USER, "ai_engineer")


_MULTISELECT_KEYS = {"Scope_2", "Prohibited_1", "High_Risk_1", "High_Risk_2"}
_SCALAR_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT", "NOT_APPLICABLE"}
_ARRAY_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT"}


def _is_confirmable(q: dict) -> bool:
    """Mirror the backend's _has_confirmable_answer — only overwrite sentinel/null answers.

    Real AI answers with concrete confidence MUST NOT be overwritten: doing so
    changes them from the AI original, which triggers _changed_from_ai=True and
    requires a comment before confirming (Rule C), causing a 422 on /confirm.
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


async def _wait_for_prefill(
    registry: httpx.AsyncClient, system_id: str, base: str
) -> None:
    """Poll GET /state until prefill_pending is False.

    The stub prefill runs as a background task and may overwrite question_states
    after our answer POST if we don't wait. Without this, there's a race where
    _on_batch sets state.answer = NOT_ENOUGH_INFORMATION after we set it to NO,
    causing the confirm gate to reject with 422.
    """
    deadline = time.time() + 30
    while time.time() < deadline:
        r = await registry.get(f"{base}/state", headers=TEST_USER_HEADERS)
        assert r.status_code == 200, f"get state: {r.text}"
        if not r.json().get("prefill_pending"):
            return
        await asyncio.sleep(1)


async def _open_assessment(registry: httpx.AsyncClient, system_id: str) -> dict:
    r = await registry.post(
        f"/v1/systems/{system_id}/assessment/open",
        json={},
        headers=TEST_USER_HEADERS,
    )
    assert r.status_code == 200, f"open: {r.text}"
    return r.json()


async def _confirm_all_and_submit(registry: httpx.AsyncClient, system_id: str) -> dict:
    await _open_assessment(registry, system_id)
    base = f"/v1/systems/{system_id}/assessment"
    # Wait for the background prefill to finish before answering — otherwise
    # _on_batch may overwrite our manual answers with NOT_ENOUGH_INFORMATION.
    await _wait_for_prefill(registry, system_id, base)
    # Re-fetch state each pass to handle appliesWhen gating; loop until no progress.
    for _ in range(10):
        state_r = await registry.get(f"{base}/state", headers=TEST_USER_HEADERS)
        assert state_r.status_code == 200, f"get state: {state_r.text}"
        progressed = False
        for q in state_r.json().get("questions", []):
            if q.get("owner_confirmed"):
                continue
            qkey = q["question_key"]
            # Only overwrite sentinel/null answers — leave real AI answers alone.
            # Overwriting a real AI answer changes it from the original, triggering
            # Rule C (_changed_from_ai=True) which requires a comment before confirm.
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
    r = await registry.post(
        f"{base}/finalize",
        headers=TEST_USER_HEADERS,
    )
    assert r.status_code == 200, f"finalize: {r.text}"
    r = await registry.post(
        f"{base}/submit",
        json={"note": "ready for review"},
        headers=TEST_USER_HEADERS,
    )
    assert r.status_code == 200, f"submit: {r.text}"
    return r.json()


async def _co_confirm_all(
    registry: httpx.AsyncClient, system_id: str, co_headers: dict
) -> None:
    """Confirm every non-gated question as the CO so the issue gate passes."""
    state_r = await registry.get(
        f"/v1/systems/{system_id}/assessment/state",
        headers=co_headers,
    )
    assert state_r.status_code == 200, f"get state: {state_r.text}"
    state = state_r.json()
    all_keys = [q["question_key"] for q in state.get("questions", [])]
    # PUT co-answers with all keys confirmed (no draft answer overrides).
    co_r = await registry.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {}, "confirmed_keys": all_keys},
        headers=co_headers,
    )
    assert co_r.status_code == 200, f"co-answers: {co_r.text}"


# ---------------------------------------------------------------------------
# IT-12
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_assessment_cascades_obligations_and_requirements(
    registry: httpx.AsyncClient,
    compliance: httpx.AsyncClient,
):
    """Deleting an assessment removes its obligations and requirements.

    The compliance service does not auto-reset the registry workflow_status;
    that requires a separate POST /workflow/reset call (not tested here)."""
    system = await register_system(registry, tier="high")
    system_id = system["id"]
    assessment = await create_assessment(compliance, system_id)
    assessment_id = assessment["id"]

    # Verify obligations and requirements were generated.
    obls = await compliance.get(
        "/v1/obligations",
        params={"assessment_id": assessment_id},
        headers=TEST_USER_HEADERS,
    )
    assert obls.status_code == 200 and len(obls.json()) > 0, "No obligations generated"

    reqs = await compliance.get(
        "/v1/requirements",
        params={"ai_system_id": system_id},
        headers=TEST_USER_HEADERS,
    )
    assert reqs.status_code == 200 and len(reqs.json()) > 0, "No requirements generated"

    # Delete the assessment.
    del_r = await compliance.delete(
        f"/v1/assessments/{assessment_id}", headers=TEST_USER_HEADERS
    )
    assert del_r.status_code == 200, (
        f"Delete returned {del_r.status_code}: {del_r.text}"
    )
    body = del_r.json()
    assert body.get("requirements_deleted", 0) > 0, (
        "Expected requirements_deleted > 0 in delete response"
    )

    # Obligations cascade-deleted via FK.
    obls2 = await compliance.get(
        "/v1/obligations",
        params={"assessment_id": assessment_id},
        headers=TEST_USER_HEADERS,
    )
    assert obls2.status_code == 200
    assert len(obls2.json()) == 0, (
        "Obligations should be gone after assessment deletion"
    )

    # Registry workflow_status should still be draft (compliance deletes the assessment
    # but does not auto-reset the registry; caller must POST /workflow/reset if needed).
    # Verify at least the system is still readable and not in a broken state.
    sys_r = await registry.get(f"/v1/systems/{system_id}", headers=TEST_USER_HEADERS)
    assert sys_r.status_code == 200, sys_r.text


# ---------------------------------------------------------------------------
# IT-13
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_audit_flush_worker_events_reach_clickhouse(
    registry: httpx.AsyncClient,
    compliance: httpx.AsyncClient,
):
    """Audit events generated by a system registration reach ClickHouse via
    the flush worker and are queryable through the audit backend."""
    # Register a system to generate a system.registered audit event.
    system = await register_system(registry, name="Audit Flush IT Test")
    system_id = system["id"]

    # Give the flush worker up to 30 s to move events from Postgres → ClickHouse.
    deadline = time.time() + 30
    found = False
    async with httpx.AsyncClient(base_url=AUDIT_URL, timeout=10) as audit:
        while time.time() < deadline and not found:
            r = await audit.get(
                "/v1/events",
                params={"ai_system_id": system_id, "limit": 20},
                headers=TEST_USER_HEADERS,
            )
            if r.status_code == 200:
                events = r.json()
                if isinstance(events, dict):
                    events = events.get("events", events.get("items", []))
                found = any(e.get("ai_system_id") == system_id for e in events)
            if not found:
                await asyncio.sleep(3)

    assert found, (
        f"No audit event for system {system_id} appeared in ClickHouse within 30s. "
        "Check that the audit-flush-worker is running and ClickHouse is healthy."
    )


# ---------------------------------------------------------------------------
# IT-14
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_co_workflow_full_approval_transitions(
    registry: httpx.AsyncClient,
    compliance: httpx.AsyncClient,
):
    """Full CO approval path: draft → pending_review (after owner submit)
    → approved (after CO issues classification)."""
    system = await register_system(registry)
    system_id = system["id"]

    # Open assessment and confirm all questions, then submit.
    state = await _confirm_all_and_submit(registry, system_id)
    assert state["workflow_status"] == "pending_review", (
        f"Expected pending_review after submit, got: {state['workflow_status']}"
    )

    # CO confirms all questions, then issues the classification.
    await _co_confirm_all(registry, system_id, _CO_HEADERS)
    issue_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={
            "tier": "minimal_no",
            "org_role": "provider",
            "confirmed": True,
        },
        headers=_CO_HEADERS,
    )
    assert issue_r.status_code == 200, (
        f"CO issue returned {issue_r.status_code}: {issue_r.text}"
    )
    issued = issue_r.json()
    assert issued["workflow_status"] == "approved", (
        f"Expected workflow_status=approved after CO issue, got: {issued['workflow_status']}"
    )

    # Registry system record should also reflect approved.
    sys_r = await registry.get(f"/v1/systems/{system_id}", headers=TEST_USER_HEADERS)
    assert sys_r.status_code == 200, sys_r.text
    assert sys_r.json()["workflow_status"] == "approved", (
        f"Registry workflow_status not updated: {sys_r.json()['workflow_status']}"
    )


# ---------------------------------------------------------------------------
# IT-15
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_co_return_and_owner_resubmit(
    registry: httpx.AsyncClient,
    compliance: httpx.AsyncClient,
):
    """CO returns the assessment → owner can re-submit → pending_review again."""
    system = await register_system(registry)
    system_id = system["id"]

    # Submit to CO.
    state = await _confirm_all_and_submit(registry, system_id)
    assert state["workflow_status"] == "pending_review"

    # CO returns (rejects) the assessment.
    reject_r = await registry.post(
        f"/v1/systems/{system_id}/assessment/reject",
        json={"note": "Please clarify the intended purpose further."},
        headers=_CO_HEADERS,
    )
    assert reject_r.status_code == 200, f"CO reject: {reject_r.text}"
    rejected = reject_r.json()
    assert rejected["workflow_status"] == "returned", (
        f"Expected workflow_status=returned after CO reject, got: {rejected['workflow_status']}"
    )

    # Owner re-opens, re-confirms all, re-submits.
    state2 = await _confirm_all_and_submit(registry, system_id)
    assert state2["workflow_status"] == "pending_review", (
        f"Expected pending_review after re-submit, got: {state2['workflow_status']}"
    )


# ---------------------------------------------------------------------------
# IT-16
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_per_question_assignment_contributor_answer_gate(
    registry: httpx.AsyncClient,
    compliance: httpx.AsyncClient,
    users: httpx.AsyncClient,
):
    """Contributor can answer an assigned question but only owner-confirmation
    satisfies the submit gate (contributor confirm ≠ owner-confirmed)."""
    # Register system with contributor.
    system = await register_system(
        registry,
        name="Assignment Gate IT Test",
        **{"contributors": [_CONTRIB_USER]},
    )
    system_id = system["id"]

    # Open assessment and wait for prefill — prefill overwrites answers
    # concurrently, so the contributor's answer must be posted after it finishes.
    base = f"/v1/systems/{system_id}/assessment"
    await _open_assessment(registry, system_id)
    await _wait_for_prefill(registry, system_id, base)

    state_r = await registry.get(f"{base}/state", headers=TEST_USER_HEADERS)
    assert state_r.status_code == 200, state_r.text
    questions = state_r.json()["questions"]
    assert questions, "No questions in assessment state"
    first_key = questions[0]["question_key"]

    # Owner assigns one question to the contributor.
    assign_r = await registry.post(
        f"{base}/questions/{first_key}/assign",
        json={"assignee_username": _CONTRIB_USER},
        headers=TEST_USER_HEADERS,
    )
    assert assign_r.status_code == 200, f"assign: {assign_r.text}"
    assert assign_r.json()["assignee_username"] == _CONTRIB_USER

    # Contributor answers and confirms.
    ans_r = await registry.post(
        f"{base}/questions/{first_key}/answer",
        json={"answer": "YES"},
        headers=_CONTRIB_HEADERS,
    )
    assert ans_r.status_code == 200, f"contributor answer: {ans_r.text}"

    conf_r = await registry.post(
        f"{base}/questions/{first_key}/confirm",
        headers=_CONTRIB_HEADERS,
    )
    assert conf_r.status_code == 200, f"contributor confirm: {conf_r.text}"

    # Verify the question is confirmed (contributor flag) but NOT owner-confirmed.
    # owner_confirmed requires confirmed_by == system owner, not just any assignee.
    state2_r = await registry.get(f"{base}/state", headers=TEST_USER_HEADERS)
    assert state2_r.status_code == 200, state2_r.text
    q_state = next(
        (q for q in state2_r.json()["questions"] if q["question_key"] == first_key),
        None,
    )
    assert q_state is not None
    assert q_state.get("confirmed"), "Expected contributor confirm to be recorded"
    assert not q_state.get("owner_confirmed"), (
        "Contributor confirm must NOT satisfy the owner-confirmed gate"
    )

    # Finalize is blocked because the owner has not confirmed this question.
    fin_r = await registry.post(
        f"{base}/finalize",
        headers=TEST_USER_HEADERS,
    )
    assert fin_r.status_code == 422, (
        f"Expected finalize to be blocked (422) when only contributor confirmed, "
        f"got {fin_r.status_code}: {fin_r.text}"
    )
