"""Assessment Prefill Worker — durable DB-polling replacement for FastAPI BackgroundTasks.

Polls Postgres for assessments with ``llm_status='pending'``, claims one with
``FOR UPDATE SKIP LOCKED`` (safe at any replica count), flips it to ``'processing'``,
then runs the same prefill pipeline that the registry backend runs in-process.

On startup (and each poll cycle) rows stuck in ``'processing'`` for longer than
``STALE_TIMEOUT`` are reset to ``'pending'`` (pod-crash recovery). A per-run heartbeat
refreshes ``llm_status_changed_at`` every ``HEARTBEAT_INTERVAL`` seconds so a live run
that exceeds ``STALE_TIMEOUT`` is never mistaken for a stale one.
"""

import asyncio
import contextlib
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ai_trust_logging import get_logger
from ai_trust_persistence.models.ai_system import AISystem
from ai_trust_persistence.models.assessment import Assessment

# app.* is importable because the Dockerfile COPYs the full registry backend/ on top
# of its own entry point. The pipeline and helpers live there — single source of truth.
from app.routers.assessment import _run_prefill_background, _system_owner

POLL_INTERVAL = int(os.environ.get("PREFILL_POLL_INTERVAL", "30"))
# A processing row older than this is assumed abandoned (crashed executor).
# Default: 10 × poll interval, minimum 5 minutes.
STALE_TIMEOUT = int(
    os.environ.get("PREFILL_STALE_TIMEOUT", str(max(POLL_INTERVAL * 10, 300)))
)
# Heartbeat refreshes llm_status_changed_at every N seconds during a live run so a
# long-running prefill is never reclaimed by _reset_stale_processing.
HEARTBEAT_INTERVAL = max(STALE_TIMEOUT // 3, 60)
# Service principal used for document retrieval when a system has no registered owner.
# Must be seeded in OpenFGA (openfga-provision SERVICE_PRINCIPAL_ROLES).
PREFILL_WORKER_PRINCIPAL = os.environ.get(
    "PREFILL_WORKER_SERVICE_PRINCIPAL", "svc-prefill-worker"
)

log = get_logger(__name__)

DATABASE_URL = os.environ["DATABASE_URL"]
engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

try:
    from ai_trust_tenancy import install_tenant_scoping

    install_tenant_scoping(engine)
except ImportError:
    pass


async def _reset_stale_processing() -> int:
    """Flip abandoned 'processing' rows back to 'pending'.

    Only rows whose llm_status_changed_at is older than STALE_TIMEOUT (or NULL)
    are touched — rows with a live heartbeat are left alone.
    """
    stale_before = datetime.now(timezone.utc) - timedelta(seconds=STALE_TIMEOUT)
    async with SessionLocal() as session:
        result = await session.execute(
            update(Assessment)
            .where(
                Assessment.llm_status == "processing",
                or_(
                    Assessment.llm_status_changed_at.is_(None),
                    Assessment.llm_status_changed_at < stale_before,
                ),
            )
            .values(llm_status="pending")
        )
        await session.commit()
        count = result.rowcount or 0
    if count:
        log.info("prefill_worker.requeued_stale", extra={"count": count})
    return count


async def _claim_one() -> tuple | None:
    """Atomically claim one pending assessment.

    Uses SELECT … FOR UPDATE SKIP LOCKED so multiple worker replicas never
    double-schedule the same assessment. Returns (assessment_id, system_id, user)
    or None when the queue is empty.
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(Assessment, AISystem)
            .join(AISystem, AISystem.id == Assessment.ai_system_id)
            .where(
                Assessment.llm_status == "pending",
                Assessment.status != "inactive",
            )
            .order_by(Assessment.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = result.one_or_none()
        if row is None:
            return None
        assessment, system = row
        assessment.llm_status = "processing"
        await session.commit()
        return (
            assessment.id,
            system.id,
            _system_owner(system) or PREFILL_WORKER_PRINCIPAL,
        )


async def _heartbeat(assessment_id: str) -> None:
    """Keep llm_status_changed_at fresh so stale-reset never reclaims a live run."""
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL)
        try:
            async with SessionLocal() as session:
                await session.execute(
                    update(Assessment)
                    .where(Assessment.id == assessment_id)
                    .values(llm_status_changed_at=func.now())
                )
                await session.commit()
        except Exception:
            log.exception(
                "prefill_worker.heartbeat_error",
                extra={"assessment_id": assessment_id},
            )


async def _drain() -> None:
    """Claim and run prefill for every pending assessment, then return."""
    while True:
        claimed = await _claim_one()
        if claimed is None:
            return
        assessment_id, system_id, user = claimed
        log.info(
            "prefill_worker.processing",
            extra={"assessment_id": assessment_id, "system_id": system_id},
        )
        heartbeat = asyncio.ensure_future(_heartbeat(assessment_id))
        try:
            await _run_prefill_background(system_id, assessment_id, user)
        except Exception as exc:
            # _run_prefill_background is responsible for writing llm_status=failed.
            # If that write itself fails (e.g. DB outage during error handling) the row
            # stays processing indefinitely — /open does not retry processing, and
            # _claim_one excludes it. Crashing here guarantees the stale-reset
            # reclaims the row on the next poll cycle (or pod start).
            log.exception(
                "prefill_worker.error",
                extra={
                    "assessment_id": assessment_id,
                    "system_id": system_id,
                    "error": str(exc),
                },
            )
            raise SystemExit(1) from exc
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat


async def main() -> None:
    log.info("prefill_worker.starting", extra={"interval": POLL_INTERVAL})
    await _reset_stale_processing()
    log.info("prefill_worker.started")

    while True:
        try:
            await _drain()
        except Exception:
            log.exception("prefill_worker.loop_error")
        await asyncio.sleep(POLL_INTERVAL)
        await _reset_stale_processing()


if __name__ == "__main__":
    asyncio.run(main())
