"""Face recognition routes: partner portal (`/api/partner/face-recognition`), superadmin
(`/api/admin/face-recognition`) and the partner API (`/v1/face-recognition`).

The partner API uses the existing API keys, scopes (`recognition:write`, `recognition:read`),
rate limits, quotas (service FACE_RECOGNITION) and request logs. `/v1/face-recognition/capabilities`
already belongs to the person/kiosk credential API, so the partner variant is `partner-capabilities`.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import wraps
import math
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from kyc.api.dependencies import Database, require
from kyc.core.errors import error_response
from kyc.db.partner_models import PartnerEnvironment, PartnerFaceIdentity, PartnerFaceSession
from kyc.partners import face_recognition as fr
from kyc.partners.auth import PartnerPortal, Superadmin
from kyc.partners.service import audit, aware, environment_or_404

Environment = Literal["SANDBOX", "PRODUCTION"]
Scenario = Literal[tuple(fr.SCENARIOS)]  # type: ignore[valid-type]
ResultStatus = Literal[fr.RESULTS]  # type: ignore[valid-type]
Page = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def coded(function):
    """Coded refusals become `{detail, reason_code}` responses (5xx adds result TECHNICAL_ERROR)."""
    @wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except fr.Refusal as refusal:
            return error_response(refusal.status, refusal.code, refusal.detail, **refusal.extra)
    return wrapper


class SessionStart(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    scenario: Scenario | None = Field(default=None, description="Sandbox only: return a labelled, simulated outcome.")
    claimed_name: str | None = Field(default=None, max_length=200,
                                     description="Optional name to compare with the matched record, separately from the face match.")


class PortalSessionStart(SessionStart):
    environment: Environment = "SANDBOX"


def _frames(files: list[UploadFile], steps: str | None, limit: int) -> list[tuple[int, bytes]]:
    if len(files) > fr.MAX_FRAMES:
        raise fr.Refusal(422, "FRAME_COUNT_INVALID", f"Send at most {fr.MAX_FRAMES} frames.")
    indexes = [0] * len(files) if not steps else [part.strip() for part in steps.split(",")]
    if len(indexes) != len(files) or not all(str(value).isdigit() for value in indexes):
        raise fr.Refusal(422, "FRAME_STEP_INVALID", "steps must list one challenge step index per frame, e.g. 0,0,1,1,2,2.")
    frames = []
    for index, upload in zip(indexes, files):
        data = upload.file.read(limit + 1)
        if len(data) > limit:
            raise fr.Refusal(413, "FILE_TOO_LARGE", "A frame is over the size limit.")
        frames.append((int(index), data))
    return frames


# --- Partner portal ---

portal_router = APIRouter(prefix="/api/partner/face-recognition", tags=["partner portal"])


@portal_router.get("/capabilities")
@coded
def portal_capabilities(portal: PartnerPortal, environment: Environment = "SANDBOX"):
    return fr.capabilities(fr.portal_caller(portal, environment))


@portal_router.post("/sessions", status_code=201)
@coded
def portal_start(body: PortalSessionStart, portal: PartnerPortal):
    return fr.create_session(fr.portal_caller(portal, body.environment), body.scenario, body.claimed_name)


@portal_router.post("/sessions/{session_id}/preview")
@coded
def portal_preview(session_id: UUID, portal: PartnerPortal, frame: Annotated[UploadFile, File()],
                   environment: Environment = "SANDBOX"):
    caller = fr.portal_caller(portal, environment)
    return fr.preview(caller, session_id, _frames([frame], None, caller.state.settings.max_selfie_bytes)[0][1])


@portal_router.post("/sessions/{session_id}/capture")
@coded
def portal_capture(session_id: UUID, portal: PartnerPortal, frames: Annotated[list[UploadFile], File()],
                   steps: Annotated[str, Form(max_length=64)], environment: Environment = "SANDBOX"):
    caller = fr.portal_caller(portal, environment)
    return fr.capture(caller, session_id, _frames(frames, steps, caller.state.settings.max_selfie_bytes))


@portal_router.post("/sessions/{session_id}/verify")
@coded
def portal_verify(session_id: UUID, portal: PartnerPortal, environment: Environment = "SANDBOX"):
    return fr.verify(fr.portal_caller(portal, environment), session_id)


@portal_router.get("/sessions/{session_id}")
@coded
def portal_read(session_id: UUID, portal: PartnerPortal, environment: Environment = "SANDBOX"):
    return fr.read_session(fr.portal_caller(portal, environment), session_id)


@portal_router.get("/history")
@coded
def portal_history(portal: PartnerPortal, environment: Environment = "SANDBOX", result_status: ResultStatus | None = None,
                   search: Annotated[str | None, Query(max_length=24)] = None, page: Page = 1, page_size: PageSize = 25):
    """Previous recognition sessions; part of the verification history (needs verifications:read or face_recognition:run)."""
    if "verifications:read" not in portal.actor.permissions and "face_recognition:run" not in portal.actor.permissions:
        portal.require("face_recognition:run")
    portal.require_active()
    env = environment_or_404(portal.db, portal.actor.partner_id, environment)
    caller = fr.Caller(portal.db, portal.request, portal.actor.partner_id, environment, env.organization_id, "PARTNER_USER",
                       portal.actor.actor_id, "PORTAL", False)
    return fr.history(caller, result_status, search, page, page_size)


@portal_router.get("/identities")
def portal_identities(portal: PartnerPortal):
    return {"items": fr.list_identities(portal), "notice_version": fr.NOTICE_VERSION, "consent_purpose": fr.CONSENT_PURPOSE}


@portal_router.post("/identities", status_code=201)
def portal_create_identity(body: fr.MockIdentityIn, portal: PartnerPortal):
    return fr.save_identity(portal, body)


@portal_router.put("/identities/{identity_id}")
def portal_update_identity(identity_id: UUID, body: fr.MockIdentityIn, portal: PartnerPortal):
    return fr.save_identity(portal, body, identity_id)


@portal_router.post("/identities/seed")
def portal_seed(portal: PartnerPortal):
    """Adds three fictional sandbox people (one with KYC still pending)."""
    return {"items": fr.seed(portal)}


@portal_router.post("/identities/{identity_id}/enroll")
@coded
def portal_enroll(identity_id: UUID, portal: PartnerPortal, frames: Annotated[list[UploadFile], File()],
                  consent: Annotated[bool, Form()], notice_version: Annotated[str, Form(max_length=80)]):
    files = _frames(frames, None, portal.request.app.state.settings.max_selfie_bytes)
    return fr.enroll(portal, identity_id, [data for _, data in files], consent, notice_version)


class Revocation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(default="CONSENT_WITHDRAWN", min_length=3, max_length=300)


@portal_router.post("/identities/{identity_id}/revoke")
def portal_revoke(identity_id: UUID, body: Revocation, portal: PartnerPortal):
    return fr.revoke(portal, identity_id, body.reason)


@portal_router.post("/identities/{identity_id}/deletion-request")
def portal_request_deletion(identity_id: UUID, portal: PartnerPortal):
    return fr.request_deletion(portal, identity_id)


# --- Partner API (/v1) ---

api_router = APIRouter(prefix="/v1/face-recognition", tags=["face recognition"])
RecognitionWriter = require("recognition:write")
RecognitionReader = require("recognition:read", "recognition:write")


@api_router.get("/partner-capabilities", summary="Face recognition capabilities for this environment")
@coded
def api_capabilities(request: Request, tenant: RecognitionReader, db: Database):
    """Whether recognition is available here, the liveness challenge, identity fields you may see and sandbox scenarios."""
    return fr.capabilities(fr.api_caller(db, request, tenant))


@api_router.post("/sessions", status_code=201, summary="Start a face recognition session")
@coded
def api_start(body: SessionStart, request: Request, tenant: RecognitionWriter, db: Database):
    """Returns the session and its random liveness challenge. In the sandbox, `scenario` returns a labelled simulated outcome."""
    return fr.create_session(fr.api_caller(db, request, tenant), body.scenario, body.claimed_name)


@api_router.post("/sessions/{session_id}/preview", summary="Positioning feedback for one camera frame (not stored, not counted)")
@coded
def api_preview(session_id: UUID, request: Request, tenant: RecognitionWriter, db: Database,
                frame: Annotated[UploadFile, File()]):
    caller = fr.api_caller(db, request, tenant)
    return fr.preview(caller, session_id, _frames([frame], None, caller.state.settings.max_selfie_bytes)[0][1])


@api_router.post("/sessions/{session_id}/capture", summary="Upload the challenge frames: quality and liveness checks")
@coded
def api_capture(session_id: UUID, request: Request, tenant: RecognitionWriter, db: Database,
                frames: Annotated[list[UploadFile], File()], steps: Annotated[str, Form(max_length=64)]):
    """Raw, unmirrored JPEG/PNG frames; `steps` gives each frame's challenge step index (e.g. 0,0,0,1,1,1,2,2,2).
    Frames are processed in memory and discarded."""
    caller = fr.api_caller(db, request, tenant)
    return fr.capture(caller, session_id, _frames(frames, steps, caller.state.settings.max_selfie_bytes))


@api_router.post("/sessions/{session_id}/verify", summary="Search authorized KYC identities and return the result")
@coded
def api_verify(session_id: UUID, request: Request, tenant: RecognitionWriter, db: Database):
    """Results: MATCHED, NO_MATCH, AMBIGUOUS, LIVENESS_FAILED, POOR_QUALITY, MANUAL_REVIEW or TECHNICAL_ERROR.
    Identity fields appear only for MATCHED and only when this key may see them."""
    return fr.verify(fr.api_caller(db, request, tenant), session_id)


@api_router.get("/sessions/{session_id}", summary="Read a face recognition session")
@coded
def api_read(session_id: UUID, request: Request, tenant: RecognitionReader, db: Database):
    return fr.read_session(fr.api_caller(db, request, tenant), session_id)


@api_router.get("/history", summary="Previous face recognition sessions in this environment")
@coded
def api_history(request: Request, tenant: RecognitionReader, db: Database, result_status: ResultStatus | None = None,
                search: Annotated[str | None, Query(max_length=24)] = None, page: Page = 1, page_size: PageSize = 25):
    return fr.history(fr.api_caller(db, request, tenant), result_status, search, page, page_size)


# --- Superadmin ---

admin_router = APIRouter(prefix="/api/admin/face-recognition", tags=["partner administration"])


def _since(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _paged(items: list, page: int, page_size: int, **extra) -> dict:
    start = (page - 1) * page_size
    return {"items": items[start:start + page_size], "total": len(items), "page": page, "page_size": page_size,
            "pages": max(math.ceil(len(items) / page_size), 1), **extra}


@admin_router.get("/overview")
def admin_overview(admin: Superadmin, environment: Environment | None = None,
                   days: Annotated[int, Query(ge=1, le=365)] = 30):
    db = admin.db
    query = sa.select(PartnerFaceSession.result_status, PartnerFaceSession.status, PartnerFaceSession.environment).where(
        PartnerFaceSession.created_at >= _since(days))
    if environment:
        query = query.where(PartnerFaceSession.environment == environment)
    results, requests = Counter(), 0
    for result, status, _ in db.execute(query):
        requests += 1
        results[result or status] += 1
    queue = db.scalar(sa.select(sa.func.count()).select_from(PartnerFaceSession).where(PartnerFaceSession.review_status == "PENDING"))
    sandbox = db.scalar(sa.select(sa.func.count()).select_from(PartnerFaceIdentity).where(
        PartnerFaceIdentity.enrollment_status == "ENROLLED")) if environment != "PRODUCTION" else 0
    production = 0
    if environment != "SANDBOX":
        production = sum(1 for item in fr.production_enrollments(admin.request.app.state, [
            (row.partner_id, row.organization_id) for row in fr.production_environments(db)]) if item["enrollment_status"] == "ACTIVE")
    decided = sum(results[key] for key in fr.RESULTS)
    values, version = fr._read_settings(db)
    readiness = fr.production_readiness(admin.request.app.state)
    by_day = Counter()
    for created, result in db.execute(sa.select(PartnerFaceSession.created_at, PartnerFaceSession.result_status).where(
            PartnerFaceSession.created_at >= _since(min(days, 30)))):
        by_day[(aware(created).date().isoformat(), result or "IN_PROGRESS")] += 1
    return {"window_days": days, "environment": environment,
            "totals": {"enrolled_identities": sandbox + production, "enrolled_sandbox": sandbox, "enrolled_production": production,
                       "requests": requests, "matched": results["MATCHED"], "no_match": results["NO_MATCH"],
                       "ambiguous": results["AMBIGUOUS"], "liveness_failed": results["LIVENESS_FAILED"],
                       "poor_quality": results["POOR_QUALITY"], "manual_review": results["MANUAL_REVIEW"],
                       "technical_error": results["TECHNICAL_ERROR"], "review_queue": queue,
                       "success_rate": round(results["MATCHED"] / decided, 4) if decided else None},
            "daily": [{"day": day, "result": result, "count": count} for (day, result), count in sorted(by_day.items())],
            "settings": {"enabled": values.enabled, "production_enabled": values.production_enabled, "version": version.version_number if version else None},
            "production_readiness": readiness}


@admin_router.get("/enrollments")
def admin_enrollments(admin: Superadmin, environment: Environment | None = None,
                      search: Annotated[str | None, Query(max_length=64)] = None,
                      status: Annotated[str | None, Query(max_length=24)] = None, page: Page = 1, page_size: PageSize = 50):
    db = admin.db
    names = fr.partner_names(db)
    items = []
    if environment != "PRODUCTION":
        query = sa.select(PartnerFaceIdentity)
        if search:
            query = query.where(sa.func.lower(PartnerFaceIdentity.kyc_reference).like(f"%{search.strip().lower()}%"))
        for row in db.scalars(query.order_by(PartnerFaceIdentity.updated_at.desc()).limit(2000)):
            view = fr.identity_view(row)
            # Superadmins see enrollment metadata, never names or templates of partner test data.
            items.append({key: view[key] for key in ("id", "kyc_reference", "kyc_status", "enrollment_status", "has_template",
                                                     "consent", "enrolled_at", "enrollment_expires_at", "revoked_at",
                                                     "revocation_reason", "deletion_requested_at", "deleted_at", "synthetic")}
                         | {"environment": "SANDBOX", "partner": {"id": row.partner_id, "company_name": names.get(row.partner_id)},
                            "updated_at": aware(row.updated_at)})
    if environment != "SANDBOX":
        for item in fr.production_enrollments(admin.request.app.state, [
                (row.partner_id, row.organization_id) for row in fr.production_environments(db)]):
            if search and search.strip().lower() not in item["kyc_reference"].lower():
                continue
            owner = item.pop("partner_id")
            items.append(item | {"partner": {"id": owner, "company_name": names.get(owner)}})
    if status:
        items = [item for item in items if item["enrollment_status"] == status]
    summary = Counter(item["enrollment_status"] for item in items)
    return _paged(items, page, page_size, counts=dict(summary))


class AdminRevocation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    environment: Environment
    partner_id: UUID
    reason: str = Field(min_length=5, max_length=300)


@admin_router.post("/enrollments/{enrollment_id}/revoke")
def admin_revoke(enrollment_id: UUID, body: AdminRevocation, admin: Superadmin):
    db = admin.db
    if body.environment == "SANDBOX":
        row = db.scalar(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == body.partner_id,
                                                             PartnerFaceIdentity.id == enrollment_id).with_for_update())
        if row is None:
            raise HTTPException(404, detail="Enrollment not found.")
        fr.revoke_mock(db, row, admin.actor.actor_id, body.reason)
    else:
        env = db.scalar(sa.select(PartnerEnvironment).where(PartnerEnvironment.partner_id == body.partner_id,
                                                            PartnerEnvironment.environment == "PRODUCTION"))
        if env is None or not fr.revoke_production(admin.request.app.state, env.organization_id, enrollment_id):
            raise HTTPException(404, detail="Enrollment not found.")
    audit(db, body.partner_id, "PLATFORM_ADMIN", admin.actor.actor_id, "FACE_ENROLLMENT_REVOKED_BY_ADMIN", request=admin.request,
          environment=body.environment, target_type="face_enrollment", target_id=enrollment_id, reason=body.reason)
    return {"revoked": True}


class DeletionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    partner_id: UUID


@admin_router.post("/enrollments/{enrollment_id}/complete-deletion")
def admin_complete_deletion(enrollment_id: UUID, body: DeletionDecision, admin: Superadmin):
    """Erase a sandbox identity's names and template, keeping a biometric-free tombstone for audit."""
    db = admin.db
    row = db.scalar(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == body.partner_id,
                                                         PartnerFaceIdentity.id == enrollment_id).with_for_update())
    if row is None:
        raise HTTPException(404, detail="Enrollment not found.")
    if row.enrollment_status != "DELETION_REQUESTED":
        raise HTTPException(409, detail="Only identities with a deletion request can be deleted here.")
    fr.complete_deletion(db, row, admin.actor.actor_id)
    audit(db, body.partner_id, "PLATFORM_ADMIN", admin.actor.actor_id, "FACE_DELETION_COMPLETED", request=admin.request,
          environment="SANDBOX", target_type="face_enrollment", target_id=enrollment_id)
    return {"deleted": True}


@admin_router.get("/settings")
def admin_settings(admin: Superadmin):
    from kyc.db.partner_models import PlatformSettingVersion
    values, row = fr._read_settings(admin.db)
    versions = admin.db.scalars(sa.select(PlatformSettingVersion).where(PlatformSettingVersion.section == fr.SECTION)
                                .order_by(PlatformSettingVersion.version_number.desc()).limit(20)).all()
    return {"settings": values.model_dump(), "version": row.version_number if row else None,
            "defaults": fr.RecognitionSettings().model_dump(),
            "providers": [{"id": key, **value} for key, value in fr.PROVIDERS.items()],
            "history": [{"version": item.version_number, "active": item.active, "reason": item.reason, "updated_by": item.updated_by,
                         "effective_at": aware(item.effective_at)} for item in versions],
            "production_readiness": fr.production_readiness(admin.request.app.state),
            "liveness_calibrated": admin.request.app.state.liveness_policy.calibrated}


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: fr.RecognitionSettings
    reason: str = Field(min_length=5, max_length=500)


@admin_router.put("/settings")
def admin_save_settings(body: SettingsUpdate, admin: Superadmin):
    before, _ = fr._read_settings(admin.db)
    saved = fr.save_settings(admin.db, body.settings, body.reason, admin.actor.actor_id)
    changed = sorted(key for key, value in body.settings.model_dump().items() if before.model_dump().get(key) != value)
    audit(admin.db, None, "PLATFORM_ADMIN", admin.actor.actor_id, "FACE_RECOGNITION_SETTINGS_CHANGED", request=admin.request,
          target_type="platform_setting", target_id=f"{fr.SECTION}:v{saved['version']}", changed=changed, reason=body.reason)
    return saved


def _log_view(row: PartnerFaceSession, names: dict) -> dict:
    return {"id": row.id, "request_id": row.reference_id, "partner": {"id": row.partner_id, "company_name": names.get(row.partner_id)},
            "environment": row.environment, "source": row.source, "timestamp": aware(row.created_at), "status": row.status,
            "result_status": row.result_status, "reason_codes": list(row.reason_codes or []), "provider": row.provider,
            "processing_ms": row.processing_ms, "error_code": row.error_code, "audit_reference": row.audit_reference,
            "simulated": row.simulated, "scenario": row.scenario, "review_status": row.review_status,
            "match": row.match or {}, "liveness": {key: (row.liveness or {}).get(key) for key in ("result", "reason_codes", "calibrated")},
            "settings_version": row.settings_version, "reviewed_by": row.reviewed_by, "reviewed_at": aware(row.reviewed_at),
            "review_note": row.review_note}


@admin_router.get("/logs")
def admin_logs(admin: Superadmin, environment: Environment | None = None, partner_id: UUID | None = None,
               result_status: ResultStatus | None = None, search: Annotated[str | None, Query(max_length=24)] = None,
               days: Annotated[int, Query(ge=1, le=365)] = 30, page: Page = 1, page_size: PageSize = 50):
    """Request metadata only: never images, templates or names."""
    query = sa.select(PartnerFaceSession).where(PartnerFaceSession.created_at >= _since(days))
    if environment:
        query = query.where(PartnerFaceSession.environment == environment)
    if partner_id:
        query = query.where(PartnerFaceSession.partner_id == partner_id)
    if result_status:
        query = query.where(PartnerFaceSession.result_status == result_status)
    if search:
        query = query.where(PartnerFaceSession.reference_id == search.strip().upper())
    total = admin.db.scalar(sa.select(sa.func.count()).select_from(query.subquery()))
    rows = admin.db.scalars(query.order_by(PartnerFaceSession.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    names = fr.partner_names(admin.db)
    return {"items": [_log_view(row, names) for row in rows], "total": total, "page": page, "page_size": page_size,
            "pages": max(math.ceil(total / page_size), 1)}


@admin_router.get("/review-queue")
def admin_review_queue(admin: Superadmin, status: Literal["PENDING", "CONFIRMED", "REJECTED"] = "PENDING",
                       page: Page = 1, page_size: PageSize = 50):
    query = sa.select(PartnerFaceSession).where(PartnerFaceSession.review_status == status)
    total = admin.db.scalar(sa.select(sa.func.count()).select_from(query.subquery()))
    rows = admin.db.scalars(query.order_by(PartnerFaceSession.created_at).offset((page - 1) * page_size).limit(page_size))
    names = fr.partner_names(admin.db)
    return {"items": [_log_view(row, names) for row in rows], "total": total, "page": page, "page_size": page_size,
            "pages": max(math.ceil(total / page_size), 1)}


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["CONFIRMED", "REJECTED"]
    note: str = Field(min_length=5, max_length=500)


@admin_router.post("/sessions/{session_id}/review")
def admin_review(session_id: UUID, body: ReviewDecision, admin: Superadmin):
    """Records the reviewer's conclusion. It never turns the request into an automatic identification."""
    row = admin.db.scalar(sa.select(PartnerFaceSession).where(PartnerFaceSession.id == session_id).with_for_update())
    if row is None:
        raise HTTPException(404, detail="Recognition request not found.")
    if row.review_status != "PENDING":
        raise HTTPException(409, detail="This request is not waiting for review.")
    row.review_status, row.review_note = body.decision, body.note
    row.reviewed_by, row.reviewed_at = admin.actor.actor_id, datetime.now(timezone.utc)
    audit(admin.db, row.partner_id, "PLATFORM_ADMIN", admin.actor.actor_id, "FACE_RECOGNITION_REVIEWED", request=admin.request,
          environment=row.environment, target_type="face_recognition_session", target_id=row.id, decision=body.decision)
    return _log_view(row, fr.partner_names(admin.db))


@admin_router.post("/maintenance/purge")
def admin_purge(admin: Superadmin):
    """Apply the retention policy now (also safe to schedule)."""
    values, _ = fr._read_settings(admin.db)
    result = fr.purge(admin.db, values)
    audit(admin.db, None, "PLATFORM_ADMIN", admin.actor.actor_id, "FACE_RECOGNITION_RETENTION_APPLIED", request=admin.request,
          **result)
    return result
