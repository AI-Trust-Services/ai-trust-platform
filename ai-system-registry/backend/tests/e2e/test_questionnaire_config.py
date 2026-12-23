"""E2E tests for questionnaire answer validation behaviour.

Documents what the backend accepts vs. rejects when saving answers for
different question types (PREDEFINED, MULTISELECT). The backend stores any
string without validating against ``allowedAnswers`` — that validation is
frontend-only. Tests here document current actual behaviour so regressions
are caught if server-side validation is added in the future.
"""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import httpx
import pytest

_OWNER = "owner1"
_STUB_PRESIGNED = "http://seaweedfs-s3:8333/stub.json?sig=stub"


def _hdr(user: str = _OWNER) -> dict:
    return {"x-forwarded-preferred-username": user}


@pytest.fixture(autouse=True)
def object_store():
    """In-memory object store stand-in — same pattern as test_assessment.py."""
    store: dict[str, object] = {}

    async def _put(key: str, obj: object) -> None:
        store[key] = obj

    async def _get(key: str) -> object:
        if key not in store:
            raise KeyError(f"Object '{key}' not found")
        return store[key]

    async def _list_latest_classification(system_id: str, config_id: str) -> object:
        import os

        config_id = os.path.basename(config_id)
        prefix = f"classification-results/{system_id}/{config_id}/"
        candidates = [k for k in store if k.startswith(prefix)]
        if not candidates:
            return None
        return store[max(candidates)]

    with ExitStack() as stack:
        stack.enter_context(
            patch("app.object_store_client.put_json", new=AsyncMock(side_effect=_put))
        )
        stack.enter_context(
            patch("app.object_store_client.get_json", new=AsyncMock(side_effect=_get))
        )
        stack.enter_context(
            patch(
                "app.object_store_client.get_presigned_url",
                new_callable=AsyncMock,
                return_value=_STUB_PRESIGNED,
            )
        )
        stack.enter_context(
            patch(
                "app.object_store_client.list_latest_classification",
                new=AsyncMock(side_effect=_list_latest_classification),
            )
        )
        yield store


async def _setup_system_with_open_assessment(client: httpx.AsyncClient) -> str:
    """Register a system and open an assessment; return the system_id."""
    r = await client.post(
        "/v1/intake",
        json={"name": "Questionnaire Config Test System", "registration_mode": "ai"},
        headers=_hdr(),
    )
    assert r.status_code == 201, r.text
    system_id = r.json()["system"]["id"]

    r = await client.post(f"/v1/systems/{system_id}/assessment/open", headers=_hdr())
    assert r.status_code == 200, r.text
    return system_id


@pytest.mark.asyncio
async def test_predefined_question_accepts_partially_answer(client: httpx.AsyncClient):
    """Backend stores PARTIALLY for a PREDEFINED question without error.

    PARTIALLY was removed from allowedAnswers in questionnaire v2.0.0 because it
    introduced ambiguity in classification rules (#284). The backend does NOT
    validate answers against allowedAnswers — this is frontend-only. This test
    documents that the server currently accepts any non-empty string, so if
    server-side validation is added the test will catch the regression."""
    system_id = await _setup_system_with_open_assessment(client)

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_1/answer",
        json={"answer": "PARTIALLY"},
        headers=_hdr(),
    )
    assert r.status_code == 200, (
        f"Backend must accept PARTIALLY for PREDEFINED question (validation is "
        f"frontend-only), got {r.status_code}: {r.text}"
    )
    assert r.json()["answer"] == "PARTIALLY"


@pytest.mark.asyncio
async def test_multiselect_question_accepts_not_applicable_option(
    client: httpx.AsyncClient,
):
    """Scope_2 is a MULTISELECT question whose allowedAnswers includes
    NOT_APPLICABLE as a mutually-exclusive sentinel option (code='not_applicable').
    The backend stores it as a JSON array — same as any other MULTISELECT selection."""
    import json

    system_id = await _setup_system_with_open_assessment(client)

    # First, answer Scope_1=YES to ungate Scope_2 (Scope_2 appliesWhen Scope_1=YES).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_1/answer",
        json={"answer": "YES"},
        headers=_hdr(),
    )
    assert r.status_code == 200, r.text

    # Submit NOT_APPLICABLE for the now-ungated MULTISELECT Scope_2.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_2/answer",
        json={"answer": json.dumps(["NOT_APPLICABLE"])},
        headers=_hdr(),
    )
    assert r.status_code == 200, (
        f"Backend must accept NOT_APPLICABLE for MULTISELECT Scope_2 — it is in "
        f"allowedAnswers for that question. Got {r.status_code}: {r.text}"
    )
    stored = r.json()["answer"]
    assert "NOT_APPLICABLE" in stored, (
        f"NOT_APPLICABLE must be present in the stored answer; got: {stored}"
    )


@pytest.mark.asyncio
async def test_predefined_question_accepts_not_applicable_when_in_allowed(
    client: httpx.AsyncClient,
):
    """PREDEFINED questions like Scope_3 have NOT_APPLICABLE in their allowedAnswers.
    The backend accepts it — it stores any string without server-side validation."""
    system_id = await _setup_system_with_open_assessment(client)

    # Ungate Scope_3 by setting Scope_1=YES (Scope_3 appliesWhen Scope_1=YES).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_1/answer",
        json={"answer": "YES"},
        headers=_hdr(),
    )
    assert r.status_code == 200, r.text

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_3/answer",
        json={"answer": "NOT_APPLICABLE"},
        headers=_hdr(),
    )
    assert r.status_code == 200, (
        f"Backend must accept NOT_APPLICABLE for Scope_3 (it is in allowedAnswers). "
        f"Got {r.status_code}: {r.text}"
    )
    assert r.json()["answer"] == "NOT_APPLICABLE"
