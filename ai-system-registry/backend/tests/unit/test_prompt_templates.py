"""Unit tests for the external prompt-template loader (app/llm/templates.py).

These prove:
  - templates render from context/prompts/*.md with named variables substituted,
  - a missing template or missing required variable fails with an actionable error,
  - the JSON auto-repair and validation-retry templates still render.

No DB and no network — the stub provider is never invoked here.
"""

from __future__ import annotations

import pytest

from app.llm.templates import (  # noqa: E402  (import after sys.path patch above)
    PromptTemplateError,
    load_template,
    render_template,
)


# ---------------------------------------------------------------------------
# load / render happy path (using a live template that always exists)
# ---------------------------------------------------------------------------


def test_load_template_reads_file():
    text = load_template("json_repair_system")
    assert len(text) > 0


def test_render_substitutes_named_variable():
    rendered = render_template(
        "json_validation_retry",
        violations="results[0].answer: must be a non-empty array",
    )
    assert "results[0].answer: must be a non-empty array" in rendered
    assert "{violations}" not in rendered


def test_subfolder_template_ids_still_load():
    assert load_template("risk_classification/risk_role_classification")


# ---------------------------------------------------------------------------
# actionable errors (AC: missing template / missing variable)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "../README",
        "../../CLAUDE",
        "risk_classification/../../ai-questionnaire",
        "/etc/passwd",
    ],
)
def test_template_id_escaping_prompts_dir_is_rejected(bad_id):
    with pytest.raises(PromptTemplateError, match="outside the prompts directory"):
        load_template(bad_id)


@pytest.mark.parametrize("bad_id", ["../ai-questionnaire", "/etc/passwd", "../../x"])
def test_questionnaire_id_escaping_prompts_dir_is_rejected(bad_id):
    from app.llm.templates import load_questionnaire

    with pytest.raises(PromptTemplateError, match="outside the prompts directory"):
        load_questionnaire(bad_id)


def test_missing_template_raises_with_id_and_path():
    with pytest.raises(PromptTemplateError) as exc:
        load_template("does_not_exist")
    msg = str(exc.value)
    assert "does_not_exist" in msg
    # Message names the searched path so the failure is diagnosable.
    assert "context" in msg and "prompts" in msg


def test_missing_required_variable_raises_naming_it():
    with pytest.raises(PromptTemplateError) as exc:
        render_template("json_validation_retry")  # violations not supplied
    msg = str(exc.value)
    assert "json_validation_retry" in msg
    assert "violations" in msg


# ---------------------------------------------------------------------------
# live templates that must always render
# ---------------------------------------------------------------------------


def test_json_repair_templates_render():
    """The JSON auto-repair chat() call renders both prompts from templates."""
    system = render_template("json_repair_system")
    assert len(system) > 0
    user = render_template("json_repair_user", malformed_response="not json {oops}")
    # The malformed response is embedded verbatim, including any stray braces.
    assert "not json {oops}" in user
    assert "{malformed_response}" not in user


def test_json_validation_retry_template_renders_violations():
    rendered = render_template(
        "json_validation_retry",
        violations="results[0].answer: must be a non-empty array",
    )
    assert "results[0].answer: must be a non-empty array" in rendered
    assert "{violations}" not in rendered


def test_every_live_template_id_has_a_file():
    """All template ids used by live code must resolve to a file on disk."""
    ids = [
        "json_repair_system",
        "json_repair_user",
        "json_validation_retry",
        "questionnaire_answer",
        "risk_classification/risk_role_classification",
        "compliance_advisor",
    ]
    for template_id in ids:
        assert load_template(template_id), f"Missing template: {template_id}"
