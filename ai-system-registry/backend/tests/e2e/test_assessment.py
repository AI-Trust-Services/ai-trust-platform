"""E2E tests for the single-page EU AI Act assessment flow.

Covers the owner flow (#346/#314/#362): open (questionnaire-pipeline prefill),
per-question state, the mandatory-comment-on-change confirm gate, edit-gating for
contributors, the finalize/submit all-confirmed gates, comment soft-delete
permissions, assignment, and per-cycle history. The acting user is read from
``x-forwarded-preferred-username``.

Runs in stub LLM mode (THALAMUS_BASE_URL unset → stub), so the prefill pipeline
that ``/open`` runs (questionnaire run → classification run) produces a
deterministic result: every question answered NOT_ENOUGH_INFORMATION with no answer
strength → no confidence band. object store is replaced by an in-memory store (the
``object_store`` fixture) so a live object store is not required and the results the
pipelines save can be inspected.
"""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import httpx
import pytest

_OWNER = "owner1"
_CONTRIB = "contrib1"

_STUB_PRESIGNED = "http://seaweedfs-s3:8333/stub.json?sig=stub"


def _hdr(user: str) -> dict:
    return {"x-forwarded-preferred-username": user}


async def _create_system(client: httpx.AsyncClient, owner: str = _OWNER) -> str:
    """Register an AI-mode system owned by ``owner`` (intake sets business_owners
    to the acting user). ``_CONTRIB`` is registered as a contributor so per-question
    assignment to them is valid (assign now rejects non-owner/non-contributor users)."""
    r = await client.post(
        "/v1/intake",
        json={
            "name": "Assessment System",
            "registration_mode": "ai",
            "contributors": [_CONTRIB],
        },
        headers=_hdr(owner),
    )
    assert r.status_code == 201, r.text
    return r.json()["system"]["id"]


@pytest.fixture(autouse=True)
def object_store():
    """In-memory stand-in for object store, active for every test in this module.

    The questionnaire pipeline saves its result, and the classification pipeline
    reads it back and saves its own — /open runs both, directly and indirectly
    (e.g. POST /assessment/start-new opens the fresh cycle). Patching the
    ``object_store_client`` JSON helpers keeps those flows hermetic while letting tests
    inspect what was stored. Yields ``{object_key: stored_json}``."""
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


async def _open(client: httpx.AsyncClient, system_id: str, user: str = _OWNER):
    """POST /open (seeds states + schedules background prefill on first call for a
    cycle; a plain read afterwards). Then fetches GET /state to return the settled
    state after the background task has run (ASGI background tasks complete before
    the next request in the same test client session)."""
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/open", headers=_hdr(user)
    )
    assert r.status_code == 200, r.text
    # Background task ran; fetch settled state.
    r2 = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(user)
    )
    assert r2.status_code == 200, r2.text
    return r2.json()


async def _open_with_concrete(
    client: httpx.AsyncClient,
    system_id: str,
    question_id: str = "Scope_1",
    value: str = "YES",
):
    """Open a system with the AI prefill forced to a CONCRETE, HIGH-confidence
    answer on ``question_id`` — the offline stub otherwise answers every question
    NOT_ENOUGH_INFORMATION with null confidence, which the change-gate now treats
    as 'no AI answer to change'. Returns the settled state."""
    result = {
        "results": [
            {
                "questionId": question_id,
                "question": "injected",
                "questionType": "PREDEFINED",
                "answer": [
                    {"value": value, "answerStrength": "HIGH", "reason": "test"}
                ],
                "explanation": "injected",
                "references": [],
            }
        ]
    }
    import app.questionnaire_pipeline as _qp

    original_parse = _qp.parse_with_retry

    async def _patched(text, *, task, validator, chat_fn, messages, **kw):
        import json as _json

        try:
            block = (
                messages[-1]["content"]
                .split("Questionnaire Configuration:\n", 1)[1]
                .split("\n\nProvided Evidence:", 1)[0]
            )
            qids = [q["id"] for q in _json.loads(block).get("questions", [])]
        except (IndexError, ValueError, KeyError):
            qids = []
        if question_id in qids:
            return result
        return await original_parse(
            text,
            task=task,
            validator=validator,
            chat_fn=chat_fn,
            messages=messages,
            **kw,
        )

    with patch("app.questionnaire_pipeline.parse_with_retry", new=_patched):
        return await _open(client, system_id)


# ── open / prefill ────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_open_prefills_from_questionnaire_pipeline(client: httpx.AsyncClient):
    """POST /open runs the prefill pipeline: every catalogue question gets a state,
    the stub answers every question NOT_ENOUGH_INFORMATION (null confidence because
    the stub returns no answerStrength), nothing is pre-confirmed, and the
    classifier derives a tier."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)

    assert state["prefilled"] is True
    assert len(state["questions"]) > 1
    # The e2e runs the offline stub, so the completed prefill is flagged as stub
    # (drives the "no live LLM — contact admin" banner on the assessment screen).
    assert state["prefill_stub"] is True
    assert state["prefill_failed"] is False
    by_key = {q["question_key"]: q for q in state["questions"]}
    scope = by_key["Scope_1"]
    assert scope["answer"] == "NOT_ENOUGH_INFORMATION"
    assert scope["answer_source"] == "ai_prefilled"
    assert scope["confidence"] is None
    assert scope["ai_explanation"]
    # The stub follows the answer contract: every question of every batch is
    # answered NOT_ENOUGH_INFORMATION, with no confidence band. MULTISELECT answers
    # are stored as a JSON array (the frontend JSON.parse()s them), so for those the
    # stored value is '["NOT_ENOUGH_INFORMATION"]'.
    from app.assessment_catalogue import QUESTION_TYPES

    for q in state["questions"]:
        expected = (
            '["NOT_ENOUGH_INFORMATION"]'
            if QUESTION_TYPES.get(q["question_key"]) == "MULTISELECT"
            else "NOT_ENOUGH_INFORMATION"
        )
        assert q["answer"] == expected, q["question_key"]
    assert all(q["confidence"] is None for q in state["questions"])
    # Null confidence → not confirmed (humans must confirm explicitly).
    assert all(not q["confirmed"] for q in state["questions"])
    assert all(not q["owner_confirmed"] for q in state["questions"])
    # Nothing was established, so every question is flagged for review — a
    # NOT_ENOUGH_INFORMATION answer is a non-blank string with no confidence band
    # (issue #383: that case used to report needs_attention=False).
    assert all(q["needs_attention"] for q in state["questions"])
    assert state["attention_count"] == len(state["questions"])
    assert state["confidence_counts"] == {"high": 0, "medium": 0, "low": 0}
    # Classifier ran after the prefill.
    assert state["tier"] is not None


@pytest.mark.asyncio
async def test_open_sets_prefill_failed_when_pipeline_fails(client: httpx.AsyncClient):
    """A pipeline failure in the background sets prefill_failed=True on the state.
    A second call to /open retries the pipeline (re-schedules the background task)."""
    system_id = await _create_system(client)
    with patch(
        "app.assessment_prefill_pipeline.run_questionnaire_pipeline",
        new_callable=AsyncMock,
        side_effect=RuntimeError("llm down"),
    ):
        # /open always returns 200 now — pipeline errors land in the background.
        r = await client.post(
            f"/v1/systems/{system_id}/assessment/open", headers=_hdr(_OWNER)
        )
    assert r.status_code == 200, r.text
    # Background task ran (ASGI runs it after response); read settled state.
    r2 = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    state = r2.json()
    assert state["prefilled"] is True
    assert state["prefill_failed"] is True
    assert state["prefill_pending"] is False
    # Retry: calling /open again clears the failure and re-schedules.
    state2 = await _open(client, system_id)
    assert state2["prefilled"] is True
    assert state2["prefill_failed"] is False


@pytest.mark.asyncio
async def test_reopen_reruns_a_stub_cycle(client: httpx.AsyncClient):
    """A stub-prefilled cycle (no live LLM at run time) must re-run on re-open —
    not be a dead-end. The e2e stub marks the first run llm_status='stub'; a second
    /open re-schedules the pipeline (like 'failed'), so prefill_stub is cleared
    while the retry is pending/running rather than returning the stale stub state."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    # Default e2e provider is the offline stub → this cycle is flagged stub.
    assert state["prefilled"] is True
    assert state["prefill_stub"] is True

    # Re-open must re-trigger the background pipeline (clears the stub status to
    # pending). Without the stub-retry fix this would no-op and stay stub.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/open", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text
    # Immediately after re-open the cycle is being re-run, so it is no longer
    # reported as a settled stub result.
    assert r.json()["prefill_stub"] is False


@pytest.mark.asyncio
async def test_prefill_choice_answers_are_valid_options(client: httpx.AsyncClient):
    """A predefined question answered by the prefill must contain a value from the
    question's allowed options, so the frontend's exact-match radios select it —
    or one of the LLM's system-defined outcomes (NOT_ENOUGH_INFORMATION, CONFLICT),
    which are valid answer values per questionnaire_answer.md but are not
    "configured" options (not part of QUESTION_OPTIONS)."""
    import json

    from app.assessment_catalogue import QUESTION_OPTIONS, QUESTION_TYPES

    _SYSTEM_OUTCOMES = {"NOT_ENOUGH_INFORMATION", "CONFLICT"}

    system_id = await _create_system(client)
    await _open(client, system_id)
    state = await _open(client, system_id)
    by_key = {q["question_key"]: q for q in state["questions"]}
    for key, options in QUESTION_OPTIONS.items():
        q = by_key.get(key)
        if q is None:
            continue
        # MULTISELECT answers are stored as a JSON array (the frontend JSON.parse()s
        # them); every other type stores the plain value.
        raw = q["answer"]
        values = (
            json.loads(raw)
            if raw and QUESTION_TYPES.get(key) == "MULTISELECT"
            else [raw]
        )
        # Each value is a valid configured option verbatim, a system-defined outcome,
        # or empty (the stub didn't answer this question).
        for value in values:
            assert (
                value in options or value in _SYSTEM_OUTCOMES or value in ("", None)
            ), f"{key} filled with {value!r}, not one of {options}"


@pytest.mark.asyncio
async def test_unknown_question_key_returns_422(client: httpx.AsyncClient):
    """An unknown question_key in the path is a client error (422), not a 500 —
    _validate_question_key raises HTTPException, not a bare ValueError."""
    system_id = await _create_system(client)
    await _open(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/not_a_real_key/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_open_is_idempotent(client: httpx.AsyncClient):
    system_id = await _create_system(client)
    first = await _open(client, system_id)
    # Confirm one question — save a real answer first (#532: sentinel answers block confirm).
    qkey = first["questions"][0]["question_key"]
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    second = await _open(client, system_id)
    confirmed = {q["question_key"]: q["confirmed"] for q in second["questions"]}
    assert confirmed[qkey] is True


@pytest.mark.asyncio
async def test_high_confidence_answers_are_not_auto_confirmed(
    client: httpx.AsyncClient,
):
    """Regression guard for issue #439: AI-prefilled answers with high or medium
    confidence must NOT be auto-confirmed. The confidence band is stored, but
    confirmed_at/confirmed_by are only set by an explicit human action.

    The stub returns NOT_ENOUGH_INFORMATION (null confidence) so this test patches
    parse_with_retry to inject a HIGH-strength YES answer for Scope_1 and a
    MEDIUM-strength YES answer for Transparency_1, letting the real _on_batch /
    _proposals_from_results path run with both confidence bands.
    """
    system_id = await _create_system(client)

    # Inject HIGH confidence on Scope_1 and MEDIUM confidence on Transparency_1 (both are
    # PREDEFINED questions with the same allowedAnswers). Each is in its own
    # dependency group so they land in separate batch calls; the patch intercepts
    # each batch independently.
    _scope_1_result = {
        "results": [
            {
                "questionId": "Scope_1",
                "question": "Is your system an AI system within the meaning of the AI Act?",
                "questionType": "PREDEFINED",
                "answer": [
                    {
                        "value": "YES",
                        "answerStrength": "HIGH",
                        "reason": "The system matches the EU AI Act definition.",
                    }
                ],
                "explanation": "High-confidence answer injected by test fixture.",
                "references": [],
            },
        ]
    }
    _transparency_1_result = {
        "results": [
            {
                "questionId": "Transparency_1",
                "question": "Is the AI system intended to interact with natural persons?",
                "questionType": "PREDEFINED",
                "answer": [
                    {
                        "value": "NO",
                        "answerStrength": "MEDIUM",
                        "reason": "No indication of third-country public authority use.",
                    }
                ],
                "explanation": "Medium-confidence answer injected by test fixture.",
                "references": [],
            },
        ]
    }

    original_parse = None

    async def _patched_parse_with_retry(
        text, *, task, validator, chat_fn, messages, **kw
    ):
        # Intercept batches containing Scope_1 or Transparency_1 to inject confidence bands;
        # fall through to the real stub for all other batches.
        import json as _json

        try:
            block = (
                messages[-1]["content"]
                .split("Questionnaire Configuration:\n", 1)[1]
                .split("\n\nProvided Evidence:", 1)[0]
            )
            question_ids = [q["id"] for q in _json.loads(block).get("questions", [])]
        except (IndexError, ValueError, KeyError):
            question_ids = []

        if "Scope_1" in question_ids:
            return _scope_1_result
        if "Transparency_1" in question_ids:
            return _transparency_1_result

        return await original_parse(
            text,
            task=task,
            validator=validator,
            chat_fn=chat_fn,
            messages=messages,
            **kw,
        )

    import app.questionnaire_pipeline as _qp

    original_parse = _qp.parse_with_retry

    with patch(
        "app.questionnaire_pipeline.parse_with_retry", new=_patched_parse_with_retry
    ):
        state = await _open(client, system_id)

    by_key = {q["question_key"]: q for q in state["questions"]}
    scope_1 = by_key["Scope_1"]
    transparency_1 = by_key["Transparency_1"]

    # Both confidence bands are written — the pipeline ran the injected paths.
    assert scope_1["confidence"] == "high", "expected high confidence band on Scope_1"
    assert scope_1["answer"] == "YES", "expected YES answer on Scope_1"
    assert scope_1["answer_source"] == "ai_prefilled"

    assert transparency_1["confidence"] == "medium", (
        "expected medium confidence band on Transparency_1"
    )
    assert transparency_1["answer"] == "NO", "expected NO answer on Transparency_1"
    assert transparency_1["answer_source"] == "ai_prefilled"

    # No question must be auto-confirmed regardless of confidence band (#439).
    assert not scope_1["confirmed"], (
        "Scope_1 must NOT be auto-confirmed despite high confidence"
    )
    assert not scope_1["owner_confirmed"], "owner_confirmed must be False for Scope_1"
    assert not transparency_1["confirmed"], (
        "Transparency_1 must NOT be auto-confirmed despite medium confidence"
    )
    assert not transparency_1["owner_confirmed"], (
        "owner_confirmed must be False for Transparency_1"
    )
    assert all(not q["confirmed"] for q in state["questions"]), (
        "no AI-prefilled answer should be auto-confirmed"
    )


# ── mandatory-comment-on-change confirm gate ─────────────────────────────────


@pytest.mark.asyncio
async def test_confirm_unchanged_ai_answer_needs_no_comment(
    client: httpx.AsyncClient,
):
    """After the prefill, confirming an AI-prefilled answer without changes requires
    no comment."""
    system_id = await _create_system(client)
    # Use a concrete AI answer (HIGH "YES") so the question has a real answer to confirm.
    await _open_with_concrete(client, system_id)
    qkey = "Scope_1"
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["confirmed"] is True


@pytest.mark.asyncio
async def test_confirm_changed_answer_blocked_without_comment(
    client: httpx.AsyncClient,
):
    system_id = await _create_system(client)
    await _open_with_concrete(client, system_id)  # Scope_1 → HIGH "YES"
    qkey = "Scope_1"
    # Change the concrete AI answer.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["answer_source"] == "manual"
    # Confirm must be rejected (no comment yet).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text

    # Add a comment, then confirm succeeds.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Changed because the document was out of date."},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_confirm_change_accepts_pre_change_comment(
    client: httpx.AsyncClient,
):
    """Rule C: a comment made BEFORE the change is sufficient to confirm a changed
    answer (until it is confirmed). (The re-change-after-confirm half of rule C — a
    post-confirmation change voiding the prior comment — is driven by
    needs_fresh_comment and covered by test_state_has_qualifying_comment_tracks_change_gate;
    it can't be exercised through the confirm endpoint on a binary YES/NO question,
    because the only re-change value is the AI original, which isn't a gated change.)"""
    system_id = await _create_system(client)
    await _open_with_concrete(client, system_id)  # Scope_1 → HIGH "YES"
    qkey = "Scope_1"
    # A comment made BEFORE any change.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Looks fine, but I may adjust."},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Change the answer away from the AI pre-fill.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # The pre-change comment IS sufficient to confirm (never confirmed before).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_change_declined_ai_answer_needs_no_comment(client: httpx.AsyncClient):
    """When the AI declined to answer (NOT_ENOUGH_INFORMATION / CONFLICT / null —
    here the offline stub's null-confidence answer), manually entering an answer is
    NOT a 'changed AI answer': no comment is required and Confirm passes directly."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = "Scope_1"  # root question, never gated; stub gives it null confidence
    scope_1 = next(q for q in state["questions"] if q["question_key"] == qkey)
    assert scope_1["confidence"] is None
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "A manually entered answer the AI never proposed."},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["answer_source"] == "ai_prefilled"  # not "manual"
    # Confirm succeeds with no comment.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_revert_to_ai_original_clears_confirmation(client: httpx.AsyncClient):
    """Editing a confirmed answer back to the AI original is still a change, so it
    must clear the prior confirmation (not leave a stale owner-confirmed state)."""
    system_id = await _create_system(client)
    # Use a concrete AI answer so the question has a real answer to confirm initially.
    await _open_with_concrete(client, system_id)  # Scope_1 → HIGH "YES"
    qkey, original = "Scope_1", "YES"
    # Confirm the unchanged AI answer (no comment needed).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Change it (manual), add a comment, confirm again.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Override rationale."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Revert back to the exact AI original — a genuine change → confirmation clears.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": original},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["confirmed"] is False
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    q_now = next(x for x in st.json()["questions"] if x["question_key"] == qkey)
    assert q_now["confirmed"] is False
    assert q_now["owner_confirmed"] is False


@pytest.mark.asyncio
async def test_revert_to_ai_original_after_confirm_requires_comment(
    client: httpx.AsyncClient,
):
    """#554: changing a confirmed answer back to the AI original voids the prior
    confirmation and requires a fresh comment before re-confirming."""
    system_id = await _create_system(client)
    await _open_with_concrete(client, system_id)  # Scope_1 → YES
    qkey = "Scope_1"
    # Confirm the AI answer unchanged.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Change to NO, add comment, confirm.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Changed to NO."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Revert to YES (AI original) — needs_fresh_comment is now sticky.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    # Confirm without a fresh comment → 422.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    # Add a fresh comment and confirm → 200.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Reverted back to AI original."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_confirm_previously_confirmed_answer_requires_comment(
    client: httpx.AsyncClient,
):
    """#554: changing a confirmed answer to a NEW value (neither the AI original nor
    the previously confirmed one) also requires a fresh comment. Uses a MULTISELECT
    question (Scope_2) so two distinct non-AI option sets exist — the non-revert path
    that a binary YES/NO question cannot exercise."""
    from ai_trust_persistence.database import SessionLocal
    from ai_trust_persistence.models.question_state import QuestionState
    from sqlalchemy import select

    system_id = await _create_system(client)
    # Scope_1=YES ungates Scope_2 (MULTISELECT: Defense / Research / NOT_APPLICABLE).
    state = await _open_with_concrete(client, system_id)
    qkey = "Scope_2"
    # The offline stub declines Scope_2 (null confidence); force a concrete AI
    # original so the change-from-AI gate applies.
    async with SessionLocal() as session:
        qs = (
            await session.execute(
                select(QuestionState).where(
                    QuestionState.assessment_id == state["assessment_id"],
                    QuestionState.question_key == qkey,
                )
            )
        ).scalar_one()
        qs.answer = '["NOT_APPLICABLE"]'
        qs.ai_original_answer = '["NOT_APPLICABLE"]'
        qs.confidence = "high"
        await session.commit()

    # Change to ["Defense"], add comment, confirm.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": '["Defense"]'},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "First change."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Change again to ["Research"] — still differs from the AI original, and differs
    # from the confirmed ["Defense"] (not a revert) → needs_fresh_comment set.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": '["Research"]'},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["answer_source"] == "manual"
    # Stale comment does not qualify — confirm without fresh comment → 422.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    # Add fresh comment → confirm succeeds.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Second change rationale."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_state_exposes_ai_original_answer_after_override(
    client: httpx.AsyncClient,
):
    """#435: the AI's originally-proposed answer is retained and exposed on /state
    even after the owner overrides it, so the reviewer can show both the AI answer
    (with its confidence/references) and the user's answer.

    Uses a CONCRETE AI answer: #478 makes overriding a declined (null-confidence)
    answer non-manual, so retention must be exercised on an answer the AI actually
    established — which is also the reviewer-card scenario #435 targets."""
    system_id = await _create_system(client)
    state = await _open_with_concrete(client, system_id)  # Scope_1 → HIGH "YES"
    qkey, ai_original = "Scope_1", "YES"
    q = next(x for x in state["questions"] if x["question_key"] == qkey)
    assert q["answer"] == ai_original
    # Before any override the field mirrors the AI answer.
    assert q["ai_original_answer"] == ai_original
    # Override it with a different concrete answer.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # The POST /answer response itself carries the AI original (not only the later
    # GET /state reload) — so an optimistic client patch keeps it (review: PR #477).
    assert r.json()["answer_source"] == "manual"
    assert r.json()["ai_original_answer"] == ai_original
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    q_now = next(x for x in st.json()["questions"] if x["question_key"] == qkey)
    assert q_now["answer_source"] == "manual"
    assert q_now["answer"] == "NO"
    # The AI original survives the override — both answers remain available.
    assert q_now["ai_original_answer"] == ai_original


@pytest.mark.asyncio
async def test_ai_original_answer_stays_null_when_ai_never_answered(
    client: httpx.AsyncClient,
):
    """#435 (review): a question the AI never answered keeps ai_original_answer=null
    even after the owner fills it manually — the manual answer must NOT backfill it.

    This is the case that triggers the misleading CO reviewer block: the reviewer's
    "AI suggested answer" card is gated on a non-null ai_original_answer, so a null
    original must stay null. Reached via the save_answer fresh-create path (answering
    an ungated question before any prefill has seeded/answered it)."""
    system_id = await _create_system(client)
    qkey = "Scope_1"  # ungated → /answer is accepted without a prior prefill
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "Manually filled; the AI never answered this one."},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # The AI never answered (null confidence/original), so filling it manually is
    # NOT a "changed AI answer" (#478): provenance stays "ai_prefilled" and no AI
    # original is attributed. The point of this test is the null original below.
    assert r.json()["answer_source"] == "ai_prefilled"
    assert r.json()["ai_original_answer"] is None
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    q_now = next(x for x in st.json()["questions"] if x["question_key"] == qkey)
    assert q_now["answer_source"] == "ai_prefilled"
    # Must stay null — not overwritten with the manual answer.
    assert q_now["ai_original_answer"] is None


@pytest.mark.asyncio
async def test_state_exposes_owner_username(client: httpx.AsyncClient):
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    assert state["owner_username"] == _OWNER


@pytest.mark.asyncio
async def test_attention_count_drops_when_owner_confirms(client: httpx.AsyncClient):
    """Confirming a flagged question (low confidence, no confidence band, or empty)
    removes it from the 'N questions require your attention' count — confirmation,
    not just an answer, is what clears it (the confidence band is left untouched)."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    before = state["attention_count"]
    assert before >= 1
    # Pick a flagged question. The stub leaves it empty with no confidence band;
    # give it a value + justifying comment so Confirm passes, then confirm it.
    target = next(q for q in state["questions"] if q["needs_attention"])
    qkey = target["question_key"]
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "Owner-supplied answer for a low-evidence question."},
        headers=_hdr(_OWNER),
    )
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Filled in from internal knowledge; docs lacked it."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    body = st.json()
    q_now = next(x for x in body["questions"] if x["question_key"] == qkey)
    assert q_now["needs_attention"] is False
    assert q_now["owner_confirmed"] is True
    assert body["attention_count"] == before - 1


@pytest.mark.asyncio
async def test_contributor_cannot_edit_unassigned_question(
    client: httpx.AsyncClient,
):
    system_id = await _create_system(client, owner=_OWNER)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    # A non-owner, non-assignee contributor may not save an answer.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "intruder edit"},
        headers=_hdr(_CONTRIB),
    )
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_assigned_contributor_can_edit(client: httpx.AsyncClient):
    system_id = await _create_system(client, owner=_OWNER)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    # Owner assigns the question to the contributor.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/assign",
        json={"assignee_username": _CONTRIB},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["assignee_username"] == _CONTRIB
    # Now the contributor may edit it.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "contributor's answer"},
        headers=_hdr(_CONTRIB),
    )
    assert r.status_code == 200, r.text


# ── confirm gate: valid answer required (#532) ───────────────────────────────


@pytest.mark.asyncio
async def test_confirm_blocked_when_answer_is_null(client: httpx.AsyncClient):
    """Confirm must be rejected when the question has no answer at all.

    The stub pipeline answers every question NOT_ENOUGH_INFORMATION; clearing
    the answer via the save endpoint leaves a null/empty state — confirming it
    must return 422."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    # Clear the AI-prefilled answer so the question has no stored answer.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": ""},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    assert "valid answer" in r.json()["detail"].lower()


@pytest.mark.asyncio
async def test_confirm_blocked_when_answer_is_not_enough_information(
    client: httpx.AsyncClient,
):
    """Confirm must be rejected when the answer is NOT_ENOUGH_INFORMATION.

    This is the AI sentinel for "no supporting evidence" — it is not a real
    answer the owner chose, so confirming it silently would leave invalid state."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    # The stub sets every answer to NOT_ENOUGH_INFORMATION — pick any question.
    qkey = state["questions"][0]["question_key"]
    q = next(q for q in state["questions"] if q["question_key"] == qkey)
    # Verify the stub did produce NOT_ENOUGH_INFORMATION for this question.
    assert q["answer"] in (
        None,
        "NOT_ENOUGH_INFORMATION",
        '["NOT_ENOUGH_INFORMATION"]',
    ), f"Unexpected answer from stub: {q['answer']!r}"
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    assert "valid answer" in r.json()["detail"].lower()


@pytest.mark.asyncio
async def test_confirm_blocked_when_multiselect_answer_is_not_enough_information(
    client: httpx.AsyncClient,
):
    """Confirm must be rejected when a MULTISELECT answer is the JSON-array
    sentinel '["NOT_ENOUGH_INFORMATION"]'."""
    from ai_trust_persistence.models.question_state import QuestionState
    from ai_trust_persistence.database import SessionLocal
    from sqlalchemy import select

    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]

    # Force the stored answer to the MULTISELECT sentinel form directly in DB.
    async with SessionLocal() as session:
        assessment_id = state["assessment_id"]
        result = await session.execute(
            select(QuestionState).where(
                QuestionState.assessment_id == assessment_id,
                QuestionState.question_key == qkey,
            )
        )
        qs = result.scalar_one()
        qs.answer = '["NOT_ENOUGH_INFORMATION"]'
        await session.commit()

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    assert "valid answer" in r.json()["detail"].lower()


@pytest.mark.parametrize(
    "bad_answer",
    ['[""]', '["   "]', '["CONFLICT", ""]'],
    ids=["empty-string", "whitespace-only", "sentinel-plus-empty"],
)
@pytest.mark.asyncio
async def test_confirm_blocked_when_multiselect_has_no_real_entry(
    client: httpx.AsyncClient, bad_answer: str
):
    """MULTISELECT arrays with empty strings or empty+sentinel entries must be
    rejected — the bot-review fix for whitespace and mixed-entry edge cases."""
    from ai_trust_persistence.models.question_state import QuestionState
    from ai_trust_persistence.database import SessionLocal
    from sqlalchemy import select

    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]

    async with SessionLocal() as session:
        assessment_id = state["assessment_id"]
        result = await session.execute(
            select(QuestionState).where(
                QuestionState.assessment_id == assessment_id,
                QuestionState.question_key == qkey,
            )
        )
        qs = result.scalar_one()
        qs.answer = bad_answer
        await session.commit()

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    assert "valid answer" in r.json()["detail"].lower()


@pytest.mark.asyncio
async def test_confirm_allowed_when_multiselect_answer_is_not_applicable(
    client: httpx.AsyncClient,
):
    """NOT_APPLICABLE is a visible 'none of the above' checkbox on MULTISELECT
    questions (e.g. Scope_2). An AI-prefilled ["NOT_APPLICABLE"] must be
    accepted by the confirm endpoint — the owner has a real visible selection."""
    from ai_trust_persistence.models.question_state import QuestionState
    from ai_trust_persistence.database import SessionLocal
    from sqlalchemy import select
    from app.assessment_catalogue import QUESTION_TYPES

    system_id = await _create_system(client)
    state = await _open(client, system_id)
    # Find a MULTISELECT question (Scope_2 has NOT_APPLICABLE as a visible option).
    qkey = next(
        q["question_key"]
        for q in state["questions"]
        if QUESTION_TYPES.get(q["question_key"]) == "MULTISELECT"
    )

    async with SessionLocal() as session:
        result = await session.execute(
            select(QuestionState).where(
                QuestionState.assessment_id == state["assessment_id"],
                QuestionState.question_key == qkey,
            )
        )
        qs = result.scalar_one()
        qs.answer = '["NOT_APPLICABLE"]'
        await session.commit()

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text


async def _first_multiselect_key(state: dict) -> str:
    """First MULTISELECT question with no gate (e.g. Prohibited_1) — gated questions
    reject answers with a different 422 before the exclusivity check is reached."""
    from app.assessment_catalogue import QUESTION_TYPES
    from app.questionnaire_gating import is_gated

    return next(
        q["question_key"]
        for q in state["questions"]
        if QUESTION_TYPES.get(q["question_key"]) == "MULTISELECT"
        and not is_gated(q["question_key"], {})
    )


@pytest.mark.asyncio
async def test_save_answer_rejects_none_of_the_above_mixed_with_options(
    client: httpx.AsyncClient,
):
    """'None of the above' (NOT_APPLICABLE) is mutually exclusive with real options;
    the server rejects a mixed array even though the UI never produces one."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = await _first_multiselect_key(state)

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": '["Defense","NOT_APPLICABLE"]'},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    assert "none of the above" in r.json()["detail"].lower()

    # NOT_APPLICABLE alone and real options alone are still accepted.
    for ok in ('["NOT_APPLICABLE"]', '["Defense"]'):
        r = await client.post(
            f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
            json={"answer": ok},
            headers=_hdr(_OWNER),
        )
        assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_confirm_rejects_stored_none_of_the_above_mixed_with_options(
    client: httpx.AsyncClient,
):
    """A legacy/AI-written mixed array already in the DB is not confirmable."""
    from ai_trust_persistence.models.question_state import QuestionState
    from ai_trust_persistence.database import SessionLocal
    from sqlalchemy import select

    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = await _first_multiselect_key(state)

    async with SessionLocal() as session:
        result = await session.execute(
            select(QuestionState).where(
                QuestionState.assessment_id == state["assessment_id"],
                QuestionState.question_key == qkey,
            )
        )
        qs = result.scalar_one()
        qs.answer = '["Defense","NOT_APPLICABLE"]'
        await session.commit()

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text


# ── comments: soft-delete permissions ────────────────────────────────────────


@pytest.mark.asyncio
async def test_author_can_delete_own_comment_owner_can_delete_any(
    client: httpx.AsyncClient,
):
    system_id = await _create_system(client, owner=_OWNER)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    # Owner assigns to contributor so the contributor can comment on it.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/assign",
        json={"assignee_username": _CONTRIB},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "contributor comment"},
        headers=_hdr(_CONTRIB),
    )
    cid = r.json()["id"]
    # A different non-owner may not delete it.
    r = await client.request(
        "DELETE",
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments/{cid}",
        headers=_hdr("someone-else"),
    )
    assert r.status_code == 403, r.text
    # The owner may delete any comment.
    r = await client.request(
        "DELETE",
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments/{cid}",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 204, r.text
    # It no longer appears in the thread.
    r = await client.get(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        headers=_hdr(_OWNER),
    )
    assert all(c["id"] != cid for c in r.json())


# ── finalize / submit gates ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_finalize_blocked_until_all_confirmed(client: httpx.AsyncClient):
    system_id = await _create_system(client)
    await _open(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=_hdr(_OWNER)
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_submit_after_confirming_all(client: httpx.AsyncClient):
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    await _confirm_all_as_owner(client, system_id, state)
    # Finalize now passes.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text
    # Submit transitions to pending_review.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "ready for review"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "pending_review"


@pytest.mark.asyncio
async def test_submit_emits_sent_for_review_audit_event(client: httpx.AsyncClient):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models import AuditEvent

    system_id = await _create_system(client)
    state = await _open(client, system_id)
    await _confirm_all_as_owner(client, system_id, state)
    await client.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=_hdr(_OWNER)
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "ready for review"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text

    state = r.json()
    assessment_id = state.get("assessment_id")
    assert assessment_id, "submit response must include assessment_id"

    async with AsyncSession(engine) as session:
        rows = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.resource_id == assessment_id)
                )
            )
            .scalars()
            .all()
        )
    events = [{"action": row.action, "ai_system_id": row.ai_system_id} for row in rows]
    assert any(
        e["action"] == "assessment.sent_for_review" and e["ai_system_id"] == system_id
        for e in events
    ), f"audit event not found; got: {events}"


@pytest.mark.asyncio
async def test_issue_emits_approved_audit_event(client: httpx.AsyncClient):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models import AuditEvent

    system_id = await _submit_as_owner(client)
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": False, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assessment_id = r.json().get("assessment_id")
    assert assessment_id

    async with AsyncSession(engine) as session:
        rows = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.resource_id == assessment_id)
                )
            )
            .scalars()
            .all()
        )
    events = [{"action": row.action, "ai_system_id": row.ai_system_id} for row in rows]
    assert any(
        e["action"] == "assessment.approved" and e["ai_system_id"] == system_id
        for e in events
    ), f"audit event not found; got: {events}"


@pytest.mark.asyncio
async def test_reject_emits_rejected_audit_event(client: httpx.AsyncClient):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models import AuditEvent

    system_id = await _submit_as_owner(client)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/reject",
        json={"note": "needs more detail"},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assessment_id = r.json().get("assessment_id")
    assert assessment_id

    async with AsyncSession(engine) as session:
        rows = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.resource_id == assessment_id)
                )
            )
            .scalars()
            .all()
        )
    events = [{"action": row.action, "ai_system_id": row.ai_system_id} for row in rows]
    assert any(
        e["action"] == "assessment.rejected" and e["ai_system_id"] == system_id
        for e in events
    ), f"audit event not found; got: {events}"


@pytest.mark.asyncio
async def test_reedit_confirmed_question_reverts_to_incomplete(
    client: httpx.AsyncClient,
):
    system_id = await _create_system(client)
    await _open(client, system_id)
    state = await _open(client, system_id)
    qkey = next(
        q["question_key"]
        for q in state["questions"]
        if q["answer_source"] == "ai_prefilled" and q["answer"]
    )
    # Confirm it.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    # Re-edit (change away from the AI value) → source manual + unconfirmed.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "a different, manually edited answer"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["confirmed"] is False


# ── iteration 2 (#347): owner-confirm, locked read-only, compliance sync ─────


async def _confirm_all_as_owner(client: httpx.AsyncClient, system_id: str, state: dict):
    """Confirm every confirmable question as the owner.

    Saves a real answer for questions with sentinel/empty answers (#532) before confirming.
    Loops until no more questions can be confirmed: gating means some questions only
    become available after earlier ones are answered YES (e.g. Scope_2–8 gate on Scope_1).
    """
    from app.assessment_catalogue import QUESTION_TYPES

    _SENTINELS = {
        "NOT_ENOUGH_INFORMATION",
        '["NOT_ENOUGH_INFORMATION"]',
        "CONFLICT",
        '["CONFLICT"]',
        "NOT_APPLICABLE",
        '["NOT_APPLICABLE"]',
    }
    confirmed: set[str] = set()
    _MAX_ITERATIONS = 20
    for _ in range(_MAX_ITERATIONS):
        fresh = await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
        assert fresh.status_code == 200, fresh.text
        questions = fresh.json()["questions"]
        progress = False
        for q in questions:
            qkey = q["question_key"]
            if qkey in confirmed:
                continue
            if not q.get("can_edit"):
                # Gated or not editable by this user — skip.
                continue
            if not q.get("answer") or q["answer"] in _SENTINELS:
                is_multi = QUESTION_TYPES.get(qkey) == "MULTISELECT"
                fallback = '["YES"]' if is_multi else "YES"
                save_r = await client.post(
                    f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
                    json={"answer": fallback},
                    headers=_hdr(_OWNER),
                )
                if save_r.status_code != 200:
                    continue
            r = await client.post(
                f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
                headers=_hdr(_OWNER),
            )
            if r.status_code == 200:
                confirmed.add(qkey)
                progress = True
        if not progress:
            break


@pytest.mark.asyncio
async def test_contributor_confirm_does_not_satisfy_submit_gate(
    client: httpx.AsyncClient,
):
    """A contributor confirming their assigned question is progress only — the
    owner must personally confirm every question before finalize/submit."""
    system_id = await _create_system(client, owner=_OWNER)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    # Owner assigns q0 to the contributor.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/assign",
        json={"assignee_username": _CONTRIB},
        headers=_hdr(_OWNER),
    )
    # Contributor confirms their assigned q0 first (may unlock gated questions).
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_CONTRIB),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_CONTRIB),
    )
    assert r.status_code == 200, r.text
    # q0 is 'confirmed' but NOT owner_confirmed → finalize blocked even after
    # the owner confirms all other questions.
    fresh_state = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    for q in fresh_state.json()["questions"]:
        if q["question_key"] == qkey:
            continue
        await client.post(
            f"/v1/systems/{system_id}/assessment/questions/{q['question_key']}/answer",
            json={"answer": "YES"},
            headers=_hdr(_OWNER),
        )
        await client.post(
            f"/v1/systems/{system_id}/assessment/questions/{q['question_key']}/confirm",
            headers=_hdr(_OWNER),
        )
    q0 = next(q for q in fresh_state.json()["questions"] if q["question_key"] == qkey)
    assert q0["confirmed"] is True
    assert q0["owner_confirmed"] is False
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=_hdr(_OWNER)
    )
    assert r.status_code == 422, r.text
    # Owner personally confirms q0 → finalize passes.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_locked_assessment_is_read_only(client: httpx.AsyncClient):
    """After submit the assessment is locked: editable=false and edits 409."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    assert state["editable"] is True
    await _confirm_all_as_owner(client, system_id, state)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "done"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    locked = r.json()
    assert locked["editable"] is False
    assert locked["status_label"] == "locked"
    # Any edit now 409s.
    qkey = state["questions"][0]["question_key"]
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "post-lock edit"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 409, r.text
    # state read still works and reports editable=false + per-question can_edit=false.
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    assert st.json()["editable"] is False
    assert all(not q["can_edit"] for q in st.json()["questions"])


@pytest.mark.asyncio
async def test_submit_advances_compliance_assessment_status(
    client: httpx.AsyncClient,
):
    """/submit atomically advances the compliance Assessment row (owner's tab)."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.assessment import Assessment
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    system_id = await _create_system(client)
    state = await _open(client, system_id)
    # /open creates the current compliance Assessment and scopes this cycle's
    # question_states to it — use that id (no manual seeding needed now that state
    # is per-assessment).
    assessment_id = state["assessment_id"]
    assert assessment_id

    await _confirm_all_as_owner(client, system_id, state)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "done"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text

    async with AsyncSession(engine) as s:
        row = (
            await s.execute(select(Assessment).where(Assessment.id == assessment_id))
        ).scalar_one()
        assert row.status == "pending_review"


@pytest.mark.asyncio
async def test_can_edit_false_for_contributor_on_unassigned(
    client: httpx.AsyncClient,
):
    system_id = await _create_system(client, owner=_OWNER)
    await _open(client, system_id)
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CONTRIB)
    )
    assert st.status_code == 200, st.text
    # A plain contributor is assigned nothing → can_edit false everywhere.
    assert all(not q["can_edit"] for q in st.json()["questions"])


# ── iteration 3 (#348): CO issue / reject ────────────────────────────────────


_CO = "officer1"


async def _submit_as_owner(client: httpx.AsyncClient) -> str:
    """Create, open, owner-confirm all, and submit — leaving the system in
    pending_review (locked, ready for the CO)."""
    system_id = await _create_system(client)
    # Assign the compliance officer as the compliance "New Assessment" modal does
    # (→ /workflow/assign), so this helper exercises the assigned-CO path.
    r = await client.post(
        f"/v1/systems/{system_id}/workflow/assign",
        json={"compliance_officer_username": _CO},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    state = await _open(client, system_id)
    await _confirm_all_as_owner(client, system_id, state)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "done"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    return system_id


async def _co_confirm_all(
    client: httpx.AsyncClient, system_id: str, user: str = _CO
) -> None:
    """CO confirms every question — the #498 issue gate. Confirming all keys is safe:
    the gate only requires every non-gated key to be confirmed, so extra (gated) keys
    are ignored. Persisted via the co-answers autosave endpoint."""
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {}, "confirmed_keys": list(ASSESSMENT_QUESTION_KEYS)},
        headers=_hdr(user),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_co_issue_sets_approved_and_immutable(client: httpx.AsyncClient):
    system_id = await _submit_as_owner(client)
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tier"] == "high"
    assert body["workflow_status"] == "approved"
    assert body["editable"] is False
    # Immutable: the owner can no longer edit.
    qkey = body["questions"][0]["question_key"]
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "post-issue edit"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_co_can_comment_while_locked_owner_cannot(client: httpx.AsyncClient):
    """The reviewing CO may comment on a question while the cycle is locked for
    review (pending_review); the owner, locked out, may not."""
    system_id = await _submit_as_owner(client)
    qkey = "Scope_1"
    # CO leaves an optional comment (no answer change) — always allowed.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Reviewed and agree with the owner's answer."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # The owner cannot comment on the locked cycle (stays the documented 409).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "owner trying to comment"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_co_comment_visible_to_owner_after_approve(client: httpx.AsyncClient):
    """A CO's review comment persists on the (per-cycle) question and is readable by
    the owner once the assessment is approved."""
    system_id = await _submit_as_owner(client)
    qkey = "Scope_1"
    body_text = "CO note: evidence supports this answer."
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": body_text},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # Owner reads the approved cycle's comments (systems:read, read-only).
    r = await client.get(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    bodies = [c["body"] for c in r.json()]
    assert body_text in bodies


@pytest.mark.asyncio
async def test_issue_blocked_when_co_changes_answer_without_comment(
    client: httpx.AsyncClient,
):
    """A CO answer change (co_draft differs from the owner's submission) must carry a
    CO comment explaining it — else /issue is 422. Commenting unblocks the issue."""
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    system_id = await _submit_as_owner(client)
    # _submit_as_owner sets every owner answer to "YES" via _confirm_all_as_owner.
    # The CO overrides Scope_1 to "NO" — a genuine change from the owner's "YES".
    qkey = "Scope_1"
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={
            "answers": {qkey: ["NO"]},
            "confirmed_keys": list(ASSESSMENT_QUESTION_KEYS),
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # Blocked: the changed answer has no CO comment.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text
    assert "change" in r.text.lower()
    # CO comments on the changed question, then issue succeeds.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Changed to NO: system is not in scope after re-review."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "approved"


@pytest.mark.asyncio
async def test_co_issue_blocked_when_changed_answer_is_stale(client: httpx.AsyncClient):
    """Rule C (CO flow), server-derived: when the CO changes a PREVIOUSLY-CONFIRMED
    answer, the server stamps co_answer_changed_at from the persisted draft+confirmations
    (not trusted from the client). A comment recorded before that stamp no longer counts,
    so /issue is 422; a fresh comment after it unblocks. The client cannot bypass the gate
    by omitting a stale flag — there isn't one."""
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    system_id = await _submit_as_owner(client)
    # Use Scope_2 (MULTISELECT with options Defense / Research / NOT_APPLICABLE).
    # _submit_as_owner stores "YES" for every question as a plain string; the CO
    # switches between two real MULTISELECT values so "restore to owner's answer" is
    # not an issue — neither ["Defense"] nor ["Research"] equals the owner's "YES".
    qkey = "Scope_2"
    all_keys = list(ASSESSMENT_QUESTION_KEYS)
    # Save 1: CO sets the answer to ["Defense"] and confirms it.
    # An old comment justifies this first change from the owner's value.
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {qkey: ["Defense"]}, "confirmed_keys": all_keys},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Old rationale for Defense."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # Save 2: CO changes the ALREADY-CONFIRMED answer to ["Research"] (still re-sends
    # it confirmed). The server derives the post-confirmation change and stamps
    # co_answer_changed_at.
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {qkey: ["Research"]}, "confirmed_keys": all_keys},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert qkey in (r.json().get("co_answer_changed_at") or {})
    # The old comment predates the stamp → blocked, even though the client sent no stale
    # flag and re-sent the answer as confirmed.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text
    assert "change" in r.text.lower()
    # A fresh comment recorded after the stamp unblocks the issue.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Fresh rationale for Research after the re-change."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "approved"


@pytest.mark.asyncio
async def test_co_revert_to_owner_answer_after_confirm_requires_fresh_comment(
    client: httpx.AsyncClient,
):
    """#554 (CO flow): the CO changes the owner's YES to NO, comments and confirms, then
    reverts to YES (the owner's answer). The revert is a post-confirmation change, so
    the earlier comment is void — /issue is 422 until a fresh CO comment is recorded,
    even though the effective answer equals the owner baseline again."""
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    system_id = await _submit_as_owner(client)
    # _submit_as_owner answers every question "YES"; Scope_1 is a binary YES/NO.
    qkey = "Scope_1"
    all_keys = list(ASSESSMENT_QUESTION_KEYS)
    # CO changes YES → NO and confirms it, with a comment justifying the change.
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {qkey: ["NO"]}, "confirmed_keys": all_keys},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Changed to NO after re-review."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # CO reverts the confirmed NO back to the owner's YES and re-confirms.
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {qkey: ["YES"]}, "confirmed_keys": all_keys},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert qkey in (r.json().get("co_answer_changed_at") or {})
    # The earlier comment predates the revert → blocked.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text
    assert "change" in r.text.lower()
    # A fresh comment after the revert unblocks the issue.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Reverted to YES: owner's answer holds after all."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "approved"


@pytest.mark.asyncio
async def test_co_restoring_multiselect_answer_is_not_a_change(
    client: httpx.AsyncClient,
):
    """Regression: a CO draft that restores the owner's MULTISELECT answer — same
    options, reordered — must NOT count as a change at /issue, so no comment is
    required. A raw-string compare would differ (the owner's JSON.stringify form has no
    spaces, the backend json.dumps form does; order differs too); the gate canonicalizes
    with _norm_answer."""
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    system_id = await _create_system(client)
    r = await client.post(
        f"/v1/systems/{system_id}/workflow/assign",
        json={"compliance_officer_username": _CO},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    await _open(client, system_id)
    # Scope_1=YES ungates Scope_2 (a MULTISELECT). Owner answers it in the frontend's
    # JSON.stringify form (no spaces).
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_1/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_2/answer",
        json={"answer": '["Defense","Research"]'},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    state = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    await _confirm_all_as_owner(client, system_id, state)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "done"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # CO restores the SAME Scope_2 answer, reordered — not a change, so no comment.
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={
            "answers": {"Scope_2": ["Research", "Defense"]},
            "confirmed_keys": list(ASSESSMENT_QUESTION_KEYS),
            "stale_keys": [],
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "approved"


@pytest.mark.asyncio
async def test_co_issue_rejects_co_answers_differing_from_saved_draft(
    client: httpx.AsyncClient,
):
    """#504 — the issue gate validates applicability against the persisted CO draft,
    but the dossier records body.co_answers. Sending co_answers that differ from the
    saved draft (an edit that never autosaved) is rejected with 409 so the audited
    decision and the gate can never read a different review revision."""
    system_id = await _submit_as_owner(client)
    await _co_confirm_all(client, system_id)
    # Nothing saved into co_draft_answers (helper persisted answers={}), yet the
    # client sends edits with the issue call → mismatch → 409.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={
            "tier": "high",
            "co_answers": {"Scope_1": ["YES"]},
            "confirmed": True,
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 409, r.text
    # Once the same edits are persisted via the autosave route, the issue succeeds.
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={
            "answers": {"Scope_1": ["YES"]},
            "confirmed_keys": list(ASSESSMENT_QUESTION_KEYS),
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # A CO answer change needs a comment before issuing.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/Scope_1/comments",
        json={"body": "CO override rationale."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={
            "tier": "high",
            "co_answers": {"Scope_1": ["YES"]},
            "confirmed": True,
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_co_issue_requires_confirmation_checkbox(client: httpx.AsyncClient):
    system_id = await _submit_as_owner(client)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": False},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_co_transparency_blocked_for_prohibited(client: httpx.AsyncClient):
    system_id = await _submit_as_owner(client)
    # transparency + prohibited is rejected; all other tiers are allowed.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "prohibited", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_co_issue_rejects_unissuable_tier(client: httpx.AsyncClient):
    system_id = await _submit_as_owner(client)
    # gpai-* tiers are not issuable by the CO (schema validation → 422).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "gpai-systemic", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_co_reject_returns_to_owner_editable_again(client: httpx.AsyncClient):
    system_id = await _submit_as_owner(client)
    # Reject requires a note.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/reject",
        json={"note": ""},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text
    note = "Please add evidence for question 3."
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/reject",
        json={"note": note},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["workflow_status"] == "returned"
    # Owner sees it as 'under_review' (label mapping) and can edit again.
    assert body["status_label"] == "under_review"
    assert body["editable"] is True
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    owner_state = st.json()
    assert owner_state["editable"] is True
    # #482: the CO's rejection note is surfaced to the owner in GET /state so the
    # ping-pong is visible in the UI, not only in the email.
    assert owner_state["review_note"] is not None
    assert owner_state["review_note"]["note"] == note
    assert owner_state["review_note"]["author"] == _CO
    assert owner_state["review_note"]["created_at"]

    # After the owner resubmits (confirmations persist across the bounce), the cycle
    # is no longer `returned`, so the review_note clears.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "fixed"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "pending_review"
    st = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    assert st.json()["review_note"] is None


@pytest.mark.asyncio
async def test_co_cannot_issue_before_submit(client: httpx.AsyncClient):
    system_id = await _create_system(client)
    await _open(client, system_id)
    # Not yet submitted (not pending_review) → 409.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 409, r.text


# ── review-feedback regression tests (PR #358 bot findings) ───────────────────


@pytest.mark.asyncio
async def test_assign_rejects_unregistered_username(client: httpx.AsyncClient):
    """Assignment must be the owner or a registered contributor (no arbitrary
    account delegation / notify spam)."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/assign",
        json={"assignee_username": "stranger99"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_non_assignee_cannot_comment(client: httpx.AsyncClient):
    """A contributor may not comment on a question that isn't assigned to them."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    qkey = state["questions"][0]["question_key"]
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "I shouldn't be able to post this"},
        headers=_hdr(_CONTRIB),
    )
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_comment_delete_scoped_to_question(client: httpx.AsyncClient):
    """A comment id from another question on the same system must not be deletable
    through a mismatched question_key in the URL (→ 404, not a cross-question delete)."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    q1 = state["questions"][0]["question_key"]
    q2 = state["questions"][1]["question_key"]
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{q1}/comments",
        json={"body": "comment on q1"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    comment_id = r.json()["id"]
    # Delete via the WRONG question's path → not found.
    r = await client.delete(
        f"/v1/systems/{system_id}/assessment/questions/{q2}/comments/{comment_id}",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 404, r.text
    # Correct path still works.
    r = await client.delete(
        f"/v1/systems/{system_id}/assessment/questions/{q1}/comments/{comment_id}",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 204, r.text


@pytest.mark.asyncio
async def test_assignment_and_comment_mutations_locked_after_submit(
    client: httpx.AsyncClient,
):
    """Once submitted (pending_review), assign/unassign/comment all 409 — the
    assessment is immutable per the documented locked UX."""
    system_id = await _submit_as_owner(client)
    qkey = (
        await client.get(f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO))
    ).json()["questions"][0]["question_key"]
    # unassign
    r = await client.delete(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/assign",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 409, r.text
    # comment create
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "late comment"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_issue_without_assigned_co_allows_any_approver(client: httpx.AsyncClient):
    """Loose CO model (by design): when no compliance officer is assigned (e.g. the
    registry's direct "Start assessment" path), any systems:approve caller may issue.
    A specific assigned CO is only enforced when one was set via /workflow/assign."""
    # _create_system does NOT assign a CO; confirm + submit manually.
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    await _confirm_all_as_owner(client, system_id, state)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "done"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "approved"


@pytest.mark.asyncio
async def test_co_issue_blocked_until_all_confirmed(client: httpx.AsyncClient):
    """#498 — the CO must confirm every (non-gated) question before issuing. Mirrors
    the owner's submit gate: issuing without full CO confirmation is 422; once the CO
    has confirmed all, the issue succeeds."""
    system_id = await _submit_as_owner(client)
    # No CO confirmations yet → 422 even with a valid tier + checkbox.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text
    assert "confirm" in r.json()["detail"].lower()
    # Confirm all → issue now succeeds.
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "approved"


@pytest.mark.asyncio
async def test_co_answers_persist_confirmed_keys(client: httpx.AsyncClient):
    """#498 — the co-answers autosave persists the CO's confirm progress, and
    GET /state surfaces it as co_confirmed_keys (so the sidebar re-seeds on reload)."""
    system_id = await _submit_as_owner(client)
    r0 = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO)
    )
    keys = [q["question_key"] for q in r0.json()["questions"]][:2]
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {}, "confirmed_keys": keys},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    r = await client.get(f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO))
    assert sorted(r.json()["co_confirmed_keys"]) == sorted(keys)


@pytest.mark.asyncio
async def test_reject_clears_co_review_progress(client: httpx.AsyncClient):
    """#498 — a CO reject voids the review of this submission: the confirm progress
    and in-review answer overrides are cleared, so after the owner resubmits the CO
    must confirm the revised answers again before the issue gate opens."""
    system_id = await _submit_as_owner(client)
    # CO records a draft override + confirms every question, then bounces it back.
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS

    await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={
            "answers": {"Scope_1": ["YES"]},
            "confirmed_keys": list(ASSESSMENT_QUESTION_KEYS),
        },
        headers=_hdr(_CO),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/reject",
        json={"note": "please revise"},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    # Both maps are cleared on reject.
    st = (
        await client.get(f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO))
    ).json()
    assert st["co_confirmed_keys"] == []
    assert st["co_draft_answers"] == {}
    # Owner resubmits (answers unchanged → still owner-confirmed).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    # Issuing is blocked again until the CO re-confirms the resubmitted answers.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text


# ── R2-2: issuing a classification generates obligations + requirements ──────


async def _count_governance(system_id: str) -> tuple[int, int]:
    """(#obligations, #requirements) for a system, read straight from the DB."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.obligation import Obligation
    from ai_trust_persistence.models.requirement import Requirement
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import AsyncSession

    async with AsyncSession(engine) as s:
        obl = (
            await s.execute(
                select(func.count())
                .select_from(Obligation)
                .where(Obligation.ai_system_id == system_id)
            )
        ).scalar_one()
        req = (
            await s.execute(
                select(func.count())
                .select_from(Requirement)
                .where(Requirement.ai_system_id == system_id)
            )
        ).scalar_one()
    return obl, req


@pytest.mark.asyncio
async def test_issue_high_tier_generates_obligations_and_requirements(
    client: httpx.AsyncClient,
):
    """Issuing a high-risk classification generates the governance chain atomically
    in the same transaction as the approve."""
    system_id = await _submit_as_owner(client)
    assert await _count_governance(system_id) == (0, 0)  # none before issue
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    obligations, requirements = await _count_governance(system_id)
    assert obligations > 0, "high-risk issue must generate obligations"
    assert requirements > 0, "high-risk issue must generate requirements"


@pytest.mark.asyncio
async def test_issue_coerces_pending_org_role_to_provider(client: httpx.AsyncClient):
    """Edge case (#436): if the prefill never resolved an organisation role, it is
    still "pending" when the CO issues. A *completed* classification must never
    carry "pending" — the issue handler coerces it to the conservative EU AI Act
    default (provider) so the row shows a concrete role and still generates its
    governance chain."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.ai_system import AISystem
    from sqlalchemy.ext.asyncio import AsyncSession

    system_id = await _submit_as_owner(client)
    # Force the unresolved-role case: reset the live role to "pending" while locked.
    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        row.org_role = "pending"
        await s.commit()

    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "transparency": True, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text

    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        assert row.org_role == "provider", (
            "a completed assessment must not stay 'pending'"
        )
    obligations, _ = await _count_governance(system_id)
    assert obligations > 0, "coerced provider role must still generate obligations"


@pytest.mark.asyncio
async def test_issue_persists_co_chosen_org_role(client: httpx.AsyncClient):
    """#498: the CO may confirm/adjust the organisation role on the issue page. An
    explicit role in the issue body wins over whatever prefill resolved and is
    persisted on both the live row and the frozen assessment snapshot."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.ai_system import AISystem
    from sqlalchemy.ext.asyncio import AsyncSession

    system_id = await _submit_as_owner(client)
    # Prefill resolved some role; the CO overrides it to deployer at issue time.
    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        row.org_role = "provider"
        await s.commit()

    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={
            "tier": "high",
            "transparency": True,
            "org_role": "deployer",
            "confirmed": True,
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["org_role"] == "deployer"

    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        assert row.org_role == "deployer", "CO's role choice must win over prefill"


@pytest.mark.asyncio
async def test_issue_rejects_invalid_org_role(client: httpx.AsyncClient):
    """#498: an org role outside ISSUABLE_ROLES is rejected by schema validation."""
    system_id = await _submit_as_owner(client)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "org_role": "overlord", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_issued_cycle_shows_co_final_answers_to_owner(
    client: httpx.AsyncClient,
):
    """#498: once the CO issues, the owner's view of the assessment must show the CO's
    FINAL per-question answers (not the owner's submitted ones) so the questionnaire is
    consistent with the issued classification. The overridden question is flagged
    `co_overridden`; untouched questions keep the owner answer and are not flagged."""
    from app.assessment_catalogue import ASSESSMENT_QUESTION_KEYS, QUESTION_TYPES

    system_id = await _submit_as_owner(client)

    # Pick a plain PREDEFINED (single-value) question the CO will override.
    qkey = next(
        k for k in ASSESSMENT_QUESTION_KEYS if QUESTION_TYPES.get(k) == "PREDEFINED"
    )
    # CO overrides that one answer to "NO" and confirms every question (issue gate).
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={
            "answers": {qkey: ["NO"]},
            "confirmed_keys": list(ASSESSMENT_QUESTION_KEYS),
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text

    # A CO answer change requires a comment explaining it before issuing.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "CO override: not in scope after reviewing the evidence."},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "high", "co_answers": {qkey: ["NO"]}, "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text

    # The OWNER opens the finished assessment — must see the CO's final answer.
    state = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    by_key = {q["question_key"]: q for q in state["questions"]}
    assert by_key[qkey]["answer"] == "NO", "owner must see the CO's issued answer"
    assert by_key[qkey]["co_overridden"] is True
    # An untouched question is not flagged and keeps its own (owner/AI) answer.
    other = next(k for k in ASSESSMENT_QUESTION_KEYS if k != qkey)
    assert by_key[other]["co_overridden"] is False


@pytest.mark.asyncio
async def test_co_draft_answers_autosave_persist_and_nondestructive(
    client: httpx.AsyncClient,
):
    """#481: the CO's in-review answer overrides are saved server-side, returned by
    GET /state, and never touch the owner's submitted question_states answers."""
    system_id = await _submit_as_owner(client)
    before = (
        await client.get(f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO))
    ).json()
    qkey = before["questions"][0]["question_key"]
    owner_answer_before = before["questions"][0]["answer"]

    draft = {qkey: ["YES"], "High_Risk_2": ["EMPLOYMENT_AND_WORKER_MANAGEMENT"]}
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": draft},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["co_draft_answers"] == draft

    # Persisted: a fresh read (as if the CO left and returned) still carries them.
    after = (
        await client.get(f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO))
    ).json()
    assert after["co_draft_answers"] == draft
    # Non-destructive: the owner's submitted answer for that question is unchanged.
    q = next(x for x in after["questions"] if x["question_key"] == qkey)
    assert q["answer"] == owner_answer_before


@pytest.mark.asyncio
async def test_co_draft_answers_rejected_when_not_locked(client: httpx.AsyncClient):
    """#481: saving CO review answers is only allowed while the cycle is locked
    (pending_review). An opened-but-not-submitted cycle returns 409."""
    system_id = await _create_system(client)
    await _open(client, system_id)
    r = await client.put(
        f"/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {"Scope_1": ["YES"]}},
        headers=_hdr(_CO),
    )
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_issue_note_snapshotted_and_surfaced_in_state(client: httpx.AsyncClient):
    """#481: the CO's covering comment at /issue is snapshotted on the cycle and
    returned by GET /state so the read-only issued view can show it."""
    system_id = await _submit_as_owner(client)
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={
            "tier": "high",
            "confirmed": True,
            "note": "Reviewed — agree with high-risk.",
        },
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status_label"] == "approved"
    assert r.json()["co_issued_note"] == "Reviewed — agree with high-risk."

    # A fresh read still carries it.
    after = (
        await client.get(f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_CO))
    ).json()
    assert after["co_issued_note"] == "Reviewed — agree with high-risk."


@pytest.mark.asyncio
async def test_issue_minimal_tier_generates_no_obligations(
    client: httpx.AsyncClient,
):
    """A minimal-risk classification has no EU AI Act obligations — generation is a
    no-op (not an error)."""
    system_id = await _submit_as_owner(client)
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": "minimal_no", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    assert await _count_governance(system_id) == (0, 0)


@pytest.mark.asyncio
async def test_state_has_qualifying_comment_tracks_change_gate(
    client: httpx.AsyncClient,
):
    """/state.has_qualifying_comment mirrors the confirm gate (rule C): true for a
    changed answer that has any comment (even one made before the change), then false
    again once the answer is re-changed after being confirmed, until a fresh comment is
    added. Lets the frontend enable Confirm exactly as the backend will accept."""

    def _q(state: dict, key: str) -> dict:
        return next(x for x in state["questions"] if x["question_key"] == key)

    system_id = await _create_system(client)
    await _open_with_concrete(client, system_id)  # Scope_1 → HIGH "YES"
    qkey = "Scope_1"
    # Comment BEFORE the change.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "pre-change note"},
        headers=_hdr(_OWNER),
    )
    # Change the answer.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    # Rule C: a pre-change comment qualifies while the answer has not been confirmed.
    assert _q(st, qkey)["has_qualifying_comment"] is True
    # Confirm, then re-change → the old comment is voided (needs_fresh_comment).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    assert _q(st, qkey)["has_qualifying_comment"] is False
    # A fresh comment after the re-change → qualifies again.
    fresh = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "post-re-change justification"},
        headers=_hdr(_OWNER),
    )
    assert fresh.status_code == 200, fresh.text
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    assert _q(st, qkey)["has_qualifying_comment"] is True
    # Deleting that fresh comment must re-void the change: the old pre-change comment
    # (before answer_changed_at) does NOT qualify again.
    r = await client.delete(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments/{fresh.json()['id']}",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 204, r.text
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    assert _q(st, qkey)["has_qualifying_comment"] is False


@pytest.mark.asyncio
async def test_revert_to_confirmed_answer_restores_confirmation(
    client: httpx.AsyncClient,
):
    """Reverting an answer back to the confirmed value restores the confirmation
    automatically and clears the needs_fresh_comment gate — no fresh comment required."""

    def _q(state: dict, key: str) -> dict:
        return next(x for x in state["questions"] if x["question_key"] == key)

    system_id = await _create_system(client)
    await _open_with_concrete(client, system_id)  # Scope_1 → HIGH "YES"
    qkey = "Scope_1"

    # Change answer and add comment, then confirm.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "switching to NO"},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text

    # Change away from the confirmed value → confirmed=False, gate active.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    assert _q(st, qkey)["confirmed"] is False
    assert _q(st, qkey)["has_qualifying_comment"] is False

    # Revert back to the confirmed value → confirmation restored, no comment needed.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "NO"},
        headers=_hdr(_OWNER),
    )
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    assert _q(st, qkey)["confirmed"] is True
    assert _q(st, qkey)["has_qualifying_comment"] is True

    # Sanity: changing to a different value (not the confirmed one) still requires
    # a fresh comment and unconfirms.
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    st = (
        await client.get(
            f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
        )
    ).json()
    assert _q(st, qkey)["confirmed"] is False
    assert _q(st, qkey)["has_qualifying_comment"] is False


async def _issue_as_co(client: httpx.AsyncClient, system_id: str, tier: str = "high"):
    # #498 — the CO must confirm every question before issuing.
    await _co_confirm_all(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/issue",
        json={"tier": tier, "transparency": tier == "high", "confirmed": True},
        headers=_hdr(_CO),
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_start_new_after_approved_creates_fresh_cycle(
    client: httpx.AsyncClient,
):
    """Once approved, Start-new archives the old cycle and opens a fresh, blank one;
    the old cycle's answers stay frozen and viewable by id."""
    system_id = await _submit_as_owner(client)
    first = await _issue_as_co(client, system_id, "high")
    first_id = first["assessment_id"]
    assert first["workflow_status"] == "approved"

    # Start a new cycle.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/start-new", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text
    second = r.json()
    # A different assessment id, and a fresh (not-approved, editable) cycle.
    assert second["assessment_id"] != first_id
    assert second["workflow_status"] != "approved"
    assert second["editable"] is True
    # The old cycle is still readable by id, read-only, with its frozen high tier.
    old = await client.get(
        f"/v1/systems/{system_id}/assessment/state?assessment_id={first_id}",
        headers=_hdr(_OWNER),
    )
    assert old.status_code == 200, old.text
    old_body = old.json()
    assert old_body["assessment_id"] == first_id
    assert old_body["editable"] is False
    assert old_body["tier"] == "high"

    # Each cycle's compliance Assessment is titled with its sequence number (#N),
    # so obligations/requirements filters can distinguish cycles.
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.assessment import Assessment
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    async with AsyncSession(engine) as s:
        titles = (
            (
                await s.execute(
                    select(Assessment.title).where(Assessment.ai_system_id == system_id)
                )
            )
            .scalars()
            .all()
        )
    assert any(t.endswith("(#1)") for t in titles), titles
    assert any(t.endswith("(#2)") for t in titles), titles


@pytest.mark.asyncio
async def test_start_new_on_unapproved_opens_same_cycle(client: httpx.AsyncClient):
    """If the current cycle is NOT approved, Start-new just opens it — no new cycle,
    nothing archived (cycles are sequential)."""
    system_id = await _create_system(client)
    opened = await _open(client, system_id)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/start-new", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text
    assert r.json()["assessment_id"] == opened["assessment_id"]


@pytest.mark.asyncio
async def test_state_by_unknown_assessment_id_404(client: httpx.AsyncClient):
    system_id = await _create_system(client)
    await _open(client, system_id)
    r = await client.get(
        f"/v1/systems/{system_id}/assessment/state?assessment_id=ASS-NOPE0000",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_new_cycle_states_are_isolated(client: httpx.AsyncClient):
    """Answers/confirmations from an approved cycle do not bleed into a new cycle."""
    system_id = await _submit_as_owner(client)
    first = await _issue_as_co(client, system_id, "high")
    first_id = first["assessment_id"]
    # Old cycle: at least some questions owner-confirmed (gated questions whose
    # gate was never triggered remain unconfirmed — that's intentional; the
    # submit gate excludes them too, so the cycle was still submittable).
    assert any(q["owner_confirmed"] for q in first["questions"])

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/start-new", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["assessment_id"] != first_id
    # Fresh cycle: nothing confirmed yet.
    assert all(not q["owner_confirmed"] for q in second["questions"])


@pytest.mark.asyncio
async def test_frozen_cycle_transparency_survives_live_flag_edit(
    client: httpx.AsyncClient,
):
    """A historical cycle's transparency reads the Assessment snapshot, not the
    live system row — so editing is_chatbot/generates_synthetic_content after
    approval must NOT change what the frozen cycle reports (review: :605)."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.ai_system import AISystem
    from sqlalchemy.ext.asyncio import AsyncSession

    system_id = await _submit_as_owner(client)
    first = await _issue_as_co(client, system_id, "high")
    first_id = first["assessment_id"]
    assert first["transparency"] is True  # high + transparency issued

    # Supersede it with a new cycle so the first becomes a frozen historical cycle
    # (a current-but-approved cycle still tracks the live row by design; the
    # snapshot only governs a superseded read).
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/start-new", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text

    # Owner later flips the live transparency-input flags off on the system row.
    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        row.is_chatbot = False
        row.generates_synthetic_content = False
        row.co_issued_transparency = False
        await s.commit()

    # The frozen cycle still reports transparency from its snapshot.
    old = await client.get(
        f"/v1/systems/{system_id}/assessment/state?assessment_id={first_id}",
        headers=_hdr(_OWNER),
    )
    assert old.status_code == 200, old.text
    assert old.json()["transparency"] is True


@pytest.mark.asyncio
async def test_list_comments_scoped_to_viewed_cycle(client: httpx.AsyncClient):
    """Comments are per-cycle: ?assessment_id= returns the viewed cycle's comments,
    and the default (current cycle) does not leak an old cycle's comments."""
    system_id = await _create_system(client)
    first = await _open(client, system_id)
    first_id = first["assessment_id"]
    qkey = first["questions"][0]["question_key"]
    # A comment on the first cycle.
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "first-cycle note"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text

    # Approve + start a fresh cycle.
    await _confirm_all_as_owner(client, system_id, first)
    await client.post(
        f"/v1/systems/{system_id}/workflow/assign",
        json={"compliance_officer_username": _CO},
        headers=_hdr(_OWNER),
    )
    await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "done"},
        headers=_hdr(_OWNER),
    )
    await _issue_as_co(client, system_id, "high")
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/start-new", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text

    # The current cycle has no comments on that question…
    cur = await client.get(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        headers=_hdr(_OWNER),
    )
    assert cur.status_code == 200, cur.text
    assert cur.json() == []
    # …but the first cycle's comment is still readable by its id.
    old = await client.get(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments"
        f"?assessment_id={first_id}",
        headers=_hdr(_OWNER),
    )
    assert old.status_code == 200, old.text
    bodies = [c["body"] for c in old.json()]
    assert "first-cycle note" in bodies


@pytest.mark.asyncio
async def test_list_comments_unopened_system_does_not_create_assessment(
    client: httpx.AsyncClient,
):
    """A GET of comments on a never-opened system is read-only: it returns [] and
    must NOT flush a new Assessment row (review: :849)."""
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.assessment import Assessment
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import AsyncSession

    system_id = await _create_system(client)
    # A valid question key; the system has never been /open-ed, so no cycle exists.
    r = await client.get(
        f"/v1/systems/{system_id}/assessment/questions/Scope_1/comments",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json() == []
    async with AsyncSession(engine) as s:
        n = (
            await s.execute(
                select(func.count())
                .select_from(Assessment)
                .where(Assessment.ai_system_id == system_id)
            )
        ).scalar_one()
    assert n == 0, "read-only comment GET must not create an Assessment"


# ── prefill pipeline: what /open stores, failure policy, endpoint parity ──────


def _stored(store: dict, prefix: str) -> list[str]:
    return sorted(k for k in store if k.startswith(prefix))


@pytest.mark.asyncio
async def test_open_runs_the_prefill_pipeline_with_the_assessment_hooks(
    client: httpx.AsyncClient,
):
    """/open's background process IS the shared prefill pipeline, called with the
    assessment's two persistence hooks."""
    from app.assessment_prefill_pipeline import run_assessment_prefill_pipeline as real

    system_id = await _create_system(client)
    spy = AsyncMock(wraps=real)
    with patch("app.routers.assessment.run_assessment_prefill_pipeline", spy):
        await _open(client, system_id)

    spy.assert_awaited_once()
    assert spy.await_args.args[0] == system_id
    assert callable(spy.await_args.kwargs["batch_callback"])
    assert callable(spy.await_args.kwargs["on_questionnaire_done"])


@pytest.mark.asyncio
async def test_open_stores_questionnaire_then_classification_results(
    client: httpx.AsyncClient, object_store: dict
):
    """After /open both pipelines have saved their result, and the classification
    was run on exactly the questionnaire result that was just saved."""
    system_id = await _create_system(client)
    await _open(client, system_id)

    q_keys = _stored(object_store, f"questionnaire-results/{system_id}/")
    c_keys = _stored(object_store, f"classification-results/{system_id}/")
    assert len(q_keys) == 1 and len(c_keys) == 1

    classification = object_store[c_keys[0]]
    assert classification["questionnaire_run_key"] == q_keys[0]
    assert classification["classifications"], "stub classifies the active labels"
    assert classification["skipped_labels"] == []


@pytest.mark.asyncio
async def test_label_classification_failure_does_not_fail_the_prefill(
    client: httpx.AsyncClient,
):
    """Step 2 failing as a whole sets prefill_failed so the owner can retry, but the
    questionnaire answers are still prefilled (the tier stays pending until retry succeeds)."""
    system_id = await _create_system(client)
    with patch(
        "app.assessment_prefill_pipeline.run_classification",
        new_callable=AsyncMock,
        side_effect=RuntimeError("classification down"),
    ):
        state = await _open(client, system_id)

    assert state["prefill_failed"] is True
    assert state["prefill_pending"] is False
    by_key = {q["question_key"]: q for q in state["questions"]}
    assert by_key["Scope_1"]["answer"] == "NOT_ENOUGH_INFORMATION"
    assert state["tier"] == "pending"


@pytest.mark.asyncio
async def test_all_questionnaire_batches_failing_marks_the_prefill_failed(
    client: httpx.AsyncClient, object_store: dict
):
    """No usable questionnaire result is a failure the owner can retry — not a
    silently empty prefill — and the classification step is not run."""
    from app.llm.parsing import LLMParseError

    system_id = await _create_system(client)
    with patch(
        "app.questionnaire_pipeline.parse_with_retry",
        new_callable=AsyncMock,
        side_effect=LLMParseError("simulated batch failure"),
    ):
        state = await _open(client, system_id)

    assert state["prefill_failed"] is True
    assert state["prefill_pending"] is False
    assert all(not q["answer"] for q in state["questions"])
    assert _stored(object_store, f"questionnaire-results/{system_id}/") == []
    assert _stored(object_store, f"classification-results/{system_id}/") == []


@pytest.mark.asyncio
async def test_swagger_pipelines_match_what_the_assessment_start_ran(
    client: httpx.AsyncClient, object_store: dict
):
    """Parity: the two Swagger endpoints run the same pipelines as the assessment.

    With the same (deterministic stub) input, /questionnaire-llm-run returns the
    questionnaire result /open produced, and /classification-llm-run on the key /open
    saved returns the classifications /open stored."""
    system_id = await _create_system(client)
    await _open(client, system_id)

    (q_key,) = _stored(object_store, f"questionnaire-results/{system_id}/")
    (c_key,) = _stored(object_store, f"classification-results/{system_id}/")
    from_open_questionnaire = object_store[q_key]
    from_open_classification = object_store[c_key]

    q = await client.post(
        f"/v1/systems/{system_id}/questionnaire-llm-run", json={}, headers=_hdr(_OWNER)
    )
    assert q.status_code == 200, q.text
    assert q.json()["result"] == from_open_questionnaire

    c = await client.post(
        f"/v1/systems/{system_id}/classification-llm-run",
        json={"questionnaire_run_key": q_key},
        headers=_hdr(_OWNER),
    )
    assert c.status_code == 200, c.text

    def _by_label(result: dict) -> list[dict]:
        return sorted(result["classifications"], key=lambda x: x["labelId"])

    assert _by_label(c.json()["result"]) == _by_label(from_open_classification)
    assert (
        c.json()["result"]["skipped_labels"]
        == from_open_classification["skipped_labels"]
    )


# ── regression: tier must not be silently downgraded on confirm ──────────────


@pytest.mark.asyncio
async def test_confirm_does_not_downgrade_high_risk_tier(
    client: httpx.AsyncClient, object_store: dict
):
    """Regression for the bug where confirm_question re-solved without passing
    questionnaire_result to solve(), causing base_answers={} and HIGH_RISK rules
    to evaluate False → tier silently downgraded to minimal.

    Strategy: open a system (pipeline runs, writes questionnaire + classification to
    object_store); then overwrite the stored classification result with a HIGH_RISK
    pipeline-result; change a question manually; confirm; assert tier is still 'high'.
    """
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models.ai_system import AISystem
    from sqlalchemy.ext.asyncio import AsyncSession

    system_id = await _create_system(client)
    await _open(client, system_id)

    (q_key,) = _stored(object_store, f"questionnaire-results/{system_id}/")
    (c_key,) = _stored(object_store, f"classification-results/{system_id}/")

    # Overwrite classification result to look like a HIGH_RISK pipeline run.
    object_store[c_key] = {
        "questionnaire_run_key": q_key,
        "config_id": "risk_role_classification_config",
        "config_version": "1.0.0",
        "prompt_id": "risk_role_classification",
        "classifications": [
            {
                "labelId": "PROHIBITED",
                "result": False,
                "confidence": 20.0,
                "explanation": "",
            },
            {
                "labelId": "HIGH_RISK",
                "result": True,
                "confidence": 92.0,
                "explanation": "High risk.",
            },
            {
                "labelId": "TRANSPARENCY",
                "result": False,
                "confidence": 30.0,
                "explanation": "",
            },
            {
                "labelId": "PROVIDER",
                "result": True,
                "confidence": 88.0,
                "explanation": "",
            },
            {
                "labelId": "DEPLOYER",
                "result": False,
                "confidence": 40.0,
                "explanation": "",
            },
            {
                "labelId": "IMPORTER",
                "result": False,
                "confidence": 40.0,
                "explanation": "",
            },
            {
                "labelId": "AUTHORISED_REPRESENTATIVE",
                "result": False,
                "confidence": 40.0,
                "explanation": "",
            },
        ],
        "skipped_labels": [],
    }
    # Also set tier=high on the row so the starting state is correct.
    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        row.tier = "high"
        await s.commit()

    # Manually change a question answer (triggers re-solve on confirm).
    state = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    assert state.status_code == 200
    qkey = state.json()["questions"][0]["question_key"]

    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
        json={"answer": "YES"},
        headers=_hdr(_OWNER),
    )
    await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/comments",
        json={"body": "Manual override for test."},
        headers=_hdr(_OWNER),
    )
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text

    async with AsyncSession(engine) as s:
        row = await s.get(AISystem, system_id)
        assert row.tier == "high", (
            f"tier was downgraded to '{row.tier}' — re-solve lost the HIGH_RISK answers"
        )


# ---------------------------------------------------------------------------
# Gated questions, tier/org_role after submit, and audit events (#284)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gated_questions_included_in_attention_count(client: httpx.AsyncClient):
    """Backend attention_count includes gated questions when they have no
    confirmed answer — gated suppression is frontend-only. After stub prefill
    every question (including gated follow-ups) is NOT_ENOUGH_INFORMATION /
    null confidence and needs owner attention."""
    from app.questionnaire_gating import get_all_gated_question_ids

    system_id = await _create_system(client)
    state = await _open(client, system_id)

    # All questions from the stub have null confidence → all need attention.
    all_keys = {q["question_key"] for q in state["questions"]}
    gated = get_all_gated_question_ids(
        {q["question_key"]: q["answer"] for q in state["questions"]}
    )
    # Gated questions are still included in the questions list.
    assert gated & all_keys, "expected some gated questions in state"

    # Backend does not suppress gated questions from attention_count — the full
    # count equals all questions with null confidence (all in stub mode).
    needs_attention_count = sum(1 for q in state["questions"] if q["needs_attention"])
    assert state["attention_count"] == needs_attention_count, (
        "attention_count must equal the number of questions with needs_attention=True"
    )


@pytest.mark.asyncio
async def test_tier_stays_pending_after_owner_submit(client: httpx.AsyncClient):
    """Owner submit (→ pending_review) does not change the classification — tier
    stays as the pipeline left it and org_role is not promoted until the CO issues.
    Documents that submit is a workflow gate only, not a classification step."""
    system_id = await _create_system(client)
    state = await _open(client, system_id)
    tier_before = state["tier"]

    await _confirm_all_as_owner(client, system_id, state)
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/finalize", headers=_hdr(_OWNER)
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/v1/systems/{system_id}/assessment/submit",
        json={"note": "ready for review"},
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["workflow_status"] == "pending_review"

    state_after = await client.get(
        f"/v1/systems/{system_id}/assessment/state", headers=_hdr(_OWNER)
    )
    body = state_after.json()
    assert body["tier"] == tier_before, "submit must not alter the classification tier"
    # org_role is whatever the pipeline set (pending or null) — not 'approved'
    assert body.get("org_role") != "approved", (
        "submit must not promote org_role to an issued state"
    )


@pytest.mark.asyncio
async def test_open_emits_assessment_created_audit_event(client: httpx.AsyncClient):
    """POST /assessment/open writes an assessment.created AuditEvent to the DB.
    Note: the logger also emits assessment.opened at INFO level, but only
    assessment.created is persisted as an AuditEvent row."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from ai_trust_persistence.database import engine
    from ai_trust_persistence.models import AuditEvent

    system_id = await _create_system(client)
    await _open(client, system_id)

    async with AsyncSession(engine) as session:
        row = (
            (
                await session.execute(
                    select(AuditEvent)
                    .where(AuditEvent.action == "assessment.created")
                    .where(AuditEvent.ai_system_id == system_id)
                    .order_by(AuditEvent.created_at.desc())
                )
            )
            .scalars()
            .first()
        )

    assert row is not None, (
        "POST /assessment/open must emit an assessment.created AuditEvent"
    )
    assert row.ai_system_id == system_id


@pytest.mark.asyncio
async def test_confirm_rejects_cleared_multiselect_with_valid_answer_error(
    client: httpx.AsyncClient,
):
    """#388: a MULTISELECT whose selection was removed (UI serialises to "[]") cannot be
    confirmed. The backend rejects it with the "valid answer" 422 BEFORE the comment gate
    runs, so it never asks for a change comment on an empty answer — the UI must not
    either (QuestionView hides the comment hint until a real answer is chosen)."""
    from ai_trust_persistence.database import SessionLocal
    from ai_trust_persistence.models.question_state import QuestionState
    from sqlalchemy import select

    system_id = await _create_system(client)
    state = await _open_with_concrete(client, system_id)
    qkey = "Scope_2"  # MULTISELECT, ungated by Scope_1=YES
    async with SessionLocal() as session:
        qs = (
            await session.execute(
                select(QuestionState).where(
                    QuestionState.assessment_id == state["assessment_id"],
                    QuestionState.question_key == qkey,
                )
            )
        ).scalar_one()
        qs.answer = '["NOT_APPLICABLE"]'
        qs.ai_original_answer = '["NOT_APPLICABLE"]'
        qs.confidence = "high"
        await session.commit()

    # User selects something, then removes the selection (UI serialises to "[]").
    for ans in ('["Defense"]', "[]"):
        r = await client.post(
            f"/v1/systems/{system_id}/assessment/questions/{qkey}/answer",
            json={"answer": ans},
            headers=_hdr(_OWNER),
        )
        assert r.status_code == 200, r.text

    r = await client.post(
        f"/v1/systems/{system_id}/assessment/questions/{qkey}/confirm",
        headers=_hdr(_OWNER),
    )
    assert r.status_code == 422, r.text
    assert "valid answer" in r.text, (
        "empty answer must fail on the 'valid answer' gate, not the comment gate"
    )
