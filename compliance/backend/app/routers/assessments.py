from __future__ import annotations

from datetime import date, datetime, timezone

from ai_trust_authorization import check_permission, require_permission
from ai_trust_authorization.constants import (
    ASSESSMENTS_APPROVE,
    ASSESSMENTS_READ,
    ASSESSMENTS_WRITE,
    SYSTEMS_WRITE,
)
from ai_trust_logging import get_logger
from ai_trust_persistence import SessionLocal
from ai_trust_persistence.audit import log_audit_event
from ai_trust_persistence.models import (
    AISystem,
    Assessment,
    Framework,
    Obligation,
    Requirement,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ai_trust_persistence.governance import (
    generate_obligations_in_session as _generate_obligations_in_session,
    generate_requirements_in_session as _generate_requirements_in_session,
    refresh_assessment_score,
    refresh_obligation,
    sync_system_compliance,
)
from app.ids import new_id
from app.pagination import ASSESSMENTS_DEFAULT_LIMIT, ASSESSMENTS_MAX_LIMIT
from app.schemas import (
    AssessmentCreate,
    AssessmentDetailResponse,
    AssessmentResponse,
    AssessmentUpdate,
    GenerateObligationsResponse,
    GenerateRequirementsResponse,
    ObligationResponse,
    RequirementResponse,
)

router = APIRouter(tags=["assessments"])
logger = get_logger(__name__)


async def _load(session: AsyncSession, assessment_id: str) -> Assessment:
    row = (
        await session.execute(select(Assessment).where(Assessment.id == assessment_id))
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(404, f"Assessment {assessment_id} not found")
    return row


@router.get(
    "/assessments",
    response_model=list[AssessmentResponse],
    dependencies=[Depends(require_permission(ASSESSMENTS_READ))],
)
async def list_assessments(
    ai_system_id: list[str] | None = Query(
        default=None,
        description=(
            "Only assessments of these AI systems (repeatable, OR). Views fetch the "
            "assessments for the systems they display instead of a fixed-size slice "
            "of all assessments."
        ),
    ),
    updated_after: date | None = Query(
        default=None,
        description="Only assessments updated on or after this date (e.g. for time-scoped trend charts).",
    ),
    limit: int = Query(
        default=ASSESSMENTS_DEFAULT_LIMIT, ge=1, le=ASSESSMENTS_MAX_LIMIT
    ),
    offset: int = Query(default=0, ge=0),
) -> list[AssessmentResponse]:
    async with SessionLocal() as session:
        # id tiebreaker keeps offset paging stable when rows share created_at.
        stmt = select(Assessment).order_by(
            Assessment.created_at.desc(), Assessment.id.desc()
        )
        if ai_system_id:
            stmt = stmt.where(Assessment.ai_system_id.in_(ai_system_id))
        if updated_after is not None:
            stmt = stmt.where(Assessment.updated_at >= updated_after)
        stmt = stmt.limit(limit).offset(offset)
        result = await session.execute(stmt)
        return [AssessmentResponse.model_validate(r) for r in result.scalars().all()]


@router.post(
    "/assessments",
    response_model=AssessmentResponse,
    status_code=201,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def create_assessment(
    body: AssessmentCreate, request: Request
) -> AssessmentResponse:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == body.ai_system_id)
            )
        ).scalar_one_or_none()
        if not system:
            raise HTTPException(404, f"AI system {body.ai_system_id} not found")
        if system.lifecycle == "decommissioned":
            raise HTTPException(422, "Cannot assess a decommissioned AI system")

        framework = (
            await session.execute(
                select(Framework).where(Framework.id == body.framework_id)
            )
        ).scalar_one_or_none()
        if not framework:
            raise HTTPException(404, f"Framework {body.framework_id} not found")
        if not framework.enabled:
            raise HTTPException(422, f"Framework {body.framework_id} is disabled")

        # Systems with tier "pending" are awaiting questionnaire + classification.
        # Start in questionnaire_pending and defer obligation generation until after classification.
        if system.tier == "pending":
            existing_q = await session.execute(
                select(Assessment).where(
                    Assessment.ai_system_id == body.ai_system_id,
                    Assessment.status == "questionnaire_pending",
                )
            )
            if existing_q.scalar_one_or_none():
                raise HTTPException(
                    409,
                    "A questionnaire is already in progress for this system. Open the existing assessment to continue.",
                )
            row = Assessment(
                id=new_id("ASS"),
                ai_system_id=body.ai_system_id,
                framework_id=body.framework_id,
                title=body.title,
                type=body.type,
                notes=body.notes,
                status="questionnaire_pending",
            )
            session.add(row)
            log_audit_event(
                session,
                actor=current_user,
                action="assessment.created",
                resource_type="assessment",
                resource_id=row.id,
                ai_system_id=body.ai_system_id,
                ai_system_name=system.name,
            )
            await session.commit()
            await session.refresh(row)
            logger.info(
                "assessment.created",
                extra={
                    "assessment_id": row.id,
                    "ai_system_id": row.ai_system_id,
                    "framework_id": row.framework_id,
                    "status": "questionnaire_pending",
                },
            )
            return AssessmentResponse.model_validate(row)

        row = Assessment(
            id=new_id("ASS"),
            ai_system_id=body.ai_system_id,
            framework_id=body.framework_id,
            title=body.title,
            type=body.type,
            notes=body.notes,
            status="draft",
        )
        session.add(row)
        await session.flush()
        created, _ = await _generate_obligations_in_session(session, row, system)
        if not created:
            logger.warning(
                "assessment.no_obligations",
                extra={
                    "assessment_id": row.id,
                    "framework": body.framework_id,
                    "tier": system.tier,
                    "org_role": system.org_role,
                },
            )
        else:
            await _generate_requirements_in_session(
                session,
                created,
                system.tier,
                getattr(system, "org_role", "provider") or "provider",
            )
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.created",
            resource_type="assessment",
            resource_id=row.id,
            ai_system_id=body.ai_system_id,
            ai_system_name=system.name,
        )
        await session.commit()
        await session.refresh(row)

    logger.info(
        "assessment.created",
        extra={
            "assessment_id": row.id,
            "ai_system_id": row.ai_system_id,
            "framework_id": row.framework_id,
        },
    )
    return AssessmentResponse.model_validate(row)


@router.post(
    "/assessments/{assessment_id}/advance-from-classification",
    response_model=AssessmentResponse,
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def advance_from_classification(
    assessment_id: str, request: Request
) -> AssessmentResponse:
    """Called after risk classification sets the system tier.

    Generates obligations + requirements for the now-known tier, then advances
    the assessment from questionnaire_pending to pending_review.
    """
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        if row.status != "questionnaire_pending":
            raise HTTPException(
                422, "Assessment is not in questionnaire_pending status"
            )

        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == row.ai_system_id)
            )
        ).scalar_one_or_none()
        if not system:
            raise HTTPException(404, "AI system not found")
        if system.tier == "pending":
            raise HTTPException(
                422, "System tier is still pending — complete risk classification first"
            )

        # Idempotent: only generate obligations/requirements on the first advance. A
        # bounce-back (CO reject / request-info) reopens the assessment and re-runs
        # this endpoint on resubmit — regenerating here would duplicate every row.
        existing = (
            await session.execute(
                select(func.count())
                .select_from(Obligation)
                .where(Obligation.assessment_id == row.id)
            )
        ).scalar_one()
        if existing == 0:
            created, _ = await _generate_obligations_in_session(session, row, system)
            if created:
                await _generate_requirements_in_session(
                    session,
                    created,
                    system.tier,
                    getattr(system, "org_role", "provider") or "provider",
                )

        row.status = "pending_review"
        row.updated_at = datetime.now(timezone.utc)
        # Intentional cross-service write: both tables share the same DB and the
        # same session, so this stays atomic. An HTTP round-trip to the registry
        # would introduce a distributed-transaction gap where the two states could
        # diverge on failure.
        system.workflow_status = "pending_review"

        current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.sent_for_review",
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=row.ai_system_id,
            ai_system_name=system.name,
            changes={
                "status": {"before": "questionnaire_pending", "after": "pending_review"}
            },
        )

        await session.commit()
        await session.refresh(row)

    logger.info(
        "assessment.classification_advanced",
        extra={
            "assessment_id": row.id,
            "ai_system_id": row.ai_system_id,
            "tier": system.tier,
        },
    )
    return AssessmentResponse.model_validate(row)


@router.post(
    "/assessments/{assessment_id}/reopen",
    response_model=AssessmentResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def reopen_assessment(assessment_id: str, request: Request) -> AssessmentResponse:
    """Revert a pending_review assessment back to questionnaire_pending.

    Called by the compliance officer's reject / request-info actions (via the
    frontend, after the registry workflow is already bounced back to a *_pending
    state). The row-click gate opens the editable questionnaire only for
    questionnaire_pending assessments, so this reopens the section for the owner
    to edit. Obligations/requirements are left intact — advance-from-classification is
    idempotent, so the eventual resubmit reuses them rather than duplicating.

    Gated on ASSESSMENTS_WRITE (which the compliance officer holds) — SYSTEMS_WRITE
    would 403 the CO.
    """
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        if row.status == "approved":
            raise HTTPException(
                409,
                "Approved assessments are immutable — create a new assessment to reassess",
            )
        if row.status != "pending_review":
            raise HTTPException(
                422, "Only an assessment in pending_review can be reopened"
            )

        row.status = "questionnaire_pending"
        row.updated_at = datetime.now(timezone.utc)

        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == row.ai_system_id)
            )
        ).scalar_one_or_none()

        current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.rejected",
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=row.ai_system_id,
            ai_system_name=system.name if system else "",
            changes={
                "status": {"before": "pending_review", "after": "questionnaire_pending"}
            },
        )

        await session.commit()
        await session.refresh(row)

    logger.info(
        "assessment.reopened",
        extra={
            "assessment_id": row.id,
            "ai_system_id": row.ai_system_id,
        },
    )
    return AssessmentResponse.model_validate(row)


@router.get(
    "/assessments/{assessment_id}",
    response_model=AssessmentDetailResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_READ))],
)
async def get_assessment(assessment_id: str) -> AssessmentDetailResponse:
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        total = (
            await session.execute(
                select(func.count())
                .select_from(Obligation)
                .where(Obligation.assessment_id == assessment_id)
            )
        ).scalar_one()
        fulfilled = (
            await session.execute(
                select(func.count())
                .select_from(Obligation)
                .where(Obligation.assessment_id == assessment_id)
                .where(Obligation.status == "fulfilled")
            )
        ).scalar_one()
        detail = AssessmentDetailResponse.model_validate(row)
        detail.obligation_count = total
        detail.fulfilled_count = fulfilled
        return detail


@router.put(
    "/assessments/{assessment_id}",
    response_model=AssessmentResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def update_assessment(
    assessment_id: str, body: AssessmentUpdate
) -> AssessmentResponse:
    updates = body.model_dump(exclude_none=True)
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        if row.status == "approved":
            raise HTTPException(
                409,
                "Approved assessments are immutable — create a new assessment to reassess",
            )
        for field, value in updates.items():
            setattr(row, field, value)
        row.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(row)
    logger.info(
        "assessment.updated",
        extra={"assessment_id": assessment_id, "fields": sorted(updates.keys())},
    )
    return AssessmentResponse.model_validate(row)


@router.delete(
    "/assessments/{assessment_id}",
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def delete_assessment(assessment_id: str, request: Request) -> dict:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(Assessment)
                .where(Assessment.id == assessment_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"Assessment {assessment_id} not found")
        ai_system_id = row.ai_system_id
        system = await _lock_system(session, ai_system_id)
        await _assert_may_delete(row, system, current_user)

        deleted_requirements = await _delete_generated_requirements(
            session, assessment_id
        )

        await session.delete(row)
        await session.flush()
        await _reset_system_after_delete(session, system, row.status)
        await sync_system_compliance(session, ai_system_id)
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.deleted",
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=ai_system_id,
            ai_system_name=system.name if system else "",
        )
        await session.commit()
    logger.info(
        "assessment.deleted",
        extra={
            "assessment_id": assessment_id,
            "requirements_deleted": deleted_requirements,
        },
    )
    return {
        "status": "deleted",
        "id": assessment_id,
        "requirements_deleted": deleted_requirements,
    }


_SUBMITTED_STATUSES = ("submitted", "pending_review", "under_review")
# Cycles that hold the system-wide review lock (AISystem.workflow_status).
_LOCKING_STATUSES = (*_SUBMITTED_STATUSES, "returned")
# Issued records (approved, or historicized = formerly approved).
_ISSUED_STATUSES = ("approved", "inactive")
# Once a cycle has reached the CO, only the CO may delete it.
_CO_ONLY_STATUSES = (*_SUBMITTED_STATUSES, *_ISSUED_STATUSES)


async def _lock_system(session: AsyncSession, system_id: str) -> AISystem | None:
    """Row-lock the system so concurrent deletes on it run one after another.

    _reset_system_after_delete decides from the *remaining* assessments; without
    this lock two simultaneous deletes each still see the other's (uncommitted)
    row and both skip the reset. Lock order is always assessment → system.
    """
    return (
        await session.execute(
            select(AISystem).where(AISystem.id == system_id).with_for_update()
        )
    ).scalar_one_or_none()


async def _assert_may_delete(
    row: Assessment, system: AISystem | None, user: str
) -> None:
    """Delete/abort authorisation (shared by both delete paths).

    Not yet submitted → only the system Owner. Submitted, approved or
    historicized → only the CO (the assigned one if set, else any
    assessments:approve holder). Contributors are neither, so they are always
    refused.
    """
    if row.status in _CO_ONLY_STATUSES:
        assigned = system.compliance_officer_username if system else None
        if (assigned and user != assigned) or not await check_permission(
            user, ASSESSMENTS_APPROVE
        ):
            raise HTTPException(
                403,
                "Only the compliance officer may delete a submitted or approved "
                "assessment",
            )
        return
    owner = (system.business_owners or "").strip() if system else ""
    if user != owner:
        raise HTTPException(403, "Only the system owner may delete this assessment")


async def _reset_system_after_delete(
    session: AsyncSession, system: AISystem | None, deleted_status: str
) -> None:
    """Reset system state owned by the deleted cycle. Call after the flush.

    - The live approved cycle: reset the classification (tier → pending,
      workflow → draft), as /historicize does, so the system doesn't keep
      showing an approval that no longer exists.
    - The in-flight cycle holding the review lock: release it, but only if no
      other locking cycle remains — otherwise deleting a stray draft would
      reopen a submitted cycle for editing without a CO decision.
    """
    if not system:
        return
    if deleted_status == "approved":
        # /approve doesn't historicize earlier approved rows, so several can
        # coexist; only reset when no approved cycle is left to back the state.
        # If workflow_status has moved on, a newer cycle owns the system tier
        # (/start-new historicizes the approved cycle and resets the tier, then the
        # new cycle's prefill writes its own) — resetting it would wipe that
        # cycle's working classification, so leave it alone.
        if system.workflow_status == "approved":
            other_approved = await session.scalar(
                select(Assessment.id)
                .where(Assessment.ai_system_id == system.id)
                .where(Assessment.status == "approved")
                .limit(1)
            )
            if other_approved is None:
                system.tier = "pending"
                system.workflow_status = "draft"
        return
    if deleted_status not in _LOCKING_STATUSES or system.workflow_status not in (
        "pending_review",
        "returned",
    ):
        return
    other_locking = await session.scalar(
        select(Assessment.id)
        .where(Assessment.ai_system_id == system.id)
        .where(Assessment.status.in_(_LOCKING_STATUSES))
        .limit(1)
    )
    if not other_locking:
        system.workflow_status = "draft"


async def _delete_generated_requirements(
    session: AsyncSession, assessment_id: str
) -> int:
    """Delete auto-generated requirements for this assessment.

    Auto-generated = requirement_ref is not null. With 1:N, a requirement belongs to
    exactly one assessment, so no shared-requirement check is needed.
    """
    to_delete = (
        (
            await session.execute(
                select(Requirement.id)
                .where(Requirement.assessment_id == assessment_id)
                .where(Requirement.requirement_ref.is_not(None))
            )
        )
        .scalars()
        .all()
    )
    if not to_delete:
        return 0
    await session.execute(
        Requirement.__table__.delete().where(Requirement.id.in_(to_delete))
    )
    return len(to_delete)


@router.post(
    "/assessments/{assessment_id}/generate-obligations",
    response_model=GenerateObligationsResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def generate_obligations(assessment_id: str) -> GenerateObligationsResponse:
    async with SessionLocal() as session:
        assessment = await _load(session, assessment_id)
        if assessment.status == "approved":
            raise HTTPException(409, "Approved assessments are immutable")

        existing = (
            await session.execute(
                select(func.count())
                .select_from(Obligation)
                .where(Obligation.assessment_id == assessment_id)
            )
        ).scalar_one()
        if existing > 0:
            raise HTTPException(
                409,
                "Obligations already generated — create a new assessment to reassess",
            )

        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == assessment.ai_system_id)
            )
        ).scalar_one_or_none()
        if not system:
            raise HTTPException(404, f"AI system {assessment.ai_system_id} not found")

        created, prefilled = await _generate_obligations_in_session(
            session, assessment, system
        )
        await session.commit()
        for r in created:
            await session.refresh(r)

        if not created:
            message = f"No obligations defined for framework {assessment.framework_id} at tier '{system.tier}'."
        else:
            message = (
                f"Generated {len(created)} obligation(s) for tier '{system.tier}'."
            )
            if prefilled:
                message += " Owner/not-applicable status pre-filled from prior approved assessment."

        logger.info(
            "assessment.obligations_generated",
            extra={
                "assessment_id": assessment_id,
                "tier": system.tier,
                "count": len(created),
            },
        )
        return GenerateObligationsResponse(
            created=[ObligationResponse.model_validate(r) for r in created],
            message=message,
        )


@router.post(
    "/assessments/{assessment_id}/generate-requirements",
    response_model=GenerateRequirementsResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def generate_requirements(assessment_id: str) -> GenerateRequirementsResponse:
    async with SessionLocal() as session:
        assessment = await _load(session, assessment_id)
        if assessment.status == "approved":
            raise HTTPException(409, "Approved assessments are immutable")

        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == assessment.ai_system_id)
            )
        ).scalar_one_or_none()
        if not system:
            raise HTTPException(404, f"AI system {assessment.ai_system_id} not found")

        obligations = (
            (
                await session.execute(
                    select(Obligation).where(Obligation.assessment_id == assessment_id)
                )
            )
            .scalars()
            .all()
        )
        if not obligations:
            raise HTTPException(
                422,
                "No obligations to generate requirements for — generate obligations first",
            )

        # Idempotent: skip any obligation that already has >=1 linked requirement.
        linked_obl_ids = set(
            (
                await session.execute(
                    select(Requirement.obligation_id).where(
                        Requirement.obligation_id.in_([o.id for o in obligations])
                    )
                )
            )
            .scalars()
            .all()
        )
        targets = [o for o in obligations if o.id not in linked_obl_ids]

        created = await _generate_requirements_in_session(
            session,
            targets,
            system.tier,
            getattr(system, "org_role", "provider") or "provider",
        )
        await session.commit()
        for r in created:
            await session.refresh(r)

        skipped = len(obligations) - len(targets)
        if not created:
            message = "No new requirements generated — all obligations already have requirements or none are defined."
        else:
            message = (
                f"Generated {len(created)} requirement(s) for tier '{system.tier}'."
            )
            if skipped:
                message += (
                    f" Skipped {skipped} obligation(s) that already had requirements.."
                )

        logger.info(
            "assessment.requirements_generated",
            extra={
                "assessment_id": assessment_id,
                "tier": system.tier,
                "count": len(created),
                "skipped": skipped,
            },
        )
        return GenerateRequirementsResponse(
            created=[RequirementResponse.model_validate(r) for r in created],
            message=message,
        )


@router.post(
    "/assessments/{assessment_id}/submit",
    response_model=AssessmentResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def submit_assessment(assessment_id: str, request: Request) -> AssessmentResponse:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        if row.status == "approved":
            raise HTTPException(409, "Approved assessments are immutable")
        # Submit only advances a draft-like assessment to "submitted". Allowing it from
        # a review state (pending_review/under_review) would reset workflow progress.
        if row.status not in ("draft", "questionnaire_pending"):
            raise HTTPException(
                422,
                f"Cannot submit an assessment in '{row.status}' status — only draft assessments can be submitted",
            )
        obligation_count = (
            await session.execute(
                select(func.count())
                .select_from(Obligation)
                .where(Obligation.assessment_id == assessment_id)
            )
        ).scalar_one()
        if obligation_count == 0:
            raise HTTPException(
                422, "Cannot submit — generate or add at least one obligation first"
            )
        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == row.ai_system_id)
            )
        ).scalar_one_or_none()
        before_status = row.status
        row.status = "submitted"
        row.updated_at = datetime.now(timezone.utc)
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.submitted",
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=row.ai_system_id,
            ai_system_name=system.name if system else "",
            changes={"status": {"before": before_status, "after": "submitted"}},
        )
        await session.commit()
        await session.refresh(row)
    logger.info("assessment.submitted", extra={"assessment_id": assessment_id})
    return AssessmentResponse.model_validate(row)


@router.post(
    "/assessments/{assessment_id}/approve",
    response_model=AssessmentResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_APPROVE))],
)
async def approve_assessment(
    assessment_id: str, request: Request
) -> AssessmentResponse:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        if row.status == "approved":
            raise HTTPException(409, "Assessment already approved")
        before_status = row.status
        row.status = "approved"
        row.confirmed_by = current_user
        row.updated_at = datetime.now(timezone.utc)
        # Also advance the system workflow status so the registry reflects approval.
        sys_row = await session.get(AISystem, row.ai_system_id)
        if sys_row and sys_row.workflow_status not in ("approved", "rejected"):
            sys_row.workflow_status = "approved"
        await refresh_assessment_score(session, assessment_id)
        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == row.ai_system_id)
            )
        ).scalar_one_or_none()
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.approved",
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=row.ai_system_id,
            ai_system_name=system.name if system else "",
            changes={"status": {"before": before_status, "after": "approved"}},
        )
        await session.commit()
        await session.refresh(row)
    logger.info(
        "assessment.approved",
        extra={"assessment_id": assessment_id, "score": row.score},
    )
    return AssessmentResponse.model_validate(row)


@router.post(
    "/assessments/{assessment_id}/abort",
    response_model=dict,
    dependencies=[Depends(require_permission(ASSESSMENTS_WRITE))],
)
async def abort_assessment(assessment_id: str, request: Request) -> dict:
    """Delete an assessment that has not yet been approved.

    For assessments already submitted to a CO (status submitted/pending_review/under_review),
    an audit event is logged so the CO can see the assessment was aborted while under review.
    """
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(Assessment)
                .where(Assessment.id == assessment_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"Assessment {assessment_id} not found")
        # Abort is for in-flight cycles only. Issued records are removed via
        # DELETE (CO-only) or archived via /historicize.
        if row.status in _ISSUED_STATUSES:
            raise HTTPException(
                409,
                "Cannot abort an approved or historicized assessment — use "
                "/historicize, or a compliance officer may delete it",
            )
        under_review = row.status in _SUBMITTED_STATUSES
        system = await _lock_system(session, row.ai_system_id)
        await _assert_may_delete(row, system, current_user)
        action = (
            "assessment.aborted_under_review" if under_review else "assessment.aborted"
        )
        log_audit_event(
            session,
            actor=current_user,
            action=action,
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=row.ai_system_id,
            ai_system_name=system.name if system else "",
            changes={"status": {"before": row.status, "after": "deleted"}},
        )
        await _delete_generated_requirements(session, assessment_id)
        await session.delete(row)
        await session.flush()
        await _reset_system_after_delete(session, system, row.status)
        if system:
            await sync_system_compliance(session, system.id)
        await session.commit()
    logger.info("assessment.aborted", extra={"assessment_id": assessment_id})
    return {"status": "deleted", "id": assessment_id}


@router.post(
    "/assessments/{assessment_id}/historicize",
    response_model=AssessmentResponse,
    dependencies=[Depends(require_permission(ASSESSMENTS_APPROVE))],
)
async def historicize_assessment(
    assessment_id: str, request: Request
) -> AssessmentResponse:
    """Mark an approved assessment as inactive and reset the system's risk classification.

    Used when a document is replaced/deleted after a CO has already approved the assessment.
    The assessment is kept for audit purposes (status = "inactive") but the system tier is
    reset to "pending" so a new assessment is required.
    """
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        row = await _load(session, assessment_id)
        if row.status != "approved":
            raise HTTPException(422, "Only approved assessments can be historicized")
        before_status = row.status
        row.status = "inactive"
        row.updated_at = datetime.now(timezone.utc)
        system = (
            await session.execute(
                select(AISystem).where(AISystem.id == row.ai_system_id)
            )
        ).scalar_one_or_none()
        if system:
            # Reset the risk classification so a fresh assessment is required, but
            # leave org_role intact — it is a NOT NULL registry column and a required
            # field on AISystemResponse, so nulling it would break the row's validation
            # and 500 on the next read. Resync the compliance score now that this
            # approved assessment is inactive, otherwise it goes stale.
            system.tier = "pending"
            system.workflow_status = "draft"
            await session.flush()
            await sync_system_compliance(session, system.id)
        log_audit_event(
            session,
            actor=current_user,
            action="assessment.historicized",
            resource_type="assessment",
            resource_id=assessment_id,
            ai_system_id=row.ai_system_id,
            ai_system_name=system.name if system else "",
            changes={"status": {"before": before_status, "after": "inactive"}},
        )
        await session.commit()
        await session.refresh(row)
    logger.info("assessment.historicized", extra={"assessment_id": assessment_id})
    return AssessmentResponse.model_validate(row)
