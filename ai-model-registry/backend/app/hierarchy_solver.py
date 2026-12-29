"""Hierarchy solver — pure function, no I/O.

Resolves a classification pipeline result to a single risk winner and a list of
role labels, applying optional user overrides and computing confidence bands.

The ``solve()`` function is pure.  ``resolve_latest_for_system()`` is the I/O
wrapper used by both the /resolve router and the per-confirm re-solve in
``confirm_question``; it owns the object store fetch so neither call-site duplicates it.
"""

from __future__ import annotations

import logging

from app import object_store_client
from app.classification_config import DEFAULT_CLASSIFICATION_CONFIG_ID
from app.classification_constants import (
    INDETERMINATE_ANSWERS,
    RISK_HIERARCHY,
    RISK_LABEL_IDS,
    TRANSPARENCY_LABEL_ID,
)
from app.llm.templates import load_questionnaire
from app.questionnaire_tree import eval_label, get_question_ids_from_label
from app.schemas.hierarchy_solver import LabelOverrides, ResolvedLabel, ResolveResponse

logger = logging.getLogger(__name__)

_DEFAULT_THRESHOLDS = {"high": 90, "medium": 60}


def _confidence_band(label_id: str, confidence: float) -> str:
    thresholds = (
        load_questionnaire("hierarchy_solver_config")
        .get("confidence_thresholds", {})
        .get(label_id)
    )
    if thresholds is None:
        logger.warning(
            "hierarchy_solver.missing_threshold_config", extra={"label_id": label_id}
        )
        thresholds = _DEFAULT_THRESHOLDS
    if confidence >= thresholds["high"]:
        return "High"
    if confidence >= thresholds["medium"]:
        return "Medium"
    return "Low"


def _build_answers_map(questionnaire_result: dict) -> dict[str, list[str]]:
    """Build {questionId: [answer values]} from a questionnaire result dict."""
    answers: dict[str, list[str]] = {}
    for entry in questionnaire_result.get("results", []):
        qid = entry.get("questionId")
        if qid:
            answers[qid] = [a["value"] for a in entry.get("answer", []) if "value" in a]
    return answers


def _validate_overrides(
    overrides: LabelOverrides,
    classifications: list[dict],
    all_question_ids: set[str],
) -> None:
    """Raise ValueError (→ 422) for unknown labels/questions or invalid riskWinner."""
    known_label_ids = {c["labelId"] for c in classifications}

    for label_id in overrides.labels:
        if label_id not in known_label_ids:
            raise ValueError(f"Unknown labelId in overrides.labels: '{label_id}'")

    if (
        overrides.risk_winner is not None
        and overrides.risk_winner not in RISK_LABEL_IDS
    ):
        raise ValueError(
            f"riskWinner '{overrides.risk_winner}' is not a valid risk label "
            f"(must be one of {sorted(RISK_LABEL_IDS)})"
        )

    for qid, values in overrides.answers.items():
        if qid not in all_question_ids:
            raise ValueError(f"Unknown questionId in overrides.answers: '{qid}'")
        invalid = [v for v in values if v is None or v in INDETERMINATE_ANSWERS]
        if invalid:
            raise ValueError(
                f"overrides.answers['{qid}'] contains invalid values {invalid!r}; "
                f"special answers ({sorted(INDETERMINATE_ANSWERS)}) and null are not permitted"
            )


def _pipeline_label(c: dict) -> ResolvedLabel:
    confidence = c.get("confidence")
    band = (
        _confidence_band(c["labelId"], confidence) if confidence is not None else None
    )
    return ResolvedLabel(
        labelId=c["labelId"],
        result=c.get("result", False),
        source="pipeline",
        confidence=confidence,
        confidenceBand=band,
        explanation=c.get("explanation"),
    )


def _user_label(
    label_id: str, result: bool | None, explanation: str | None = None
) -> ResolvedLabel | None:
    if result is None:  # Edge Case. If all rules are None, return None
        return None
    else:
        return ResolvedLabel(
            labelId=label_id,
            result=result,
            source="user",
            confidence=100,
            confidenceBand="High",
            explanation=explanation,
        )


def _minimal_label(combined: dict[str, ResolvedLabel]) -> ResolvedLabel:
    # ponytail: min of other risk-label confidences — proxy for "we're as sure as the
    # weakest counterargument"; upgrade to §8/§9 tree eval if MINIMAL gets its own rules.
    other_confidences = [
        combined[rid].confidence
        for rid in ("PROHIBITED", "HIGH_RISK")
        if rid in combined and combined[rid].confidence is not None
    ]
    confidence = min(other_confidences) if other_confidences else None
    band = _confidence_band("MINIMAL", confidence) if confidence is not None else None
    return ResolvedLabel(
        labelId="MINIMAL",
        result=True,
        source="pipeline",
        confidence=confidence,
        confidenceBand=band,
        explanation=None,
    )


def solve(
    pipeline_result: dict,
    overrides: LabelOverrides | None,
    questionnaire_result: dict | None = None,
) -> ResolveResponse:
    """Resolve pipeline_result into a ResolveResponse.

    Args:
        pipeline_result: Pipeline-2 output dict — ``{classifications: [{labelId, result, confidence,
            explanation}], skipped_labels: [{labelId, ...}], questionnaire_run_key: str}``.
        overrides: Optional user overrides. ``labels`` force a per-label bool; ``riskWinner`` forces
            the winning risk label (beats ``labels``); ``answers`` re-evaluate rules against merged
            answers (requires ``questionnaire_result``).
        questionnaire_result: Pipeline-1 output dict — ``{results: [{questionId, answer: [{value}],
            ...}]}``. Required when ``overrides.answers`` is non-empty; ignored otherwise.

    Override precedence (highest first): riskWinner > labels > answers re-eval > pipeline.
    """
    classifications: list[dict] = pipeline_result.get("classifications", [])
    skipped_label_ids: set[str] = {
        e["labelId"] for e in pipeline_result.get("skipped_labels", [])
    }

    config = load_questionnaire(DEFAULT_CLASSIFICATION_CONFIG_ID)
    all_labels = config.get("riskLabels", []) + config.get("roleLabels", [])
    all_question_ids: set[str] = set()
    for label in all_labels:
        all_question_ids |= get_question_ids_from_label(label)

    if overrides:
        _validate_overrides(overrides, classifications, all_question_ids)

    # Pre-compute answer-override results before the loop so the loop is pure lookup.
    answer_results: dict[str, bool | None] = {}

    base_answers = (
        _build_answers_map(questionnaire_result) if questionnaire_result else {}
    )
    has_overrides = overrides and overrides.answers

    if has_overrides:
        effective_answers = (
            base_answers | overrides.answers
        )  # overrides win on conflict
    else:
        effective_answers = base_answers

    # (Re)evaluate all labels
    # if new answer trigger a change of risk label or label, below it will be handeled
    # with answer_results
    # Also needed if we find an non answered label
    for lbl in all_labels:
        answer_results[lbl["id"]] = eval_label(lbl, effective_answers)

    # Build combined: iterate pipeline classifications, then skipped labels revived by overrides.
    # Invariant: all values are non-None ResolvedLabels (_validate_overrides rejects special/null answers).
    combined: dict[str, ResolvedLabel] = {}

    for c in classifications:
        lid = c["labelId"]
        if overrides and lid in overrides.labels:  # direct label override
            combined[lid] = _user_label(
                lid, overrides.labels[lid], c.get("explanation")
            )
        elif (
            has_overrides and lid in answer_results
        ):  # in case overides changed the label
            combined[lid] = _user_label(lid, answer_results[lid], c.get("explanation"))
        else:  # pipeline result unchanged
            combined[lid] = _pipeline_label(c)

    # Skipped labels: only add if an override revives them.
    for lid in skipped_label_ids:
        if lid in combined:
            continue
        if (
            overrides and lid in overrides.labels
        ):  # direct label override revives skipped
            combined[lid] = _user_label(lid, overrides.labels[lid])
        elif has_overrides and answer_results.get(
            lid
        ):  # answer override revives skipped
            combined[lid] = _user_label(lid, answer_results[lid])
        # else: stays out of combined — skipped and not revived

    has_overriden_riskwinner = overrides and overrides.risk_winner

    # Resolve risk winner from override.
    if has_overriden_riskwinner:
        prior = combined.get(overrides.risk_winner)
        risk = _user_label(
            overrides.risk_winner, True, prior.explanation if prior else None
        )
        combined[overrides.risk_winner] = risk

    # this is a special case
    # pipeline doesnt give any answers or
    # override dont solve the hierarchy problem
    prohibited = combined.get("PROHIBITED")
    high_risk = combined.get("HIGH_RISK")
    is_indeterminate = (
        not has_overriden_riskwinner
        and
        # PROHIBITED unknown
        prohibited is None
        # PROHIBITED=False …
        or (
            prohibited is not None
            and not prohibited.result
            # … but HIGH_RISK unknown
            and high_risk is None
        )
    )

    if is_indeterminate:
        risk = None

    # solve the most common case
    # cascade the hierarchy
    if not (is_indeterminate or has_overriden_riskwinner):
        winner_id = "MINIMAL"
        for label_id in RISK_HIERARCHY[:-1]:
            if label_id in combined and combined[label_id].result:
                winner_id = label_id
                break
        risk = combined.get(winner_id) or _minimal_label(combined)

    # Role labels: all active, except skipped ones that were not revived.
    roles = [
        combined[lbl["id"]]
        for lbl in config.get("roleLabels", [])
        if lbl.get("activate", False) and lbl["id"] in combined
    ]

    # filter all Nones or if pipeline does not have any answers for roles, return None
    roles = [role for role in roles if role is not None] or None

    is_risk_prohibted = risk is not None and risk.label_id == "PROHIBITED"

    # Transparency: resolved independently of risk hierarchy, except PROHIBITED — suppressed there.
    if is_risk_prohibted:
        transparency = None
    else:
        transparency = combined.get(TRANSPARENCY_LABEL_ID)

    return ResolveResponse(risk=risk, transparency=transparency, roles=roles)


# ---------------------------------------------------------------------------
# I/O wrapper — used by /resolve router and confirm_question re-solve
# ---------------------------------------------------------------------------


async def resolve_latest_for_system(
    system_id: str,
    overrides: LabelOverrides | None,
) -> ResolveResponse:
    """Load the latest pipeline-2 result from object store and solve.

    Loads the questionnaire result from object store only when ``overrides.answers`` is
    non-empty (the base answer map is required for correct re-evaluation; without
    it, answered labels outside the manual overrides would evaluate False and the
    risk winner could silently fall through to MINIMAL).

    Raises:
        LookupError: no classification run exists yet for this system.
        ValueError:  unknown label/question id or invalid riskWinner in overrides
                     (caller should map to HTTP 422).
    """
    pipeline_result = await object_store_client.list_latest_classification(
        system_id, DEFAULT_CLASSIFICATION_CONFIG_ID
    )
    if pipeline_result is None:
        raise LookupError(f"No classification run found for system '{system_id}'")

    questionnaire_result: dict | None = None
    if overrides and overrides.answers:
        questionnaire_run_key = pipeline_result.get("questionnaire_run_key")
        if not questionnaire_run_key:
            raise LookupError(
                f"Classification run for system '{system_id}' has no "
                "questionnaire_run_key — cannot re-evaluate answers"
            )
        questionnaire_result = await object_store_client.get_json(questionnaire_run_key)

    return solve(pipeline_result, overrides, questionnaire_result)


# ---------------------------------------------------------------------------
# DB-persist helpers (used by assessment router for Prefill + Per-Confirm)
# ---------------------------------------------------------------------------

_LABEL_TO_TIER: dict[str, str] = {
    "PROHIBITED": "prohibited",
    "HIGH_RISK": "high",
    "MINIMAL": "minimal_no",
}


def risk_label_to_db_tier(risk: ResolvedLabel | None) -> str:
    """Map a solver risk-winner to a DB tier string. risk=None → pending."""
    if risk is None:
        return "pending"
    return _LABEL_TO_TIER[risk.label_id]


def role_label_to_db_role(roles: list[ResolvedLabel] | None | list[None]) -> str | None:
    """Derive org_role from the solver's role labels."""
    if roles is None:
        return "pending"
    if all(role is None for role in roles):
        return "pending"
    roles = [role for role in roles if role is not None]
    has_provider = any(r.label_id == "PROVIDER" and r.result for r in roles)
    has_deployer = any(r.label_id == "DEPLOYER" and r.result for r in roles)
    if has_provider and has_deployer:
        return "both"
    if has_provider:
        return "provider"
    if has_deployer:
        return "deployer"
    return None
