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
from datetime import datetime as Timestamp
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from kyc.api.dependencies import Database, require
from kyc.core.errors import error_response
from kyc.db.partner_models import Partner, PartnerEnvironment, PartnerFaceIdentity, PartnerFaceSession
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
    scenario: Scenario | None = Field(default=None, description="Sandbox only: return a labelled, simulated outcome. Omit for a real camera check.")
    claimed_name: str | None = Field(default=None, max_length=200, examples=["Sok Dara"],
                                     description="Optional name to compare with the matched record, separately from the face match.")


# --- Documented response shapes (the partner API's public contract) ---

class ChallengeStep(BaseModel):
    step: str = Field(description="LOOK_STRAIGHT, TURN_LEFT, TURN_RIGHT, LOOK_UP or LOOK_DOWN. Step 0 is always LOOK_STRAIGHT.")
    instruction: str


class MatchedIdentity(BaseModel):
    full_name_km: str | None = Field(description="Name in Khmer script, from the KYC record.")
    full_name_en: str | None = Field(description="Name in Latin script, from the KYC record.")
    kyc_reference: str = Field(description="The KYC record this enrollment is linked to.")
    kyc_status: str = Field(description="Always VERIFIED for a match.")
    synthetic: bool = Field(description="True for sandbox mock identities.")


class Announcement(BaseModel):
    text_en: str = Field(examples=["Welcome, Sok Dara."])
    text_km: str | None
    fallback_language: str = Field(description="Speak text_en in this language when no Khmer voice exists; none = stay silent.")
    khmer_preferred: bool


class RecognitionSession(BaseModel):
    id: UUID
    reference_id: str = Field(description="Verification reference shown to staff, e.g. FR-7KQ2M9XD4P.")
    environment: Environment
    source: str = Field(description="API, PORTAL or PLAYGROUND.")
    status: str = Field(description="CREATED → CAPTURED → COMPLETED, or EXPIRED.")
    result_status: ResultStatus | None = Field(description="Set when status is COMPLETED.")
    message: str | None = Field(description="A plain-language explanation of result_status.")
    reason_codes: list[str]
    challenge_steps: list[ChallengeStep] = Field(description="Frames for step i are uploaded with step index i.")
    quality: dict[str, Any] = Field(description="accepted, reason_codes and policy_version of the best frontal frame.")
    liveness: dict[str, Any] = Field(description="result, reason_codes and per-step completion.")
    check_mode: Literal["LIVENESS", "QUICK"] = Field("LIVENESS", description=(
        "LIVENESS: the person completed the head-movement check. QUICK: no movement was asked (greeting use only); "
        "a photo or phone screen of the person could pass, so never use a QUICK result for access, payment or attendance."))
    name_check: dict[str, Any] = Field(description="Only when claimed_name was sent: MATCH, POSSIBLE_MATCH, MISMATCH, NOT_COMPARABLE. Never proof of identity.")
    identity: MatchedIdentity | None = Field(description="Only for MATCHED and only when this key may see identity fields.")
    identity_withheld: bool = Field(description="True when a match exists but this key may not see who it is.")
    kyc_status: str | None
    announcement: Announcement | None = Field(description="Text for an on-device welcome message. Present only with identity.")
    provider: str
    simulated: bool = Field(description="True for sandbox scenarios.")
    scenario: str | None
    processing_ms: int
    error_code: str | None
    review_status: str = Field(description="NONE, or PENDING/CONFIRMED/REJECTED for MANUAL_REVIEW.")
    created_at: Timestamp
    captured_at: Timestamp | None
    completed_at: Timestamp | None
    expires_at: Timestamp


class PreviewResult(BaseModel):
    state: Literal["NO_FACE", "MULTIPLE_FACES", "POSITION_REQUIRED", "QUALITY_INSUFFICIENT", "FACE_DETECTED"]
    reason_codes: list[str]
    instructions: list[str] = Field(description="What to tell the person, e.g. MOVE_CLOSER, FIND_MORE_LIGHT.")
    face_box: list[float] | None = Field(description="[x, y, width, height] as fractions of the frame, when one face is found.")
    movement: "MovementPreview | None" = Field(default=None, description="Only when `step` was sent: whether this frame shows that movement.")


class MovementPreview(BaseModel):
    step: str = Field(description="The challenge step, e.g. TURN_LEFT or LOOK_UP.")
    state: Literal["DONE", "HOLDING", "KEEP_GOING", "WRONG_DIRECTION", "NOT_VISIBLE"] = Field(
        description="DONE: the movement is shown; keep this frame for capture. NOT_VISIBLE: the face could not be judged.")
    progress: float = Field(description="0 to 1, in quarter steps, for a progress indicator.")
    baseline_pose: list[float] | None = Field(default=None, description=(
        "The frontal head position measured from the baseline frames. Send it back as `baseline_pose` on the next "
        "frames of the challenge instead of the baseline frames themselves: smaller and faster uploads."))


PreviewResult.model_rebuild()


class HistoryItem(BaseModel):
    id: UUID
    reference_id: str
    environment: Environment
    source: str
    status: str
    result_status: ResultStatus | None
    reason_codes: list[str]
    provider: str
    simulated: bool
    scenario: str | None
    processing_ms: int
    error_code: str | None
    review_status: str
    created_at: Timestamp
    completed_at: Timestamp | None


class HistoryPage(BaseModel):
    items: list[HistoryItem]
    total: int
    page: int
    page_size: int
    pages: int


class Capabilities(BaseModel):
    environment: Environment
    available: bool
    reason_codes: list[str] = Field(description="Why recognition is unavailable, e.g. PRODUCTION_RECOGNITION_NOT_ENABLED.")
    provider: dict[str, str]
    liveness_required: bool
    liveness_moves: int
    session_timeout_seconds: int
    identity_fields: list[str] = Field(description="Identity fields this key will receive on MATCHED; empty when withheld.")
    voice: dict[str, Any]
    scenarios: list[dict[str, Any]] = Field(description="Sandbox only.")
    result_statuses: list[dict[str, str]]
    settings_version: int | None


class CodedError(BaseModel):
    detail: str
    reason_code: str


ERRORS = {
    403: {"model": CodedError, "description": "SERVICE_NOT_ENABLED (face recognition is not enabled for this environment), "
                                              "a missing recognition scope, or FACE_RECOGNITION_PERMISSION_DENIED (sandbox scenario)."},
    404: {"model": CodedError, "description": "SESSION_NOT_FOUND in this environment."},
    409: {"model": CodedError, "description": "SESSION_EXPIRED, SESSION_ALREADY_CAPTURED, CAPTURE_REQUIRED, SESSION_NOT_CAPTURING, "
                                              "SCENARIOS_SANDBOX_ONLY or PRODUCTION_RECOGNITION_NOT_ENABLED."},
    413: {"model": CodedError, "description": "FILE_TOO_LARGE: a frame is over the selfie size limit."},
    422: {"description": "Validation failed, or FRAME_COUNT_INVALID, FRAME_STEP_INVALID, or an unreadable image."},
    429: {"description": "Rate limit or quota reached; see Retry-After."},
    503: {"model": CodedError, "description": "FACE_RECOGNITION_DISABLED, PRODUCTION_RECOGNITION_NOT_READY, FACE_ENGINE_UNAVAILABLE "
                                              "or BIOMETRIC_KEYS_NOT_CONFIGURED. Retry later; also carries result TECHNICAL_ERROR."},
}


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
                   environment: Environment = "SANDBOX", step: Annotated[int | None, Form()] = None,
                   baseline: Annotated[list[UploadFile] | None, File()] = None,
                   baseline_pose: Annotated[str | None, Form(max_length=200)] = None):
    caller = fr.portal_caller(portal, environment)
    return _preview(caller, session_id, frame, step, baseline, baseline_pose)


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


@portal_router.get("/sessions/{session_id}/greeting")
@coded
def portal_greeting(session_id: UUID, portal: PartnerPortal, environment: Environment = "SANDBOX"):
    caller = fr.portal_caller(portal, environment)
    audio = fr.greeting(caller, session_id)
    return Response(audio, media_type=caller.state.speech.media_type, headers={"Cache-Control": "no-store"})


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


@api_router.get("/partner-capabilities", summary="Face recognition capabilities for this environment",
                response_model=Capabilities, responses={403: ERRORS[403]})
@coded
def api_capabilities(request: Request, tenant: RecognitionReader, db: Database):
    """Whether recognition is available here, the liveness challenge, identity fields you may see and sandbox scenarios."""
    return fr.capabilities(fr.api_caller(db, request, tenant))


@api_router.post("/sessions", status_code=201, summary="Start a face recognition session", response_model=RecognitionSession,
                 responses={key: ERRORS[key] for key in (403, 409, 429, 503)})
@coded
def api_start(body: SessionStart, request: Request, tenant: RecognitionWriter, db: Database):
    """Returns the session and its random liveness challenge. In the sandbox, `scenario` returns a labelled simulated outcome."""
    return fr.create_session(fr.api_caller(db, request, tenant), body.scenario, body.claimed_name)


@api_router.post("/sessions/{session_id}/preview", summary="Positioning feedback for one camera frame (not stored, not counted)",
                 response_model=PreviewResult, responses={key: ERRORS[key] for key in (404, 409, 413, 422, 503)})
@coded
def api_preview(session_id: UUID, request: Request, tenant: RecognitionWriter, db: Database,
                frame: Annotated[UploadFile, File(description="One JPEG or PNG camera frame.")],
                step: Annotated[int | None, Form(description="Optional: a movement step index of the challenge (1 or more).")] = None,
                baseline: Annotated[list[UploadFile] | None, File(description="With step: the step 0 frames you will upload.")] = None,
                baseline_pose: Annotated[str | None, Form(max_length=200, description=(
                    "With step, instead of `baseline`: the `movement.baseline_pose` an earlier answer returned, as JSON."))] = None):
    """Optional. Call about twice a second while the person positions themselves, and start the challenge
    after FACE_DETECTED. During a movement step, send `step` and the step 0 `baseline` frames too, and keep
    the frames whose `movement.state` is DONE (two in a row) for capture. Frames are checked in memory and discarded."""
    caller = fr.api_caller(db, request, tenant)
    return _preview(caller, session_id, frame, step, baseline, baseline_pose)


def _preview(caller, session_id: UUID, frame: UploadFile, step: int | None, baseline: list[UploadFile] | None,
             baseline_pose: str | None = None):
    limit = caller.state.settings.max_selfie_bytes
    if baseline and len(baseline) > 3:
        raise fr.Refusal(422, "FRAME_COUNT_INVALID", "Send at most 3 baseline frames.")
    data = _frames([frame], None, limit)[0][1]
    frontal = [item for _, item in _frames(baseline, None, limit)] if baseline else None
    return fr.preview(caller, session_id, data, step, frontal, baseline_pose)


@api_router.post("/sessions/{session_id}/capture", summary="Upload the challenge frames: quality and liveness checks",
                 response_model=RecognitionSession, responses={key: ERRORS[key] for key in (404, 409, 413, 422, 503)})
@coded
def api_capture(session_id: UUID, request: Request, tenant: RecognitionWriter, db: Database,
                frames: Annotated[list[UploadFile], File(description="4 to 12 raw, unmirrored JPEG/PNG frames: repeat the field once per frame.")],
                steps: Annotated[str, Form(max_length=64, examples=["0,0,0,1,1,1,2,2,2"],
                                           description="One challenge step index per frame, in the same order as the frames.")]):
    """Send at least 2 frames per challenge step (3 recommended), taken while the person follows each instruction.
    If quality or liveness fails, the session completes here with POOR_QUALITY or LIVENESS_FAILED;
    otherwise status is CAPTURED and you call /verify. Frames are processed in memory and discarded."""
    caller = fr.api_caller(db, request, tenant)
    return fr.capture(caller, session_id, _frames(frames, steps, caller.state.settings.max_selfie_bytes))


@api_router.post("/sessions/{session_id}/verify", summary="Search authorized KYC identities and return the result",
                 response_model=RecognitionSession, responses={key: ERRORS[key] for key in (404, 409, 503)})
@coded
def api_verify(session_id: UUID, request: Request, tenant: RecognitionWriter, db: Database):
    """Results: MATCHED, NO_MATCH, AMBIGUOUS, LIVENESS_FAILED, POOR_QUALITY, MANUAL_REVIEW or TECHNICAL_ERROR.
    Identity fields appear only for MATCHED and only when this key may see them. Calling it again returns the same result."""
    return fr.verify(fr.api_caller(db, request, tenant), session_id)


@api_router.get("/sessions/{session_id}", summary="Read a face recognition session", response_model=RecognitionSession,
                responses={404: ERRORS[404]})
@coded
def api_read(session_id: UUID, request: Request, tenant: RecognitionReader, db: Database):
    return fr.read_session(fr.api_caller(db, request, tenant), session_id)


@api_router.get("/history", summary="Previous face recognition sessions in this environment", response_model=HistoryPage)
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
            "liveness_calibrated": admin.request.app.state.liveness_policy.calibrated,
            "partners": [{"id": item.id, "company_name": item.company_name} for item in admin.db.scalars(
                sa.select(Partner).where(Partner.status.in_(("ACTIVE", "SUSPENDED"))).order_by(Partner.company_name).limit(500))]}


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
