"""Deterministic stub LLM provider (THALAMUS_BASE_URL unset or "stub", the default everywhere).

Canned responses keyed by task so tests / local dev can drive the full pipeline
loop with no network.
"""

from __future__ import annotations

import json
import re


def _result(text: str) -> dict:
    return {
        "text": text,
        "input_tokens": 0,
        "output_tokens": len(text) // 4,
        "finish_reason": "stop",
    }


def _questionnaire_answer(messages: list[dict]) -> dict:
    """Stub for one questionnaire-answer batch (pipeline 1).

    Follows the questionnaire_answer prompt contract so the strict validator
    accepts it: one result per question of the batch — read from the
    "Questionnaire Configuration" JSON in the user message — each answered
    ``NOT_ENOUGH_INFORMATION`` with a null ``answerStrength`` (no evidence is
    evaluated in stub mode).
    """
    user = next(
        (
            m["content"]
            for m in messages
            if m.get("role") == "user" and isinstance(m.get("content"), str)
        ),
        "",
    )
    questions: list[dict] = []
    try:
        block = user.split("Questionnaire Configuration:\n", 1)[1].split(
            "\n\nProvided Evidence:", 1
        )[0]
        questions = json.loads(block).get("questions", [])
    except (IndexError, ValueError, AttributeError):
        questions = []
    if not questions:
        questions = [
            {
                "id": "Scope_1",
                "question": "Is your system an AI system within the meaning of the AI Act?",
                "type": "PREDEFINED",
            }
        ]

    results = [
        {
            "questionId": q["id"],
            "question": q.get("question", ""),
            "questionType": q.get("type", "PREDEFINED"),
            "answer": [
                {
                    "value": "NOT_ENOUGH_INFORMATION",
                    "answerStrength": None,
                    "reason": "No sufficient evidence is available in stub mode to answer this question.",
                }
            ],
            "explanation": "Stub mode: no real evidence was evaluated. Human verification required.",
            "references": [],
        }
        for q in questions
    ]
    return _result(json.dumps({"results": results}))


def _risk_role_classification(messages: list[dict]) -> dict:
    """Stub for one active-label classification call (Step 2 pipeline).

    Returns a minimal valid single-label result matching the LLM 2 output schema.
    The label id is extracted from the user message if possible; defaults to HIGH_RISK.
    """
    blob = " ".join(
        m.get("content", "") if isinstance(m.get("content"), str) else ""
        for m in messages
        if m.get("role") == "user"
    )
    label_id = "HIGH_RISK"
    config_block = blob.split("CLASSIFICATION_CONFIG:", 1)[-1]
    match = re.search(r'"id"\s*:\s*"([A-Z_]+)"', config_block)
    if match:
        label_id = match.group(1)
    return _result(
        json.dumps(
            {
                "classifications": [
                    {
                        "labelId": label_id,
                        "result": False,
                        "confidence": 60.00,
                        "explanation": (
                            "Stub mode: no evidence evaluated. "
                            "Human verification required."
                        ),
                    }
                ]
            }
        )
    )


def chat(messages: list[dict], *, task: str = "chat") -> dict:
    """Synchronous stub dispatch, keyed by task."""
    if task == "questionnaire_answer" or task.startswith("questionnaire_answer_batch"):
        return _questionnaire_answer(messages)
    if task.startswith("risk_role_classification_"):
        return _risk_role_classification(messages)
    # Repair or unknown task: return a harmless empty object.
    return _result("{}")
