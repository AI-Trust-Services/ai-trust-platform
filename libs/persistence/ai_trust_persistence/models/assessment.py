from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    FetchedValue,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, validates

from ai_trust_persistence.database import Base


class Assessment(Base):
    """A structured evaluation of an AI system against a framework.

    Assessments are the entry point into the governance lifecycle: they
    auto-generate obligations (from the system's risk tier), which are satisfied
    by requirements and demonstrated by evidence. Multiple assessments may exist per
    (ai_system_id, framework_id); the most recent by created_at is the current
    one. Once approved, an assessment is immutable (see routers/assessments.py).
    """

    __tablename__ = "assessments"
    # Fetch the trigger-assigned ``seq`` via RETURNING at flush (no lazy load in async).
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[str] = mapped_column(String(30), primary_key=True)
    ai_system_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("ai_systems.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    framework_id: Mapped[str] = mapped_column(
        String(30), ForeignKey("frameworks.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # Stable per-system cycle number (#1, #2, …), assigned once by a BEFORE INSERT
    # trigger (migration 0060) — never reused after a delete.
    seq: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=FetchedValue()
    )
    type: Mapped[str] = mapped_column(String(50), default="compliance")
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")

    confirmed_by: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Per-cycle classification snapshot (single-page EU AI Act flow). The live
    # classification lives on the AISystem row and is overwritten each cycle; these
    # capture what THIS assessment was issued at, so a historical read-only "View
    # results" shows the cycle exactly as approved. Set by issue_classification.
    tier: Mapped[str | None] = mapped_column(String(30), nullable=True)
    basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    annex_iii_area: Mapped[int | None] = mapped_column(Integer, nullable=True)
    org_role: Mapped[str | None] = mapped_column(String(30), nullable=True)
    co_issued_transparency: Mapped[bool | None] = mapped_column(nullable=True)
    # Transparency inputs are snapshotted too: the transparency obligation flag
    # derives from (is_chatbot OR generates_synthetic_content), and those flags
    # live on the mutable AISystem row. Without a per-cycle copy, a historical
    # read would pick up a later edit to those flags (review: assessment.py:605).
    is_chatbot: Mapped[bool | None] = mapped_column(nullable=True)
    generates_synthetic_content: Mapped[bool | None] = mapped_column(nullable=True)
    assessment_sources: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    classification_rationale: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # #481 — Compliance-Officer draft answer overrides for THIS cycle (map
    # {question_key: [values]}). Non-destructive: the owner's submitted answers stay
    # in question_states.answer; these are the CO's in-review adjustments, persisted
    # server-side so they survive leaving and returning to the review (like the
    # owner's autosaved answers). Applied at /issue, recorded in the co_issued dossier.
    co_draft_answers: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # #481 — the CO's covering comment recorded at /issue, snapshotted per cycle so a
    # read-only "issued classification" view can show it (it also lives in the
    # workflow audit trail + co_issued dossier).
    co_issued_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # #498 — the question_keys the Compliance Officer has explicitly confirmed during
    # review of THIS (locked) cycle. The CO must confirm every non-gated question
    # before issuing — the issue gate mirrors the owner's submit gate. Persisted so
    # the CO's confirm progress survives leaving/returning the review (like
    # co_draft_answers); empty/NULL for the owner/contributor flow.
    co_confirmed_keys: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    # Rule C (CO flow): map {question_key: iso8601} stamped SERVER-SIDE when the CO
    # changes a previously-confirmed answer (derived by diffing the persisted draft +
    # confirmations — NOT trusted from the client). /issue requires a CO comment recorded
    # at/after this instant. Cleared on reject alongside the other CO review state.
    co_answer_changed_at: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Tracks whether the AI prefill pipeline is running in the background.
    # "pending" = pipeline running; null = done (or not started); "failed" = errored.
    # "processing" = claimed by the prefill worker (set atomically with FOR UPDATE).
    llm_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Timestamp of the last llm_status write — used by the prefill worker to identify
    # stale "processing" rows (abandoned by a crashed executor) vs. actively running ones.
    llm_status_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @validates("llm_status")
    def _stamp_llm_status_changed_at(self, key: str, value: str | None) -> str | None:
        self.llm_status_changed_at = datetime.now(timezone.utc)
        return value
