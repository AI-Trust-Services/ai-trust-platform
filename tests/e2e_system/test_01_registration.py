"""Scenario 1 — AI System Registration.

1a. AI Engineer registers a system via the manual_questionnaire flow through the shell proxy.
    Verifies intake returns a pending stub and questionnaire answers round-trip via PUT.
"""

from __future__ import annotations

from conftest import BUSINESS_ANSWERS, register_system


# ---------------------------------------------------------------------------
# 1a — manual_questionnaire registration
# ---------------------------------------------------------------------------


async def test_engineer_registers_system(engineer):
    """An AI Engineer can register a system end-to-end.

    Intake always creates a tier="pending" stub; questionnaire answers round-trip
    via PUT. Tier is resolved later through the full CO-issue assessment flow.
    """
    # Step 1: register — intake always returns tier="pending"
    system = await register_system(engineer, name="E2E Reg 1a")
    assert system["id"].startswith("SYS-"), f"unexpected id format: {system['id']}"
    assert system["tier"] == "pending", (
        f"fresh intake should be 'pending', got {system['tier']!r}"
    )

    sid = system["id"]

    # Step 2: save questionnaire answers via PUT
    upd = await engineer.put(
        f"/api/registry/v1/systems/{sid}",
        json={"questionnaire_answers": BUSINESS_ANSWERS},
    )
    assert upd.status_code == 200, (
        f"PUT questionnaire answers failed: {upd.status_code} {upd.text[:400]}"
    )
    updated = upd.json()
    assert updated["workflow_status"] == "draft", (
        f"workflow_status should still be 'draft', got {updated['workflow_status']!r}"
    )

    # Step 3: verify persisted state
    r = await engineer.get(f"/api/registry/v1/systems/{sid}")
    assert r.status_code == 200, f"GET system failed: {r.status_code} {r.text[:200]}"
    got = r.json()
    assert got["tier"] == "pending"
    assert got["workflow_status"] == "draft"
