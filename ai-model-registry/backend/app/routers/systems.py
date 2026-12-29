from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timezone

import httpx
from ai_trust_authorization import (
    check_permission,
    get_current_user,
    require_permission,
)
from ai_trust_authorization.constants import (
    SYSTEMS_APPROVE,
    SYSTEMS_READ,
    SYSTEMS_WRITE,
)
from ai_trust_logging import get_logger
from ai_trust_persistence import SessionLocal
from ai_trust_persistence.audit import log_audit_event
from ai_trust_persistence.models.ai_system import AISystem
from ai_trust_persistence.models.ai_system_model_card import AISystemModelCard
from ai_trust_persistence.models.assessment import Assessment
from ai_trust_persistence.models.model_card import ModelCard
from app import object_store_client
from app.routers.workflow import _active_sub_assignment, _get_steps
from app.schemas import (
    VALID_LIFECYCLES,
    VALID_ROLES,
    AISystemResponse,
    AISystemUpdate,
    DownloadUrlResponse,
    QuestionnaireAnswersPatch,
    RegistrationDocument,
    SystemModelLinkBody,
    SystemModelResponse,
)
from app.workflow_utils import section_owner
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy import and_, cast, delete, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert

router = APIRouter(tags=["systems"])
logger = get_logger(__name__)

_USERS_BACKEND_URL = os.getenv("USERS_BACKEND_URL", "").rstrip("/")


# Shared by the single-system (`_assert_valid_contributors`) and batch-import paths.
INELIGIBLE_CONTRIBUTOR_MSG = (
    "Users who approve risk classifications (compliance officers) cannot "
    "be added as contributors"
)


async def _blocked_contributor_usernames() -> set[str]:
    """Usernames ineligible as contributors — everyone who holds `systems:approve`
    (separation of duties: approvers issue the classification, they don't
    contribute to it). Resolved by permission via the users backend, so a custom
    role holding `systems:approve` is blocked too — never by role name (#387).

    Calls the users backend's service-to-service route
    (`/internal/users/by-permission`) — the public `/v1/users/by-permission`
    needs a caller identity this server-side check doesn't have.

    Fail-open: returns an empty set when USERS_BACKEND_URL is unset or the users
    service is unreachable — the UI already enforces eligibility at selection time.
    A failed lookup is logged so a broken check doesn't go unnoticed.
    """
    if not _USERS_BACKEND_URL:
        return set()
    async with httpx.AsyncClient(timeout=3.0) as client:
        try:
            r = await client.get(
                f"{_USERS_BACKEND_URL}/internal/users/by-permission",
                params={"permission": SYSTEMS_APPROVE},
            )
            r.raise_for_status()
            # json() → ValueError on a non-JSON body (e.g. an LB's HTML error page);
            # a non-list body → TypeError. All of these mean "can't determine the
            # denylist" → fail open.
            data = r.json()
            if not isinstance(data, list):
                raise TypeError(f"expected a list, got {type(data).__name__}")
            return {u for u in data if isinstance(u, str)}
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            logger.warning(
                "contributor.approver_lookup_failed", extra={"error": str(exc)}
            )
            return set()


async def _assert_valid_contributors(usernames: list[str]) -> None:
    """Raise 422 if any username holds `systems:approve` (approvers can't contribute)."""
    if not usernames:
        return
    blocked = await _blocked_contributor_usernames()
    ineligible = [u for u in usernames if u in blocked]
    if ineligible:
        raise HTTPException(
            422,
            f"{INELIGIBLE_CONTRIBUTOR_MSG}: {ineligible}",
        )


_IMMUTABLE_FIELDS = frozenset({"tier", "basis", "annex_iii_area"})

# Fields backed by NOT NULL columns — an explicit null in an update is a 422, not a 500.
_REQUIRED_FIELDS = frozenset(
    {"name", "lifecycle", "org_role", "description", "intended_purpose"}
)

# Supporting documents accepted for full-manual registration (extension allowlist).
_ALLOWED_DOC_EXTENSIONS = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".txt",
        ".md",
        ".ppt",
        ".pptx",
        ".xls",
        ".xlsx",
        ".csv",
        ".png",
        ".jpg",
        ".jpeg",
    }
)

# Cap on registration-document uploads. Checked against Content-Length (early reject)
# and the actual read length (guards a missing/spoofed header) so a large upload can't
# OOM the process via file.read() loading it all into memory.
MAX_DOC_SIZE = 20 * 1024 * 1024  # 20 MB

# The pending status each questionnaire section may be edited in, plus the assignee
# column that owns it.
_SECTION_STATUS = {"business": "business_pending", "technical": "technical_pending"}


async def _assert_can_edit_section(
    session, row: AISystem, section: str, current_user: str
) -> None:
    """Enforce the section edit-lock: while a sub-assignment is active, only the
    contributor holding the token may edit; otherwise only the section owner may.

    A ``None`` holder (e.g. an unassigned draft) imposes no restriction so the
    creator can still fill things in before assigning."""
    steps = await _get_steps(session, row.id)
    holder = _active_sub_assignment(steps, section)
    if holder is None:
        holder = section_owner(row, section)
    if holder and current_user != holder:
        raise HTTPException(
            403, f"The '{section}' section is currently assigned to {holder}"
        )


def _escape_like(value: str) -> str:
    """Escape LIKE wildcards so a search for "50%" matches literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _visibility_filter(request: Request) -> list:
    """Row-visibility conditions for the caller.

    CO (systems:approve) and read-only roles (no systems:write) see everything.
    Business Owners and AI Engineers (write but not approve) see only systems
    where they are the owner or an explicit contributor.
    """
    current_user = get_current_user(request)
    is_co, has_write = await asyncio.gather(
        check_permission(current_user, SYSTEMS_APPROVE),
        check_permission(current_user, SYSTEMS_WRITE),
    )
    if not (has_write and not is_co):
        return []
    return [
        or_(
            AISystem.business_owners == current_user,
            AISystem.contributors.contains(cast([current_user], JSONB)),
        )
    ]


# Cap on ?owner_match= values — keeps the query string bounded when a short
# search term matches many user names (mirrored in the registry frontend).
OWNER_MATCH_MAX = 50


@router.get(
    "/systems",
    response_model=list[AISystemResponse],
    dependencies=[Depends(require_permission(SYSTEMS_READ))],
)
async def list_systems(
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(
        default=None,
        description="Case-insensitive substring match on system name or owner username.",
    ),
    owner_match: list[str] | None = Query(
        default=None,
        max_length=OWNER_MATCH_MAX,
        description=(
            "Owner usernames that also count as a `search` hit (repeatable, OR). "
            "Full names live in Keycloak, not Postgres, so the UI resolves the "
            "search term against the user names it already shows and passes the "
            "matching usernames here. Ignored without `search`."
        ),
    ),
    tier: list[str] | None = Query(
        default=None,
        description="Risk filter (repeatable, OR). Matches only approved systems with one of these tiers.",
    ),
    org_role: list[str] | None = Query(
        default=None,
        description=(
            "Organisation-role filter (repeatable, OR) on the *effective* role: "
            "a system that is not approved yet counts as 'pending'."
        ),
    ),
    owner: list[str] | None = Query(
        default=None,
        description="Owner filter (repeatable, OR) on business_owners.",
    ),
) -> list[AISystemResponse]:
    """Paginated, server-side filtered system list.

    The total number of matching rows (before limit/offset) is returned in the
    ``X-Total-Count`` header so the UI can render page counts without changing
    the list response shape.
    """
    conds = await _visibility_filter(request)
    if search and search.strip():
        pattern = f"%{_escape_like(search.strip())}%"
        conds.append(
            or_(
                AISystem.name.ilike(pattern, escape="\\"),
                AISystem.business_owners.ilike(pattern, escape="\\"),
                *([AISystem.business_owners.in_(owner_match)] if owner_match else []),
            )
        )
    if tier:
        conds.append(AISystem.workflow_status == "approved")
        conds.append(AISystem.tier.in_(tier))
    if org_role:
        # Mirrors the table's display rule: until approval the role shows "pending".
        role_conds = []
        if "pending" in org_role:
            role_conds.append(AISystem.workflow_status != "approved")
            role_conds.append(AISystem.org_role == "pending")
            role_conds.append(AISystem.org_role.is_(None))
        concrete = [r for r in org_role if r != "pending"]
        if concrete:
            role_conds.append(
                and_(
                    AISystem.workflow_status == "approved",
                    AISystem.org_role.in_(concrete),
                )
            )
        conds.append(or_(*role_conds))
    if owner:
        conds.append(AISystem.business_owners.in_(owner))

    async with SessionLocal() as session:
        total = (
            await session.execute(
                select(func.count()).select_from(AISystem).where(*conds)
            )
        ).scalar_one()
        q = (
            select(AISystem)
            .where(*conds)
            # id is a secondary sort key so offset pagination is stable: a batch
            # import inserts many rows in one transaction sharing the same
            # created_at (func.now()), and without a tiebreaker Postgres may order
            # successive LIMIT/OFFSET pages differently — dropping or duplicating
            # rows across pages.
            .order_by(AISystem.created_at.desc(), AISystem.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await session.execute(q)
        response.headers["X-Total-Count"] = str(total)
        return [AISystemResponse.model_validate(r) for r in result.scalars().all()]


@router.get(
    "/systems/owners",
    response_model=list[str],
    dependencies=[Depends(require_permission(SYSTEMS_READ))],
)
async def list_system_owners(request: Request) -> list[str]:
    """Distinct owner usernames across every system the caller can see.

    Feeds the Systems-table Owner filter, which can no longer derive its options
    from the (now paginated) rows. Declared before ``/systems/{system_id}`` so
    "owners" is not captured as a system id.
    """
    conds = await _visibility_filter(request)
    async with SessionLocal() as session:
        result = await session.execute(
            select(AISystem.business_owners)
            .where(AISystem.business_owners.is_not(None), *conds)
            .distinct()
            .order_by(AISystem.business_owners)
        )
        return [r for r in result.scalars().all() if r]


@router.get(
    "/systems/{system_id}",
    response_model=AISystemResponse,
    dependencies=[Depends(require_permission(SYSTEMS_READ))],
)
async def get_system(system_id: str) -> AISystemResponse:
    async with SessionLocal() as session:
        result = await session.execute(select(AISystem).where(AISystem.id == system_id))
        row = result.scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"System {system_id} not found")
        return AISystemResponse.model_validate(row)


@router.put(
    "/systems/{system_id}",
    response_model=AISystemResponse,
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def update_system(
    system_id: str, body: AISystemUpdate, request: Request
) -> AISystemResponse:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    updates = body.model_dump(exclude_unset=True)

    immutable_attempted = _IMMUTABLE_FIELDS & updates.keys()
    if immutable_attempted:
        raise HTTPException(
            422,
            f"Fields are immutable: {sorted(immutable_attempted)}",
        )

    # These map to NOT NULL columns. With exclude_unset an explicit null is "set",
    # so reject it up front — otherwise setattr(row, field, None) reaches commit()
    # and raises an IntegrityError (500) instead of a clean 422.
    nulled_required = {
        f for f in _REQUIRED_FIELDS & updates.keys() if updates[f] is None
    }
    if nulled_required:
        raise HTTPException(422, f"Fields cannot be null: {sorted(nulled_required)}")

    if body.lifecycle is not None and body.lifecycle not in VALID_LIFECYCLES:
        raise HTTPException(422, f"Invalid lifecycle '{body.lifecycle}'")
    if body.org_role is not None and body.org_role not in VALID_ROLES:
        raise HTTPException(422, f"Invalid org_role '{body.org_role}'")
    if body.contributors is not None:
        await _assert_valid_contributors(body.contributors)
    async with SessionLocal() as session:
        result = await session.execute(select(AISystem).where(AISystem.id == system_id))
        row = result.scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"System {system_id} not found")

        if row.assignee_username and current_user != row.assignee_username:
            raise HTTPException(403, "Only the assigned user may update this system")

        for field, value in updates.items():
            setattr(row, field, value)
        row.updated_at = datetime.now(UTC)

        await session.commit()
        await session.refresh(row)

    logger.info(
        "system.updated",
        extra={"system_id": system_id, "fields": sorted(updates.keys())},
    )
    return AISystemResponse.model_validate(row)


@router.delete(
    "/systems/{system_id}",
    # Static gate before the DB read, so 404 vs 403 can't enumerate SYS-* IDs.
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def delete_system(system_id: str, request: Request) -> dict:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")
    async with SessionLocal() as session:
        result = await session.execute(
            select(AISystem).where(AISystem.id == system_id).with_for_update()
        )
        row = result.scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"System {system_id} not found")
        # Only the Owner may delete — no approver bypass (a CO may delete only a
        # system they own).
        if current_user != (row.business_owners or "").strip():
            raise HTTPException(403, "Only the system owner may delete this system")
        # Assessments of any status (incl. approved/inactive) block deletion; they
        # must be deleted explicitly first.
        has_assessment = await session.scalar(
            select(Assessment.id).where(Assessment.ai_system_id == system_id).limit(1)
        )
        if has_assessment:
            raise HTTPException(
                409, "Delete all assessments of this system before deleting it"
            )
        name = row.name
        await session.delete(row)
        log_audit_event(
            session,
            actor=current_user,
            action="system.deleted",
            resource_type="ai_system",
            resource_id=system_id,
            ai_system_id=system_id,
            ai_system_name=name,
        )
        await session.commit()
    logger.info("system.deleted", extra={"system_id": system_id, "system_name": name})
    return {"status": "deleted", "id": system_id, "name": name}


@router.get(
    "/systems/{system_id}/models",
    response_model=list[SystemModelResponse],
    dependencies=[Depends(require_permission(SYSTEMS_READ))],
)
# ponytail: system↔model link UI not yet built; frontend client.ts has dead stubs for
# addSystemModel, removeSystemModel, getSystemModels — metrics/sources/datasets empty until then
async def list_system_models(system_id: str) -> list[SystemModelResponse]:
    async with SessionLocal() as session:
        sys_result = await session.execute(
            select(AISystem).where(AISystem.id == system_id)
        )
        if not sys_result.scalar_one_or_none():
            raise HTTPException(404, f"System {system_id} not found")

        result = await session.execute(
            select(ModelCard, AISystemModelCard.__table__.c.role)
            .join(
                AISystemModelCard.__table__,
                ModelCard.id == AISystemModelCard.__table__.c.model_card_id,
            )
            .where(AISystemModelCard.__table__.c.system_id == system_id)
            .order_by(ModelCard.name)
        )
        return [
            SystemModelResponse.from_card(card, role) for card, role in result.all()
        ]


@router.post(
    "/systems/{system_id}/models",
    response_model=SystemModelResponse,
    status_code=200,
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def add_system_model(
    system_id: str, body: SystemModelLinkBody
) -> SystemModelResponse:
    # Upsert: creates the link on first call, updates role on repeat. Always 200 —
    # distinguishing insert from update requires xmax trickery the frontend doesn't need.
    async with SessionLocal() as session:
        sys_result = await session.execute(
            select(AISystem).where(AISystem.id == system_id)
        )
        if not sys_result.scalar_one_or_none():
            raise HTTPException(404, f"System {system_id} not found")

        mdl_result = await session.execute(
            select(ModelCard).where(ModelCard.id == body.model_card_id)
        )
        card = mdl_result.scalar_one_or_none()
        if not card:
            raise HTTPException(404, f"Model card {body.model_card_id} not found")

        await session.execute(
            pg_insert(AISystemModelCard.__table__)
            .values(
                system_id=system_id, model_card_id=body.model_card_id, role=body.role
            )
            .on_conflict_do_update(
                index_elements=["system_id", "model_card_id"],
                set_={"role": body.role},
            )
        )
        await session.commit()
        response = SystemModelResponse.from_card(card, body.role)

    logger.info(
        "system.model_linked",
        extra={
            "system_id": system_id,
            "model_card_id": body.model_card_id,
            "role": body.role,
        },
    )
    return response


@router.delete(
    "/systems/{system_id}/models/{model_card_id}",
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def remove_system_model(system_id: str, model_card_id: str) -> dict:
    async with SessionLocal() as session:
        result = await session.execute(
            delete(AISystemModelCard.__table__)
            .where(AISystemModelCard.__table__.c.system_id == system_id)
            .where(AISystemModelCard.__table__.c.model_card_id == model_card_id)
            .returning(AISystemModelCard.__table__.c.model_card_id)
        )
        if not result.fetchone():
            raise HTTPException(
                404, f"Link between {system_id} and {model_card_id} not found"
            )
        await session.commit()

    logger.info(
        "system.model_unlinked",
        extra={"system_id": system_id, "model_card_id": model_card_id},
    )
    return {
        "status": "unlinked",
        "system_id": system_id,
        "model_card_id": model_card_id,
    }


@router.patch(
    "/systems/{system_id}/questionnaire",
    response_model=AISystemResponse,
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def patch_questionnaire_answers(
    system_id: str, body: QuestionnaireAnswersPatch, request: Request
) -> AISystemResponse:
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")

    async with SessionLocal() as session:
        result = await session.execute(select(AISystem).where(AISystem.id == system_id))
        row = result.scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"System {system_id} not found")

        # Business answers are editable in draft (creator pre-fill) or business_pending;
        # technical answers only in technical_pending. During an info request the CO has
        # reopened exactly one section (info_requested_section) for revision. The section
        # edit-lock then decides who (owner vs active sub-assignee) may actually write.
        allowed_states = (
            ("draft", "business_pending")
            if body.section == "business"
            else ("technical_pending",)
        )
        info_reopened = (
            row.workflow_status == "info_requested"
            and row.info_requested_section == body.section
        )
        if row.workflow_status not in allowed_states and not info_reopened:
            raise HTTPException(
                422,
                f"The '{body.section}' section can only be updated while the system is in "
                f"{' or '.join(allowed_states)} state",
            )
        await _assert_can_edit_section(session, row, body.section, current_user)

        answers = dict(row.questionnaire_answers or {})
        if body.section == "technical":
            technical = dict(answers.get("technical") or {})
            technical.update(body.answers)
            answers["technical"] = technical
        else:
            answers.update(body.answers)
        row.questionnaire_answers = answers
        row.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(row)

    logger.info(
        "system.questionnaire_updated",
        extra={
            "system_id": system_id,
            "section": body.section,
            "keys": sorted(body.answers.keys()),
        },
    )
    return AISystemResponse.model_validate(row)


@router.post(
    "/systems/{system_id}/documents",
    response_model=AISystemResponse,
    dependencies=[Depends(require_permission(SYSTEMS_WRITE))],
)
async def upload_registration_document(
    system_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> AISystemResponse:
    """Attach a supporting document to a registered AI system (any registration mode).

    Stored in the ``registration-docs`` object store bucket; a metadata entry is appended to
    the system's ``registration_documents`` JSONB array."""
    current_user = request.headers.get("x-forwarded-preferred-username", "unknown")

    filename = os.path.basename(file.filename or "").strip()
    if not filename:
        raise HTTPException(422, "A filename is required")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in _ALLOWED_DOC_EXTENSIONS:
        raise HTTPException(
            422,
            f"Unsupported file type '{ext}'. Allowed: {sorted(_ALLOWED_DOC_EXTENSIONS)}",
        )

    content_length = request.headers.get("content-length")
    if (
        content_length
        and content_length.isdigit()
        and int(content_length) > MAX_DOC_SIZE
    ):
        raise HTTPException(413, "File exceeds the maximum allowed size (20 MB)")

    data = await file.read()
    if len(data) > MAX_DOC_SIZE:  # guard even if Content-Length was absent or spoofed
        raise HTTPException(413, "File exceeds the maximum allowed size (20 MB)")
    if not data:
        raise HTTPException(422, "The uploaded file is empty")

    async with SessionLocal() as session:
        result = await session.execute(
            select(AISystem).where(AISystem.id == system_id).with_for_update()
        )
        row = result.scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"System {system_id} not found")

        key = await object_store_client.upload_file(
            system_id, filename, data, file.content_type or "application/octet-stream"
        )

        try:
            docs = list(row.registration_documents or [])
            docs.append(
                RegistrationDocument(
                    filename=filename,
                    minio_key=key,
                    uploaded_at=datetime.now(UTC),
                ).model_dump(mode="json")
            )
            row.registration_documents = docs
            row.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(row)
        except Exception:
            await object_store_client.delete_file(key)
            raise

    logger.info(
        "system.document_uploaded",
        extra={
            "system_id": system_id,
            "file_name": filename,
            "by": current_user,
        },
    )
    return AISystemResponse.model_validate(row)


@router.get(
    "/systems/{system_id}/documents/{doc_index}/download-url",
    response_model=DownloadUrlResponse,
    dependencies=[Depends(require_permission(SYSTEMS_READ))],
)
async def get_document_download_url(
    system_id: str, doc_index: int
) -> DownloadUrlResponse:
    """Return a short-lived presigned GET URL for a registration document by array index."""
    async with SessionLocal() as session:
        result = await session.execute(select(AISystem).where(AISystem.id == system_id))
        row = result.scalar_one_or_none()
        if not row:
            raise HTTPException(404, f"System {system_id} not found")

        docs = row.registration_documents or []
        if doc_index < 0 or doc_index >= len(docs):
            raise HTTPException(
                404, f"Document {doc_index} not found for system {system_id}"
            )
        key = docs[doc_index]["minio_key"]

    url = await object_store_client.get_presigned_url(key)
    return DownloadUrlResponse(url=url)
