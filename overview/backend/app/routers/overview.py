from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import aliased

from ai_trust_logging import get_logger
from ai_trust_persistence import SessionLocal
from ai_trust_persistence.models.ai_system import AISystem
from ai_trust_persistence.models.ai_system_model_card import AISystemModelCard
from ai_trust_persistence.models.requirement import Requirement
from ai_trust_persistence.models.evidence import Evidence, evidence_requirements
from ai_trust_persistence.models.model_card import ModelCard
from ai_trust_persistence.models.obligation import Obligation

router = APIRouter(tags=["overview"])
logger = get_logger(__name__)


@router.get("/recent-systems")
async def get_recent_systems(limit: int = Query(default=5, ge=1, le=20)) -> list[dict]:
    """Most recently registered AI systems across the organisation.

    Powers the Compliance Officer landing's "Recent AI Systems" row — enough
    columns to render the badge stack (tier + Art. 50 flags) + card subtitle,
    nothing more.
    """
    async with SessionLocal() as session:
        rows = (
            (
                await session.execute(
                    select(AISystem)
                    .order_by(AISystem.created_at.desc().nullslast())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
    return [
        {
            "id": r.id,
            "name": r.name,
            "version": r.version,
            "tier": r.tier,
            "workflow_status": r.workflow_status,
            "is_chatbot": bool(r.is_chatbot),
            "generates_synthetic_content": bool(r.generates_synthetic_content),
            "co_issued_transparency": bool(r.co_issued_transparency),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/stats")
async def get_overview_stats() -> dict:
    async with SessionLocal() as session:
        total = (
            await session.execute(select(func.count()).select_from(AISystem))
        ).scalar_one()

        avg_compliance = float(
            (await session.execute(select(func.avg(AISystem.compliance)))).scalar_one()
            or 0.0
        )

        tier_rows = (
            await session.execute(
                select(AISystem.tier, func.count().label("n")).group_by(AISystem.tier)
            )
        ).all()
        by_tier = {r.tier: r.n for r in tier_rows}

        lifecycle_rows = (
            await session.execute(
                select(AISystem.lifecycle, func.count().label("n")).group_by(
                    AISystem.lifecycle
                )
            )
        ).all()
        by_lifecycle = {r.lifecycle: r.n for r in lifecycle_rows}

        fully_compliant = (
            await session.execute(
                select(func.count())
                .select_from(AISystem)
                .where(AISystem.compliance >= 100)
            )
        ).scalar_one()

        high_risk_on_market = (
            await session.execute(
                select(func.count())
                .select_from(AISystem)
                .where(
                    AISystem.tier == "high",
                    AISystem.lifecycle.in_(["market", "service"]),
                )
            )
        ).scalar_one()

        compliance_by_tier_rows = (
            await session.execute(
                select(
                    AISystem.tier, func.avg(AISystem.compliance).label("avg_c")
                ).group_by(AISystem.tier)
            )
        ).all()
        compliance_by_tier = {
            r.tier: round(float(r.avg_c), 1) for r in compliance_by_tier_rows
        }

        type_rows = (
            await session.execute(
                select(AISystem.system_type, func.count().label("n")).group_by(
                    AISystem.system_type
                )
            )
        ).all()
        by_type = {r.system_type: r.n for r in type_rows}

        total_models = (
            await session.execute(select(func.count()).select_from(ModelCard))
        ).scalar_one()

        model_type_rows = (
            await session.execute(
                select(ModelCard.task_type, func.count().label("n")).group_by(
                    ModelCard.task_type
                )
            )
        ).all()
        by_model_type = {r.task_type: r.n for r in model_type_rows}

        model_validation_rows = (
            await session.execute(
                select(ModelCard.validation_status, func.count().label("n")).group_by(
                    ModelCard.validation_status
                )
            )
        ).all()
        by_model_validation_status = {
            (r.validation_status or "unknown"): r.n for r in model_validation_rows
        }

        # Compliance histogram — single aggregate query instead of loading all rows.
        hist_row = (
            await session.execute(
                select(
                    func.sum(case((AISystem.compliance < 20, 1), else_=0)).label("b0"),
                    func.sum(
                        case(
                            (
                                and_(
                                    AISystem.compliance >= 20, AISystem.compliance < 40
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ).label("b1"),
                    func.sum(
                        case(
                            (
                                and_(
                                    AISystem.compliance >= 40, AISystem.compliance < 60
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ).label("b2"),
                    func.sum(
                        case(
                            (
                                and_(
                                    AISystem.compliance >= 60, AISystem.compliance < 80
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ).label("b3"),
                    func.sum(case((AISystem.compliance >= 80, 1), else_=0)).label("b4"),
                )
            )
        ).one()
        buckets = {
            "0–20": int(hist_row.b0 or 0),
            "20–40": int(hist_row.b1 or 0),
            "40–60": int(hist_row.b2 or 0),
            "60–80": int(hist_row.b3 or 0),
            "80–100": int(hist_row.b4 or 0),
        }

        recent_rows = (
            (
                await session.execute(
                    select(AISystem).order_by(AISystem.created_at.desc()).limit(10)
                )
            )
            .scalars()
            .all()
        )
        recent = [
            {
                "id": r.id,
                "name": r.name,
                "tier": r.tier,
                "lifecycle": r.lifecycle,
                "compliance": r.compliance,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in recent_rows
        ]

        attention_rows = (
            (
                await session.execute(
                    select(AISystem)
                    .where(
                        or_(
                            AISystem.tier == "prohibited",
                            and_(
                                AISystem.tier == "high",
                                AISystem.lifecycle.in_(["market", "service"]),
                                AISystem.compliance < 50,
                            ),
                            and_(
                                AISystem.lifecycle.in_(["market", "service"]),
                                # checks if there is one model registered
                                ~exists(
                                    select(
                                        AISystemModelCard.__table__.c.system_id
                                    ).where(
                                        AISystemModelCard.__table__.c.system_id
                                        == AISystem.id
                                    )
                                ).correlate(AISystem),
                            ),
                        )
                    )
                    .order_by(AISystem.compliance.asc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        attention = [
            {
                "id": r.id,
                "name": r.name,
                "tier": r.tier,
                "lifecycle": r.lifecycle,
                "compliance": r.compliance,
                "reason": (
                    "Prohibited system"
                    if r.tier == "prohibited"
                    else "High-risk on market with low compliance"
                    if r.tier == "high" and r.compliance < 50
                    else "On market without model card"
                ),
            }
            for r in attention_rows
        ]

    logger.info("overview.stats_fetched", extra={"total": total})
    return {
        "total_systems": total,
        "avg_compliance": round(avg_compliance, 1),
        "fully_compliant": fully_compliant,
        "high_risk_on_market": high_risk_on_market,
        "prohibited_count": by_tier.get("prohibited", 0),
        "high_count": by_tier.get("high", 0),
        "total_models": total_models,
        "by_tier": by_tier,
        "by_lifecycle": by_lifecycle,
        "by_type": by_type,
        "compliance_by_tier": compliance_by_tier,
        "compliance_histogram": buckets,
        "by_model_type": by_model_type,
        "by_model_validation_status": by_model_validation_status,
        "recent": recent,
        "attention": attention,
    }


@router.get("/compliance-stats")
async def get_compliance_stats(
    window_days: int = Query(default=30, ge=1, le=365),
) -> dict:
    today = date.today()
    window_end = today + timedelta(days=window_days)

    async with SessionLocal() as session:
        # Obligation status counts
        obl_rows = (
            await session.execute(
                select(Obligation.status, func.count().label("n")).group_by(
                    Obligation.status
                )
            )
        ).all()
        obligation_status = {r.status: r.n for r in obl_rows}

        # Evidence gap
        expired_count = (
            await session.execute(
                select(func.count())
                .select_from(Evidence)
                .where(
                    Evidence.status == "approved",
                    Evidence.validity_until < today,
                )
            )
        ).scalar_one()

        expiring_count = (
            await session.execute(
                select(func.count())
                .select_from(Evidence)
                .where(
                    Evidence.status == "approved",
                    Evidence.validity_until >= today,
                    Evidence.validity_until < window_end,
                )
            )
        ).scalar_one()

        # Obligations with no approved evidence via linked requirements — NOT EXISTS subquery
        missing_count = (
            await session.execute(
                select(func.count())
                .select_from(Obligation)
                .where(
                    Obligation.status.not_in(["fulfilled", "not_applicable"]),
                    ~(
                        select(evidence_requirements.c.evidence_id)
                        .join(
                            Requirement,
                            Requirement.id == evidence_requirements.c.requirement_id,
                        )
                        .join(
                            Evidence, Evidence.id == evidence_requirements.c.evidence_id
                        )
                        .where(
                            Requirement.obligation_id == Obligation.id,
                            Evidence.status == "approved",
                        )
                        .correlate(Obligation)
                        .exists()
                    ),
                )
            )
        ).scalar_one()

        # Expiring evidence — approved evidence with validity_until within the window,
        # soonest first. (Powers the "Evidence Expiring Soon" widget.)
        # ai_system_id is resolved via evidence_requirements → Requirement.ai_system_id
        evd_req = aliased(Requirement)
        evd_sys = aliased(AISystem)
        evd_deadlines = (
            await session.execute(
                select(
                    Evidence.id,
                    Evidence.title,
                    Evidence.validity_until.label("due_date"),
                    Evidence.status,
                    evd_req.ai_system_id,
                    evd_sys.name.label("ai_system_name"),
                )
                .join(
                    evidence_requirements,
                    evidence_requirements.c.evidence_id == Evidence.id,
                )
                .join(evd_req, evd_req.id == evidence_requirements.c.requirement_id)
                .join(evd_sys, evd_sys.id == evd_req.ai_system_id)
                .where(
                    Evidence.validity_until >= today,
                    Evidence.validity_until < window_end,
                    Evidence.status == "approved",
                )
                .distinct(Evidence.id)
                .order_by(Evidence.id, Evidence.validity_until.asc())
                .limit(30)
            )
        ).all()

        deadlines = [
            {
                "type": "evidence",
                "id": r.id,
                "title": r.title,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "status": r.status,
                "ai_system_id": r.ai_system_id,
                "ai_system_name": r.ai_system_name,
                "framework_id": None,
            }
            for r in evd_deadlines
        ]

        # Risk heat map — GROUP BY tier x compliance bucket, max 20 rows
        tier_x = case(
            (AISystem.tier == "minimal_no", 1),
            (AISystem.tier == "transparency", 2),
            (AISystem.tier == "gpai-standard", 2),
            (AISystem.tier == "high", 3),
            (AISystem.tier == "gpai-systemic", 3),
            (AISystem.tier == "prohibited", 4),
            else_=1,
        ).label("tier_x")

        residual_y = case(
            (AISystem.compliance >= 80, 10),
            (AISystem.compliance >= 60, 30),
            (AISystem.compliance >= 40, 50),
            (AISystem.compliance >= 20, 70),
            else_=90,
        ).label("residual_risk_y")

        heatmap_rows = (
            await session.execute(
                select(
                    AISystem.tier, tier_x, residual_y, func.count().label("n")
                ).group_by(AISystem.tier, tier_x, residual_y)
            )
        ).all()
        risk_heatmap = [
            {
                "tier": r.tier,
                "tier_x": r.tier_x,
                "residual_risk_y": r.residual_risk_y,
                "count": r.n,
            }
            for r in heatmap_rows
        ]

    logger.info("overview.compliance_stats_fetched", extra={"window_days": window_days})
    return {
        "obligation_status": obligation_status,
        "evidence_gap": {
            "expired": int(expired_count),
            "expiring_soon": int(expiring_count),
            "missing": int(missing_count),
        },
        "upcoming_deadlines": deadlines,
        "risk_heatmap": risk_heatmap,
    }
