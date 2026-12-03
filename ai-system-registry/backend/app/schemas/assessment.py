"""Pydantic schemas for the single-page EU AI Act assessment endpoints.

Backs the redesigned per-question assessment flow (issues #346/#314): the start
page (classification + confidence counts + decisive questions), the per-question
view (answer/confidence/source/comments/assignment), and finalize/submit. Kept
separate from ``schemas/workflow.py`` (the section-sequenced chain being retired).
"""

from __future__ import annotations

from datetime import datetime

from app.questionnaire_required import VALID_QUESTION_KEYS
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

CONFIDENCE_LEVELS = frozenset({"high", "medium", "low"})


def _validate_question_key(v: str) -> str:
    # Called directly (as a statement) at the top of the per-question routes with
    # the path parameter — NOT as a Pydantic field validator — so a plain
    # ValueError would propagate to the 500 handler. Raise HTTPException so an
    # unknown key is a 422 client error, matching the rest of the API contract.
    if v not in VALID_QUESTION_KEYS:
        raise HTTPException(status_code=422, detail=f"Unknown question_key '{v}'")
    return v


# ── Per-question state ─────────────────────────────────────────────────────


class QuestionStateResponse(BaseModel):
    model_config = {"from_attributes": True}

    question_key: str
    answer: str | None = None
    answer_source: str = "ai_prefilled"
    confidence: str | None = None
    # confirmed = any confirmation (owner or contributor); owner_confirmed = the
    # stronger state that the submit gate requires.
    confirmed: bool = False
    owner_confirmed: bool = False
    assignee_username: str | None = None
    comment_count: int = 0
    # True when a non-deleted comment exists that was recorded at/after the last
    # answer change — i.e. a comment that satisfies the mandatory-comment-on-change
    # confirm gate. The frontend drives the Confirm button from this (not raw
    # comment_count) so a stale pre-change comment doesn't enable a confirm the
    # backend would reject.
    has_qualifying_comment: bool = False
    # Derived: this question is flagged for the owner's attention
    # (low confidence OR left unanswered by the AI).
    needs_attention: bool = False
    # Whether the requesting user may edit THIS question right now (only meaningful
    # when the assessment-level `editable` is true).
    can_edit: bool = True
    # Evidence references and explanation from the questionnaire-run pipeline.
    ai_references: list[dict] = []
    ai_explanation: str | None = None
    # The AI's originally-proposed answer. Retained even after the owner overrides
    # it (answer_source flips to "manual"); null when the AI did not answer / the
    # row is a blank seed. Confidence/references describe THIS answer, so the
    # reviewer can see both the AI suggestion and the user's answer (#435).
    ai_original_answer: str | None = None
    # True while the background prefill pipeline is running and this question has
    # not yet received an AI answer. Clears automatically once the batch that
    # covers this question completes.
    llm_pending: bool = False
    # True when `answer` is the compliance officer's FINAL override issued at
    # /issue (#498), not the owner's submitted answer. Set only on an approved
    # cycle so the owner's "View results" shows the issued answer consistently with
    # the issued classification; the UI labels it "Adjusted by Compliance Officer".
    co_overridden: bool = False


class AnswerRequest(BaseModel):
    """Autosave a single question's answer value."""

    answer: str


class ConfirmResponse(BaseModel):
    """Returned by confirm/unconfirm so the client can update the sidebar."""

    question_key: str
    confirmed: bool


# ── Comments ───────────────────────────────────────────────────────────────


class CommentCreate(BaseModel):
    body: str

    @field_validator("body")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Comment body must not be empty")
        return v.strip()


class CommentResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    question_key: str
    author_username: str
    body: str
    created_at: datetime


# ── Assignment ─────────────────────────────────────────────────────────────


class AssignRequest(BaseModel):
    assignee_username: str

    @field_validator("assignee_username")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("assignee_username must not be empty")
        return v


# ── Start-page / classification view model ──────────────────────────────────


class ConfidenceCounts(BaseModel):
    high: int = 0
    medium: int = 0
    low: int = 0


class DecisiveQuestion(BaseModel):
    """One answer that materially drove the current classification (#346)."""

    section: str
    question_key: str
    question_label: str
    answer: str | None = None


class SourceDocumentRef(BaseModel):
    """A source document that informed the classification (assessment-level)."""

    name: str
    page: int | None = None


class ContributorRef(BaseModel):
    """A user who may be assigned questions on this assessment (owner + the
    system's registered contributors)."""

    username: str
    display_name: str | None = None


class ReviewNote(BaseModel):
    """The compliance officer's most recent 'returned with comments' note for the
    current cycle (#482). Surfaced to the owner so they know why the assessment was
    sent back and what to fix — closing the CO↔owner ping-pong in the UI."""

    note: str
    author: str
    created_at: datetime


class AssessmentStateResponse(BaseModel):
    """Full view model for the start page + left sidebar (#346) in one read."""

    system_id: str
    assessment_id: str | None = None
    system_name: str
    registration_mode: str
    # The system owner's username (creator). Surfaced so the UI can let the owner
    # delete any comment (contributors may delete only their own).
    owner_username: str | None = None
    # The assigned compliance officer's username, if any. Surfaced so the method
    # selection page can show the reviewer without a second system fetch.
    compliance_officer_username: str | None = None
    workflow_status: str
    # Owner-facing lifecycle label derived from the status (e.g. "locked" when the
    # assessment is pending_review/submitted, "under_review" when returned).
    status_label: str = ""
    # Assessment-level read-only gate: false when locked (submitted/pending_review),
    # approved, or the viewer may not edit at all. When false the whole app is
    # read-only; when true, per-question `can_edit` applies.
    editable: bool = True

    # Preliminary (AI-generated, not final) classification.
    tier: str
    basis: str | None = None
    org_role: str | None = None
    reasoning: str | None = None
    # EU AI Act Art.50 transparency companion to a high-risk tier — true when the
    # inferred flags imply it OR the CO explicitly issued it (co_issued_transparency).
    transparency: bool = False

    confidence_counts: ConfidenceCounts
    attention_count: int
    decisive_questions: list[DecisiveQuestion] = []
    source_documents: list[SourceDocumentRef] = []

    questions: list[QuestionStateResponse] = []
    # Candidate assignees for per-question assignment (owner + contributors).
    contributors: list[ContributorRef] = []
    # Whether a prefill pass has already run (so the client knows to show results
    # vs. trigger /open).
    prefilled: bool = False
    # True while the background prefill pipeline is still running — the client
    # should poll GET /state every few seconds until this flips to false.
    prefill_pending: bool = False
    # True if the background pipeline failed — client may retry by calling /open again.
    prefill_failed: bool = False
    # True if the completed prefill ran on the offline stub (no live LLM configured),
    # so answers are placeholder "not enough information" and not real analysis — the
    # client shows a "contact your administrator" banner.
    prefill_stub: bool = False
    # #481 — the CO's persisted in-review answer overrides for this cycle
    # ({question_key: [values]}). Empty for the owner/contributor view. The frontend
    # re-seeds the CO's working selection from this on load.
    co_draft_answers: dict[str, list[str]] = Field(default_factory=dict)
    # #481 — the CO's covering comment recorded at /issue (per-cycle); surfaced in the
    # read-only issued-classification view. None until issued.
    co_issued_note: str | None = None
    # #498 — the question_keys the CO has confirmed while reviewing this (locked)
    # cycle. Drives the sidebar Complete/Incomplete in CO review mode and the issue
    # gate (all non-gated questions must be confirmed). Empty for owner/contributor.
    co_confirmed_keys: list[str] = Field(default_factory=list)
    # Rule C: question_keys the CO changed again after confirming, so a fresh comment
    # is required before re-confirming. Persisted so the CO's Confirm-button gate
    # survives a page refresh. Empty for owner/contributor.
    co_stale_keys: list[str] = Field(default_factory=list)

    # The CO's most recent rejection note while the current cycle is `returned`
    # (#482). None unless the live cycle was sent back with comments — the owner
    # banner keys off its presence.
    review_note: ReviewNote | None = None


class SubmitRequest(BaseModel):
    note: str | None = None


# ── Compliance Officer end view (#348) ───────────────────────────────────────

# Tiers the CO may issue.
ISSUABLE_TIERS = frozenset({"minimal", "high", "prohibited"})

# Organisation roles the CO may confirm/adjust at issue time (#498). Mirrors exactly
# what the hierarchy solver emits (``org_role_from_roles`` → provider/deployer/both)
# and what the governance layer can generate obligations for: importer/distributor/
# authorised_representative are intentionally NOT issuable — ``generation.py`` has no
# obligation templates for them, so issuing one would silently produce an empty
# compliance chain. "pending" is excluded too — a final classification must land a
# concrete role.
ISSUABLE_ROLES = frozenset(
    {
        "provider",
        "deployer",
        "both",
    }
)


class IssueRequest(BaseModel):
    """CO issues the final, binding risk classification."""

    tier: str
    # Transparency obligations (Art. 50) may accompany any tier except prohibited.
    transparency: bool = False
    # Org role the CO confirms/adjusts at issue time (#498). None = don't change
    # the role resolved by the prefill solver (handler keeps row.org_role).
    org_role: str | None = None
    # #481: the CO's per-question answer edits (deltas), session-local on the client
    # and recorded into the co_issued dossier bundle for audit traceability. The
    # binding labels still come from tier/org_role/transparency above (manual wins).
    co_answers: dict[str, list[str]] = Field(default_factory=dict)
    note: str | None = None
    confirmed: bool = False

    @field_validator("tier")
    @classmethod
    def _valid_tier(cls, v: str) -> str:
        if v not in ISSUABLE_TIERS:
            raise ValueError(f"Tier '{v}' is not issuable by the compliance officer")
        return v

    @field_validator("org_role")
    @classmethod
    def _valid_org_role(cls, v: str | None) -> str | None:
        if v is not None and v not in ISSUABLE_ROLES:
            raise ValueError(
                f"Org role '{v}' is not issuable by the compliance officer"
            )
        return v


class CoDraftAnswersRequest(BaseModel):
    """CO autosave of in-review answer overrides for the current (locked) cycle.
    Non-destructive — replaces Assessment.co_draft_answers, never question_states."""

    answers: dict[str, list[str]] = Field(default_factory=dict)
    # #498 — the question_keys the CO has confirmed so far this review. Replaces
    # Assessment.co_confirmed_keys wholesale (the client holds + resends the full
    # set, like `answers`).
    confirmed_keys: list[str] = Field(default_factory=list)
    # Rule C: question_keys the CO changed again AFTER confirming them, so the prior
    # comment is void and a fresh one is required before re-confirming. Client-reported
    # (held + resent wholesale) and persisted to Assessment.co_stale_keys so it survives
    # a page refresh.
    stale_keys: list[str] = Field(default_factory=list)


class RejectRequest(BaseModel):
    """CO returns the assessment to the owner — note is mandatory."""

    note: str

    @field_validator("note")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("A comment is required when returning the assessment")
        return v.strip()


class AssessmentFileCitation(BaseModel):
    """One reference from an AI answer that points to this file."""

    question_key: str
    question_position: int
    quote: str | None = None
    location: str | None = None


class AssessmentFileResponse(BaseModel):
    """One document from the cycle's pinned snapshot, with per-answer citations."""

    document_id: str
    version_id: str
    filename: str
    version_label: str | None = None
    indexed_at: str | None = None
    citations: list[AssessmentFileCitation] = []
