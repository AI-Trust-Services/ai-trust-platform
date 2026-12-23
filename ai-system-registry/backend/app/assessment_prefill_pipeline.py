"""Pipeline 3 — AI-assessment prefill (orchestration).

Runs the two LLM pipelines for an assessment in order:

    1. questionnaire run   — ``questionnaire_pipeline.run_questionnaire_pipeline``
    2. classification run  — ``classification_pipeline.run_classification``
                             (only after step 1 has saved its result)

This module holds **no LLM, validation or storage logic of its own** — it only
sequences the two pipelines (which are also triggered one at a time by
``POST /questionnaire-llm-run`` and ``POST /classification-llm-run``) and decides
how failures propagate. It has no HTTP endpoint: it is started by
``POST /assessment/open`` as a background task.

The caller customises *persistence* through three optional hooks, so the pipelines
themselves stay side-effect free (apart from their object store result files):

* ``batch_callback`` — awaited with each questionnaire batch's results as it
  completes (``/open`` uses it to save answers into ``question_states``).
* ``on_questionnaire_done`` — awaited with the questionnaire output once step 1
  is done, **concurrently with** step 2 (``/open`` uses it to save
  ``assessment_sources`` and clear the "prefill pending" state, so the UI shows
  answers as soon as they are ready — no tier write here).
* ``on_classification_done`` — awaited with the classification output **after**
  both step 2 and ``on_questionnaire_done`` have finished (``/open`` uses it to
  derive and persist ``row.tier`` / ``org_role`` from the solver).

Failure policy:
* step 1 fails → the exception propagates (nothing to classify);
* ``on_questionnaire_done`` raises → the exception propagates;
* step 2 fails as a whole → captured in ``PrefillOutput.classification_error``
  (logged) instead of raised; ``on_classification_done`` is **not** called.
* ``on_classification_done`` raises → the exception propagates.
  Individual label failures are already handled inside ``run_classification``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ai_trust_logging import get_logger
from app.classification_pipeline import (
    DEFAULT_CLASSIFICATION_CONFIG_ID,
    DEFAULT_CLASSIFICATION_PROMPT_ID,
    run_classification,
)
from app.llm.client import resolve_runtime_config
from app.questionnaire_pipeline import (
    DEFAULT_QUESTIONNAIRE_ID,
    DEFAULT_QUESTIONNAIRE_PROMPT_ID,
    run_questionnaire_pipeline,
)

logger = get_logger(__name__)


@dataclass
class PrefillOutput:
    """Result of one prefill run.

    ``questionnaire`` / ``classification`` are the ``{run_key, presigned_url,
    result}`` dicts of the two pipelines. ``classification`` is ``None`` and
    ``classification_error`` is set when step 2 failed as a whole.
    """

    questionnaire: dict[str, Any]
    classification: dict[str, Any] | None = None
    classification_error: Exception | None = None


async def run_assessment_prefill_pipeline(
    system_id: str,
    username: str,
    *,
    questionnaire_id: str = DEFAULT_QUESTIONNAIRE_ID,
    questionnaire_prompt_id: str = DEFAULT_QUESTIONNAIRE_PROMPT_ID,
    classification_config_id: str = DEFAULT_CLASSIFICATION_CONFIG_ID,
    classification_prompt_id: str = DEFAULT_CLASSIFICATION_PROMPT_ID,
    batch_callback: Callable[[list[dict]], Awaitable[None]] | None = None,
    on_questionnaire_done: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    version_ids: list[str] | None = None,
    on_classification_done: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> PrefillOutput:
    """Run the questionnaire pipeline, then the classification pipeline.

    Raises whatever step 1, ``on_questionnaire_done``, or
    ``on_classification_done`` raises; a step-2 failure is returned in
    ``PrefillOutput.classification_error`` (see module docstring).
    """
    # Resolve the LLM provider ONCE for the entire prefill run and pin it across
    # BOTH the questionnaire and classification steps, so the whole assessment is
    # produced by a single provider/model even if an admin changes the BYO config
    # mid-run. The dossier records this one model for the run.
    run_config = await resolve_runtime_config()

    # Step 1 — questionnaire run.
    questionnaire = await run_questionnaire_pipeline(
        system_id=system_id,
        questionnaire_id=questionnaire_id,
        prompt_id=questionnaire_prompt_id,
        username=username,
        batch_callback=batch_callback,
        config=run_config,
        version_ids=version_ids,
    )

    async def _done_hook() -> None:
        if on_questionnaire_done is not None:
            await on_questionnaire_done(questionnaire)

    # Step 2 — classification run, concurrently with the caller's post-step hook.
    classification, hook_outcome = await asyncio.gather(
        run_classification(
            system_id=system_id,
            questionnaire_run_key=questionnaire["run_key"],
            classification_config_id=classification_config_id,
            prompt_id=classification_prompt_id,
            provider_config=run_config,
        ),
        _done_hook(),
        return_exceptions=True,
    )

    # Cancellation (a BaseException) must never be swallowed.
    for outcome in (classification, hook_outcome):
        if isinstance(outcome, BaseException) and not isinstance(outcome, Exception):
            raise outcome

    if isinstance(hook_outcome, Exception):
        raise hook_outcome

    if isinstance(classification, Exception):
        logger.warning(
            "assessment_prefill.classification_failed",
            extra={
                "system_id": system_id,
                "questionnaire_run_key": questionnaire["run_key"],
                "error": str(classification),
            },
        )
        return PrefillOutput(
            questionnaire=questionnaire, classification_error=classification
        )

    # Step 3 — post-classification hook (tier/org_role persist from solver).
    # Only called when classification succeeded; a failure here propagates.
    if on_classification_done is not None:
        await on_classification_done(classification)

    return PrefillOutput(questionnaire=questionnaire, classification=classification)
