"""Face recognition and identity lookup for partners (portal camera and partner API).

The flow reuses the platform's existing engines; nothing here invents a biometric result:

1. A session is created in one partner environment with a random, single-use head-movement
   challenge (`kyc.liveness.challenge`).
2. Capture: the camera frames are decoded with the shared safe decoder, checked with the
   existing face usability gate (`assess_face_quality`, thresholds from the superadmin
   settings) and the existing active liveness engine (`kyc.liveness.active.assess`). The best
   frontal frame becomes the probe template (YuNet + SFace). Frames are discarded after the
   request; only the probe template is kept, sealed with the biometric keyring, until verify.
3. Verify: a bounded exact 1:N comparison against *authorized* enrollments only, then a
   decision with a minimum score and a competing-candidate margin. A nearest neighbour is
   never a match by itself; uncertainty becomes AMBIGUOUS or MANUAL_REVIEW, never MATCHED.

Sandbox searches only the partner's mock identities (`partner_face_identities`): it can never
reach production biometric records. Production searches the existing optional face-identity
enrollments (consented, linked to a VERIFIED KYC session) through `FaceIdentityService`, and
stays closed until that service's own release gate reports ready *and* a superadmin enables it.

Sandbox scenarios return labelled, simulated outcomes for integration testing.
Raw images, templates and scores never appear in logs, API responses or the audit trail.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import secrets
import time
from uuid import UUID

from cryptography.exceptions import InvalidTag
import hashlib

from fastapi import HTTPException, Request
import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator
import sqlalchemy as sa
from sqlalchemy.orm import Session, undefer

from kyc.biometrics.embeddings import deserialize_embedding, serialize_embedding
from kyc.biometrics.quality import UNVERIFIED_REASONS, FaceQualityPolicy, assess_face_quality
from kyc.biometrics.types import FaceEngineUnavailable, InvalidFaceEmbedding
from kyc.db.models import Organization
from kyc.db.partner_models import (Partner, PartnerApiLog, PartnerEnvironment, PartnerFaceIdentity, PartnerFaceSession,
                                   PartnerQuota, PlatformSettingVersion)
from kyc.domain.enums import CheckResult
from kyc.engines.capture_quality import CaptureRejected, decode_capture
from kyc.liveness import challenge as liveness_challenge
from kyc.liveness.active import assess as assess_liveness, guide as guide_movement, movement_visibility
from kyc.liveness.geometry import median_pose, pose
from kyc.partners import khmer_names, speech
from kyc.partners.context import clear_platform, enter_environment, set_partner, set_platform
from kyc.partners.service import audit, aware, environment_or_404

SECTION = "face_recognition"
RESULTS = ("MATCHED", "NO_MATCH", "AMBIGUOUS", "LIVENESS_FAILED", "POOR_QUALITY", "MANUAL_REVIEW", "TECHNICAL_ERROR")
MESSAGES = {
    "MATCHED": "An authorized, verified identity matched this face.",
    "NO_MATCH": "No enrolled identity matches this face.",
    "AMBIGUOUS": "More than one identity is close, or confidence is too low. No one was identified.",
    "LIVENESS_FAILED": "The liveness check failed: this may be a photo, video or other presentation attack.",
    "POOR_QUALITY": "The image is too blurry, dark or badly framed to use. Try again.",
    "MANUAL_REVIEW": "A person must review this result. No one was identified automatically.",
    "TECHNICAL_ERROR": "The recognition service could not complete this request. Try again.",
}
PROVIDERS = {
    "opencv-sface": {"label": "On-premise OpenCV (YuNet detector + SFace recogniser)",
                     "description": "Runs on this platform's servers. Images never leave the platform."},
}
SCENARIOS = {
    "ENROLLED_MATCH": ("Existing enrolled identity", "MATCHED", ["SIMULATED_MATCH"]),
    "NOT_ENROLLED": ("Identity not enrolled", "NO_MATCH", ["IDENTITY_NOT_ENROLLED"]),
    "NOT_FOUND": ("Identity not found", "NO_MATCH", ["NO_KYC_RECORD_FOUND"]),
    "POOR_QUALITY": ("Poor-quality image", "POOR_QUALITY", ["FACE_TOO_DARK", "FACE_BLURRY"]),
    "LIVENESS_FAILURE": ("Liveness failure", "LIVENESS_FAILED", ["POSSIBLE_PRESENTATION_ATTACK"]),
    "MULTIPLE_MATCHES": ("Multiple possible matches", "AMBIGUOUS", ["MULTIPLE_POSSIBLE_MATCHES"]),
    "REVOKED_ENROLLMENT": ("Revoked biometric enrollment", "NO_MATCH", ["ENROLLMENT_REVOKED"]),
    "KYC_NOT_VERIFIED": ("KYC profile not verified", "MANUAL_REVIEW", ["KYC_NOT_VERIFIED"]),
    "API_TIMEOUT": ("API timeout", "TECHNICAL_ERROR", ["PROVIDER_TIMEOUT"]),
    "INSUFFICIENT_PERMISSIONS": ("Insufficient partner permissions", None, ["FACE_RECOGNITION_PERMISSION_DENIED"]),
}
SAMPLE_IDENTITIES = (
    ("SBX-KYC-0001", "សុខ ដារា", "Sok Dara", ["SOK DARA", "Dara Sok"], "VERIFIED"),
    ("SBX-KYC-0002", "ចាន់ ស្រីមុំ", "Chan Sreymom", ["CHAN SREY MOM", "Chan Srey Mom"], "VERIFIED"),
    ("SBX-KYC-0003", "កែវ វិបុល", "Keo Vibol", ["KEO VIBOL", "Kaev Vibol"], "PENDING"),
)
NOTICE_VERSION = "sandbox-face-recognition-2026-12"
CONSENT_PURPOSE = "FACE_RECOGNITION_IDENTITY_LOOKUP"
QUALITY_REASONS = {"FACE_NOT_DETECTED", "MULTIPLE_FACES", "FACE_TOO_SMALL", "FACE_TOO_FAR", "FACE_TOO_CLOSE", "FACE_OFF_CENTER",
                   "FACE_CROPPED", "FACE_OUTSIDE_IMAGE", "FACE_TOO_DARK", "FACE_OVEREXPOSED", "FACE_BLURRY",
                   "FACE_POSE_UNACCEPTABLE", "FACE_LANDMARKS_UNRELIABLE", "NO_FACE_IN_FRAME", "LANDMARKS_UNUSABLE",
                   "BASELINE_QUALITY_UNUSABLE", "BASELINE_NOT_CAPTURED"}
POSITION_REASONS = {"FACE_TOO_SMALL", "FACE_TOO_FAR", "FACE_TOO_CLOSE", "FACE_OFF_CENTER", "FACE_CROPPED", "FACE_OUTSIDE_IMAGE",
                    "FACE_POSE_UNACCEPTABLE"}
MAX_FRAMES = 12
MAX_PIXELS = 12_000_000
MAX_SANDBOX_IDENTITIES = 200


def now() -> datetime:
    return datetime.now(timezone.utc)


# --- Settings (versioned in platform_setting_versions, section "face_recognition") ---

class RecognitionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    production_enabled: bool = False
    approved_providers: list[str] = Field(default_factory=lambda: ["opencv-sface"], min_length=1, max_length=5)
    active_provider: str = "opencv-sface"
    match_threshold: float = Field(default=0.45, gt=0, lt=1)
    review_threshold: float = Field(default=0.363, gt=0, lt=1)
    ambiguity_margin: float = Field(default=0.06, gt=0, lt=0.5)
    liveness_required: bool = True
    liveness_moves: int = Field(default=2, ge=1, le=3)
    accept_uncalibrated_liveness_sandbox: bool = True
    accept_uncalibrated_liveness_production: bool = False
    min_face_pixels: int = Field(default=120, ge=48, le=600)
    min_brightness: float = Field(default=45, ge=0, le=200)
    max_brightness: float = Field(default=225, ge=60, le=255)
    min_sharpness: float = Field(default=25, ge=0, le=500)
    session_timeout_seconds: int = Field(default=300, ge=60, le=1800)
    session_retention_days: int = Field(default=90, ge=1, le=730)
    sandbox_enrollment_days: int = Field(default=365, ge=1, le=1095)
    manual_review_on_uncertain: bool = True
    manual_review_on_uncalibrated_liveness: bool = True
    voice_default_enabled: bool = True
    voice_khmer_preferred: bool = True
    voice_fallback_language: str = Field(default="en-US", pattern=r"^(en-US|en-GB|km-KH|none)$")
    # Partners using recognition for greetings only (a mart or reception saying "Welcome"): no head movement,
    # so a person is recognized in about a second. Without the movement a photo or a phone screen of a
    # customer can pass, so it must never be used for access, payment or attendance. Results are labelled.
    quick_check_partners: list[str] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _consistent(self):
        unknown = set(self.approved_providers) - set(PROVIDERS)
        if unknown:
            raise ValueError(f"approved_providers: unknown provider {sorted(unknown)[0]}.")
        if self.active_provider not in self.approved_providers:
            raise ValueError("active_provider must be one of the approved providers.")
        if self.review_threshold > self.match_threshold:
            raise ValueError("review_threshold must not be above match_threshold.")
        if self.min_brightness >= self.max_brightness:
            raise ValueError("min_brightness must be below max_brightness.")
        try:
            self.quick_check_partners = list(dict.fromkeys(str(UUID(item)) for item in self.quick_check_partners))
        except ValueError:
            raise ValueError("quick_check_partners: each entry must be a partner id.") from None
        return self

    def for_partner(self, partner_id: UUID | None) -> "RecognitionSettings":
        """This partner's view: quick-check partners recognize without the head movement."""
        if partner_id is not None and str(partner_id) in self.quick_check_partners:
            return self.model_copy(update={"liveness_required": False})
        return self


def _read_settings(db: Session) -> tuple[RecognitionSettings, PlatformSettingVersion | None]:
    row = db.scalar(sa.select(PlatformSettingVersion).where(PlatformSettingVersion.section == SECTION,
                                                            PlatformSettingVersion.active.is_(True))
                    .order_by(PlatformSettingVersion.version_number.desc()).limit(1))
    try:
        values = RecognitionSettings(**(row.settings if row else {}))
    except ValueError:
        values = RecognitionSettings()  # a damaged row never loosens the defaults
    return values, row


def load_settings(db: Session, partner_id: UUID | None = None) -> tuple[RecognitionSettings, int | None]:
    """Platform settings, read in the platform scope and then returned to the partner scope."""
    set_platform(db)
    try:
        values, row = _read_settings(db)
    finally:
        clear_platform(db)
        if partner_id is not None:
            set_partner(db, partner_id)
    return values.for_partner(partner_id), row.version_number if row else None


def save_settings(db: Session, values: RecognitionSettings, reason: str, admin_id: str) -> dict:
    """A new active version; earlier versions stay for audit (sessions record the version they used)."""
    current = db.scalars(sa.select(PlatformSettingVersion).where(PlatformSettingVersion.section == SECTION)).all()
    number = max((row.version_number for row in current), default=0) + 1
    for row in current:
        row.active = False
    db.add(PlatformSettingVersion(section=SECTION, version_number=number, active=True, reason=reason, updated_by=admin_id,
                                  settings=values.model_dump()))
    db.flush()
    return {"version": number, "settings": values.model_dump()}


def quality_policy(values: RecognitionSettings) -> FaceQualityPolicy:
    return FaceQualityPolicy(version=f"face-usability-heuristic-v2+fr{values.min_face_pixels}",
                             minimum_selfie_face_pixels=values.min_face_pixels, minimum_brightness=values.min_brightness,
                             maximum_brightness=values.max_brightness, minimum_laplacian_variance=values.min_sharpness)


# --- Callers ---

@dataclass
class Caller:
    """Who is asking: a portal user or a partner API key, bound to one partner environment."""
    db: Session
    request: Request
    partner_id: UUID
    environment: str
    organization_id: UUID
    actor_type: str          # PARTNER_USER, or SYSTEM for an API key (actor_id names the key)
    actor_id: str
    source: str              # PORTAL | API | PLAYGROUND
    may_see_identity: bool
    api_key_prefix: str | None = None

    @property
    def state(self):
        return self.request.app.state


class Refusal(Exception):
    """A coded refusal. Routes turn it into `{detail, reason_code}`; the transaction still commits
    (an expired session stays expired, a refused attempt stays in the audit log)."""

    def __init__(self, status: int, code: str, detail: str, extra: dict | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra or {}


def refuse(caller_or_request, status: int, code: str, detail: str, **extra) -> Refusal:
    request = getattr(caller_or_request, "request", caller_or_request)
    if status in (401, 403, 429):
        request.state.security_reason = code
    return Refusal(status, code, detail, extra)


def portal_caller(portal, environment: str, source: str = "PORTAL") -> Caller:
    portal.require_active()
    portal.require("face_recognition:run")
    env = environment_or_404(portal.db, portal.actor.partner_id, environment)
    identity = environment == "SANDBOX" or "face_recognition:identity" in portal.actor.permissions
    return Caller(portal.db, portal.request, portal.actor.partner_id, environment, env.organization_id, "PARTNER_USER",
                  portal.actor.actor_id, source, identity)


def api_caller(db: Session, request: Request, tenant) -> Caller:
    organization = db.get(Organization, tenant.organization_id)
    if organization is None or organization.partner_id is None or organization.environment not in ("SANDBOX", "PRODUCTION"):
        raise refuse(request, 403, "PARTNER_ENVIRONMENT_REQUIRED", "Face recognition is available to partner environments only.")
    set_partner(db, organization.partner_id)
    identity = organization.environment == "SANDBOX" or "results:identity" in tenant.scopes
    from kyc.tenancy.keys import display_prefix
    key = request.headers.get("x-api-key") or ""
    return Caller(db, request, organization.partner_id, organization.environment, organization.id, "SYSTEM", tenant.actor_id,
                  "API", identity, display_prefix(key) if key.startswith("kyc_") else None)


def _service_enabled(caller: Caller) -> None:
    quota = caller.db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == caller.partner_id,
                                                           PartnerQuota.environment == caller.environment))
    if quota is not None and "FACE_RECOGNITION" not in (quota.allowed_services or []):
        raise refuse(caller, 403, "SERVICE_NOT_ENABLED",
                     f"Face recognition is not enabled for your {caller.environment.lower()} environment. Contact support.")


def production_readiness(state) -> dict:
    status = state.face_identity.readiness()
    return {"ready": bool(status.get("ready")), "reason_codes": list(status.get("reason_codes", []))}


def _gate(caller: Caller, values: RecognitionSettings) -> None:
    if not values.enabled:
        raise refuse(caller, 503, "FACE_RECOGNITION_DISABLED", "Face recognition is switched off by the platform.")
    _service_enabled(caller)
    if caller.environment == "PRODUCTION":
        if not values.production_enabled:
            raise refuse(caller, 409, "PRODUCTION_RECOGNITION_NOT_ENABLED",
                         "Production face recognition is not enabled yet. Use the sandbox until it is approved.")
        if not production_readiness(caller.state)["ready"]:
            raise refuse(caller, 503, "PRODUCTION_RECOGNITION_NOT_READY",
                         "Production face recognition is waiting for its biometric release approval.")


def _engine(caller: Caller):
    engine = caller.state.face_engine
    reason = engine.unavailable_reason() if engine is not None else "FACE_ENGINE_MISSING"
    if reason:
        raise refuse(caller, 503, "FACE_ENGINE_UNAVAILABLE", "The face engine is not available. Try again later.")
    return engine


def _cipher(caller: Caller):
    cipher = caller.state.biometric_cipher
    if cipher is None:
        raise refuse(caller, 503, "BIOMETRIC_KEYS_NOT_CONFIGURED", "Biometric template encryption is not configured.")
    return cipher


def _reference() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "FR-" + "".join(secrets.choice(alphabet) for _ in range(10))


# --- Usage and logs (the same counters and API log the partner API uses) ---

def record_portal_call(caller: Caller, route: str, status_code: int, started: float) -> None:
    """Portal camera requests count against the environment's quota exactly like API calls."""
    if caller.source == "API":
        return  # the API middleware already records /v1 calls
    from kyc.partners.dashboard import TOTAL
    from kyc.partners.usage import _bump
    caller.db.add(PartnerApiLog(partner_id=caller.partner_id, environment=caller.environment, request_id=caller.request.state.request_id,
                                method="POST", endpoint=route[:160], status_code=status_code,
                                response_time_ms=max(0, int((time.perf_counter() - started) * 1000)), api_key_prefix=None,
                                service="FACE_RECOGNITION", source=caller.source, details={"credential": "portal_session"}))
    day = now().date()
    for metric in (TOTAL, "service:FACE_RECOGNITION"):
        _bump(caller.db, caller.partner_id, caller.environment, day, metric, status_code < 400)


def enforce_portal_quota(caller: Caller) -> None:
    if caller.source == "API":
        return
    from kyc.partners.usage import QuotaRefusal, enforce
    enter_environment(caller.db, caller.organization_id)
    organization = caller.db.get(Organization, caller.organization_id)
    try:
        enforce(caller.db, organization, "/v1/face-recognition/sessions", 10_000)
    except QuotaRefusal as refusal:
        raise refuse(caller, refusal.status, refusal.reason, refusal.detail) from None


# --- Sessions ---

def _session(caller: Caller, session_id: UUID, lock: bool = False) -> PartnerFaceSession:
    query = sa.select(PartnerFaceSession).where(PartnerFaceSession.partner_id == caller.partner_id,
                                                PartnerFaceSession.environment == caller.environment,
                                                PartnerFaceSession.id == session_id)
    row = caller.db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise refuse(caller, 404, "SESSION_NOT_FOUND", "Face recognition session not found in this environment.")
    return row


def _expire_if_due(row: PartnerFaceSession) -> bool:
    if row.status in ("CREATED", "CAPTURED") and aware(row.expires_at) <= now():
        row.status, row.probe_ciphertext, row.probe_key_version = "EXPIRED", None, None
        row.error_code = row.error_code or "SESSION_EXPIRED"
        return True
    return False


def capabilities(caller: Caller) -> dict:
    values, version = load_settings(caller.db, caller.partner_id)
    quota = caller.db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == caller.partner_id,
                                                           PartnerQuota.environment == caller.environment))
    service_enabled = quota is None or "FACE_RECOGNITION" in (quota.allowed_services or [])
    ready = production_readiness(caller.state) if caller.environment == "PRODUCTION" else {"ready": True, "reason_codes": []}
    available = values.enabled and service_enabled and (caller.environment == "SANDBOX" or (values.production_enabled and ready["ready"]))
    reasons = ([] if values.enabled else ["FACE_RECOGNITION_DISABLED"]) + ([] if service_enabled else ["SERVICE_NOT_ENABLED"])
    if caller.environment == "PRODUCTION":
        reasons += ([] if values.production_enabled else ["PRODUCTION_RECOGNITION_NOT_ENABLED"]) + ready["reason_codes"]
    return {"environment": caller.environment, "available": available, "reason_codes": sorted(set(reasons)),
            "provider": {"id": values.active_provider, **PROVIDERS[values.active_provider]},
            "liveness_required": values.liveness_required, "liveness_moves": values.liveness_moves,
            "session_timeout_seconds": values.session_timeout_seconds,
            "identity_fields": ["full_name_km", "full_name_en", "kyc_reference", "kyc_status"] if caller.may_see_identity else [],
            "voice": {"default_enabled": values.voice_default_enabled, "khmer_preferred": values.voice_khmer_preferred,
                      "fallback_language": values.voice_fallback_language,
                      "neural": getattr(caller.state, "speech", None) is not None},
            "scenarios": [{"scenario": key, "label": label, "result_status": result}
                          for key, (label, result, _) in SCENARIOS.items()] if caller.environment == "SANDBOX" else [],
            "result_statuses": [{"status": key, "message": MESSAGES[key]} for key in RESULTS],
            "settings_version": version}


def create_session(caller: Caller, scenario: str | None, claimed_name: str | None) -> dict:
    started = time.perf_counter()
    values, version = load_settings(caller.db, caller.partner_id)
    if scenario is not None and caller.environment != "SANDBOX":
        raise refuse(caller, 422, "SCENARIOS_SANDBOX_ONLY", "Test scenarios are available in the sandbox only.")
    _gate(caller, values)
    if scenario == "INSUFFICIENT_PERMISSIONS":
        audit(caller.db, caller.partner_id, caller.actor_type, caller.actor_id, "FACE_RECOGNITION_REFUSED",
              request=caller.request, environment=caller.environment, scenario=scenario, simulated=True)
        raise refuse(caller, 403, "FACE_RECOGNITION_PERMISSION_DENIED",
                     "SIMULATED: this credential is not allowed to use face recognition.")
    enforce_portal_quota(caller)
    issued = liveness_challenge.issue(moves=values.liveness_moves)
    steps = list(issued.steps) if values.liveness_required else [liveness_challenge.BASELINE]
    row = PartnerFaceSession(partner_id=caller.partner_id, environment=caller.environment, organization_id=caller.organization_id,
                             reference_id=_reference(), source=caller.source, api_key_prefix=caller.api_key_prefix,
                             status="CREATED", challenge_steps=steps, reason_codes=[], quality={}, liveness={}, match={},
                             name_check={}, claimed_name=(claimed_name or "").strip()[:200] or None,
                             provider=values.active_provider, settings_version=version, scenario=scenario,
                             simulated=scenario is not None, created_by=caller.actor_id,
                             audit_reference=caller.request.state.request_id,
                             expires_at=now() + timedelta(seconds=values.session_timeout_seconds))
    caller.db.add(row)
    caller.db.flush()
    audit(caller.db, caller.partner_id, caller.actor_type, caller.actor_id, "FACE_RECOGNITION_STARTED", request=caller.request,
          environment=caller.environment, target_type="face_recognition_session", target_id=row.id,
          reference_id=row.reference_id, source=caller.source, scenario=scenario, simulated=row.simulated)
    record_portal_call(caller, "/api/partner/face-recognition/sessions", 201, started)
    return view(caller, row)


def _decode(caller: Caller, data: bytes) -> Image.Image:
    try:
        capture = decode_capture(data, max_bytes=caller.state.settings.max_selfie_bytes, max_pixels=MAX_PIXELS)
    except CaptureRejected as rejected:
        raise refuse(caller, 422, rejected.reason_code, str(rejected)) from None
    return Image.fromarray(capture.pixels)


def preview(caller: Caller, session_id: UUID, data: bytes, step: int | None = None,
            baseline: list[bytes] | None = None, baseline_pose: str | None = None) -> dict:
    """Live feedback for one frame. Nothing is stored and it is not counted as usage.

    Without `step` it is positioning feedback. With `step` (a movement step of the challenge) and the
    frontal frames already captured for step 0 as `baseline`, it also says whether this frame shows
    the movement, using the same rule as the liveness check on capture, so a page can wait for the
    movement instead of photographing on a timer. Advisory only: capture judges the frames again."""
    row = _session(caller, session_id)
    if _expire_if_due(row) or row.status != "CREATED":
        raise refuse(caller, 409, "SESSION_NOT_CAPTURING", "This session is no longer accepting frames.")
    steps = tuple(row.challenge_steps)
    if step is not None and (not 0 < step < len(steps) or not (baseline or baseline_pose)):
        raise refuse(caller, 422, "FRAME_STEP_INVALID",
                     "step must be a movement step of this session's challenge and needs the step 0 baseline frames.")
    values, _ = load_settings(caller.db, caller.partner_id)
    engine = _engine(caller)
    image = _decode(caller, data)
    try:
        faces = engine.detect(image)
        if step is not None:
            return _movement_preview(caller, engine, image, faces, steps[step], baseline, baseline_pose)
    except FaceEngineUnavailable:
        raise refuse(caller, 503, "FACE_ENGINE_UNAVAILABLE", "The face engine is not available. Try again later.") from None
    quality = assess_face_quality(image, faces, policy=quality_policy(values))
    failures = [code for code in quality.reason_codes if code not in UNVERIFIED_REASONS]
    if not faces:
        state = "NO_FACE"
    elif len(faces) > 1:
        state = "MULTIPLE_FACES"
    elif any(code in POSITION_REASONS for code in failures):
        state = "POSITION_REQUIRED"
    elif failures:
        state = "QUALITY_INSUFFICIENT"
    else:
        state = "FACE_DETECTED"
    instructions = list(quality.instructions)
    if state == "FACE_DETECTED":
        # The same straight-look rule as the liveness baseline (with a margin), so "Face detected" is never
        # followed by "Baseline not frontal".
        try:
            sideways = abs(pose(faces[0].landmarks).a)
        except ValueError:
            sideways = 0.0
        if sideways > caller.state.liveness_policy.frontal_limit * 0.8:
            state, instructions = "POSITION_REQUIRED", ["LOOK_STRAIGHT"]
    box = None
    if len(faces) == 1:
        x, y, width, height = faces[0].bbox
        box = [round(x / image.width, 4), round(y / image.height, 4), round(width / image.width, 4), round(height / image.height, 4)]
    return {"state": state, "reason_codes": failures, "instructions": instructions, "face_box": box}


def _movement_preview(caller: Caller, engine, image, faces, step: str, baseline: list[bytes] | None,
                      baseline_pose: str | None = None) -> dict:
    """The baseline comes as frames (measured here) or as the pose an earlier answer returned. The pose is
    taken as given: this is advisory feedback, and capture measures the uploaded frames again."""
    if not baseline and baseline_pose:
        neutral = _parse_pose(caller, baseline_pose)
    else:
        neutral = None
    samples = []
    for data in baseline or []:
        frontal = engine.detect(_decode(caller, data))
        if len(frontal) != 1:
            raise refuse(caller, 422, "BASELINE_UNUSABLE", "Each baseline frame must show exactly one face.")
        try:
            samples.append(pose(frontal[0].landmarks))
        except ValueError:
            raise refuse(caller, 422, "BASELINE_UNUSABLE", "A baseline frame's face could not be measured.") from None
    box = None
    if len(faces) == 1:
        x, y, width, height = faces[0].bbox
        box = [round(x / image.width, 4), round(y / image.height, 4), round(width / image.width, 4), round(height / image.height, 4)]
    if len(faces) != 1:
        state, failures, instructions, movement = ("MULTIPLE_FACES" if faces else "NO_FACE"), [], [], None
    else:
        visible = movement_visibility(image, faces[0])
        failures = [code for code in visible.reason_codes if code not in UNVERIFIED_REASONS]
        instructions = list(visible.instructions)
        state, movement = ("FACE_DETECTED", None) if visible.accepted else (
            "POSITION_REQUIRED" if any(code in POSITION_REASONS for code in failures) else "QUALITY_INSUFFICIENT", None)
        if visible.accepted:
            try:
                neutral = neutral or median_pose(samples)
                advice = guide_movement(neutral, pose(faces[0].landmarks), step, caller.state.liveness_policy)
                movement = {"step": step, "state": advice.state, "progress": advice.progress, "baseline_pose": _pose_list(neutral)}
            except ValueError:
                state, instructions = "QUALITY_INSUFFICIENT", ["FACE_CAMERA"]
    return {"state": state, "reason_codes": failures, "instructions": instructions, "face_box": box,
            "movement": movement or {"step": step, "state": "NOT_VISIBLE", "progress": 0.0}}


def _pose_list(sample) -> list[float]:
    return [round(float(value), 5) for value in (sample.a, sample.b, sample.aspect, sample.scale, *sample.centre)]


def _parse_pose(caller: Caller, text: str):
    import json
    import math
    from kyc.liveness.geometry import PoseSample
    try:
        values = [float(value) for value in json.loads(text)]
    except (ValueError, TypeError):
        values = []
    if len(values) != 6 or not all(math.isfinite(value) for value in values) or values[3] <= 0:
        raise refuse(caller, 422, "BASELINE_UNUSABLE", "baseline_pose must be the six numbers an earlier answer returned.")
    return PoseSample(values[0], values[1], values[2], values[3], (values[4], values[5]))


def _summarize_quality(assessment) -> dict:
    return {"accepted": assessment.accepted, "policy_version": assessment.policy_version,
            "reason_codes": [code for code in assessment.reason_codes if code not in UNVERIFIED_REASONS],
            "scores": {name: round(float(value), 3) for name, value in assessment.scores.items()},
            "unverified": [code for code in assessment.reason_codes if code in UNVERIFIED_REASONS]}


def _finish(caller: Caller, row: PartnerFaceSession, result: str, reasons: list[str], error_code: str | None = None) -> None:
    row.status, row.result_status = "COMPLETED", result
    row.reason_codes = list(dict.fromkeys(reasons))
    row.error_code = error_code
    row.probe_ciphertext = row.probe_key_version = None
    row.completed_at = now()
    if result == "MANUAL_REVIEW":
        row.review_status = "PENDING"
    audit(caller.db, caller.partner_id, caller.actor_type, caller.actor_id, "FACE_RECOGNITION_COMPLETED", request=caller.request,
          environment=caller.environment, target_type="face_recognition_session", target_id=row.id,
          reference_id=row.reference_id, result=result, simulated=row.simulated)


def capture(caller: Caller, session_id: UUID, frames: list[tuple[int, bytes]]) -> dict:
    """Quality, liveness and the probe template from the camera frames (frames are not kept)."""
    started = time.perf_counter()
    row = _session(caller, session_id, lock=True)
    if _expire_if_due(row):
        raise refuse(caller, 409, "SESSION_EXPIRED", "This session expired. Start a new one.")
    if row.status != "CREATED":
        raise refuse(caller, 409, "SESSION_ALREADY_CAPTURED", "This session already has its capture.")
    if row.scenario is not None:
        row.status, row.captured_at = "CAPTURED", now()
        row.quality, row.liveness = {"simulated": True}, {"simulated": True}
        record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/capture", 200, started)
        return view(caller, row)
    values, _ = load_settings(caller.db, caller.partner_id)
    _gate(caller, values)
    steps = tuple(row.challenge_steps)
    if not 1 <= len(frames) <= MAX_FRAMES:
        raise refuse(caller, 422, "FRAME_COUNT_INVALID", f"Send between 1 and {MAX_FRAMES} frames.")
    if any(not 0 <= index < len(steps) for index, _ in frames):
        raise refuse(caller, 422, "FRAME_STEP_INVALID", "Each frame's step must be one of this session's challenge steps.")
    engine, cipher = _engine(caller), _cipher(caller)
    decoded = [(index, _decode(caller, data), hashlib.sha256(data).hexdigest()) for index, data in frames]
    policy = quality_policy(values)
    try:
        # 1. Usability gate on the frontal frames; the best accepted one is the probe.
        best = None
        last_quality = None
        for index, image, _ in decoded:
            if index != 0:
                continue
            faces = engine.detect(image)
            assessment = assess_face_quality(image, faces, policy=policy)
            last_quality = assessment
            if assessment.accepted:
                rank = (min(assessment.scores.values()), sum(assessment.scores.values()))
                if best is None or rank > best[0]:
                    best = (rank, image, assessment)
        if best is None:
            row.quality = _summarize_quality(last_quality) if last_quality else {"accepted": False, "reason_codes": ["NO_FRONTAL_FRAME"]}
            reasons = row.quality.get("reason_codes") or ["NO_FRONTAL_FRAME"]
            _finish(caller, row, "POOR_QUALITY", reasons)
            row.processing_ms += int((time.perf_counter() - started) * 1000)
            record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/capture", 200, started)
            return view(caller, row)
        _, probe_image, probe_quality = best
        row.quality = _summarize_quality(probe_quality)
        probe = engine.embed(probe_image, probe_quality.detection)
        # 2. Active liveness on the full challenge, bound to the probe face (identity continuity).
        uncalibrated = False
        if values.liveness_required:
            outcome = assess_liveness(decoded, steps, engine, probe, caller.state.face_match_policy, caller.state.liveness_policy)
            row.liveness = {"result": outcome.result.value, "reason_codes": list(outcome.reason_codes),
                            "attack_type": outcome.attack_type, "retryable": outcome.retryable,
                            "steps": [{"step": item["step"], "completed": item["completed"]} for item in outcome.steps],
                            "policy_version": caller.state.liveness_policy.version,
                            "calibrated": caller.state.liveness_policy.calibrated,
                            # Stored for tuning and review only; view() never returns it.
                            "diagnostics": outcome.diagnostics}
            verdict = _liveness_verdict(outcome, caller.environment, values)
            if verdict is not None:
                _finish(caller, row, verdict[0], verdict[1])
                row.processing_ms += int((time.perf_counter() - started) * 1000)
                record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/capture", 200, started)
                return view(caller, row)
            uncalibrated = outcome.result != CheckResult.PASS
            row.liveness["accepted_uncalibrated"] = uncalibrated
        else:
            row.liveness = {"result": "NOT_REQUIRED"}
    except FaceEngineUnavailable:
        _finish(caller, row, "TECHNICAL_ERROR", ["FACE_ENGINE_UNAVAILABLE"], "FACE_ENGINE_UNAVAILABLE")
        record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/capture", 200, started)
        return view(caller, row)
    # 3. Keep only the sealed probe until verify.
    row.probe_ciphertext, row.probe_key_version = cipher.seal(serialize_embedding(probe), _probe_context(row))
    row.status, row.captured_at = "CAPTURED", now()
    row.processing_ms += int((time.perf_counter() - started) * 1000)
    record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/capture", 200, started)
    return view(caller, row)


def _liveness_verdict(outcome, environment: str, values: RecognitionSettings) -> tuple[str, list[str]] | None:
    """None when matching may go ahead; otherwise the final result and its reasons."""
    reasons = list(outcome.reason_codes)
    if outcome.result == CheckResult.PASS:
        return None
    if outcome.result == CheckResult.FAIL or outcome.attack_type:
        return "LIVENESS_FAILED", reasons + ["POSSIBLE_PRESENTATION_ATTACK"]
    if outcome.retryable:
        if set(reasons) & QUALITY_REASONS:
            return "POOR_QUALITY", reasons
        return "LIVENESS_FAILED", list(dict.fromkeys(reasons + ["CHALLENGE_NOT_COMPLETED"]))
    if "IDENTITY_CONTINUITY_NOT_ESTABLISHED" in reasons:
        return "LIVENESS_FAILED", reasons
    # The challenge was completed, but the liveness policy is not calibrated, so it returns REVIEW at best.
    accept = values.accept_uncalibrated_liveness_sandbox if environment == "SANDBOX" else values.accept_uncalibrated_liveness_production
    if accept and "CHALLENGE_COMPLETED" in reasons:
        return None
    return "MANUAL_REVIEW", reasons + ["LIVENESS_NOT_CALIBRATED"]


def _probe_context(row: PartnerFaceSession) -> str:
    # biometric/<partner>/<environment>/<session>/<kind>/<source>/<provider>/<purpose>
    return f"biometric/{row.partner_id}/{row.environment}/{row.id}/recognition-probe/CAMERA/{row.provider}/{CONSENT_PURPOSE}"


def _template_context(row: PartnerFaceIdentity, model: str | None = None) -> str:
    return (f"biometric/{row.partner_id}/SANDBOX/{row.id}/mock-enrollment/CAMERA/{model or row.template_model}"
            f"/{CONSENT_PURPOSE}")


def _model_id(embedding) -> str:
    return f"{embedding.model_name}:{embedding.model_version}:{embedding.model_sha256}"


def _decide(scores: list[tuple[UUID, float]], values: RecognitionSettings) -> tuple[str, UUID | None, list[str]]:
    ranked = sorted(scores, key=lambda item: item[1], reverse=True)
    if not ranked:
        return "NO_MATCH", None, ["NO_ENROLLED_IDENTITIES"]
    best_id, best = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else None
    if best >= values.match_threshold:
        if second is not None and second >= values.review_threshold and best - second < values.ambiguity_margin:
            return "AMBIGUOUS", None, ["MULTIPLE_POSSIBLE_MATCHES"]
        return "MATCHED", best_id, ["FACE_MATCH_ABOVE_THRESHOLD"]
    if best >= values.review_threshold:
        if values.manual_review_on_uncertain:
            return "MANUAL_REVIEW", None, ["INSUFFICIENT_CONFIDENCE"]
        return "AMBIGUOUS", None, ["INSUFFICIENT_CONFIDENCE"]
    return "NO_MATCH", None, ["NO_IDENTITY_ABOVE_THRESHOLD"]


def _sandbox_gallery(caller: Caller, probe) -> list[tuple[UUID, float]]:
    """Authorized sandbox enrollments only: enrolled, consented, unexpired, verified KYC, same model."""
    cipher = _cipher(caller)
    sync_from_kyc(caller.db, caller.partner_id)
    rows = caller.db.scalars(sa.select(PartnerFaceIdentity).options(undefer(PartnerFaceIdentity.template_ciphertext))
                             .where(PartnerFaceIdentity.partner_id == caller.partner_id,
                                    PartnerFaceIdentity.enrollment_status == "ENROLLED",
                                    PartnerFaceIdentity.kyc_status == "VERIFIED",
                                    PartnerFaceIdentity.consent_granted_at.is_not(None),
                                    PartnerFaceIdentity.consent_withdrawn_at.is_(None),
                                    PartnerFaceIdentity.template_ciphertext.is_not(None),
                                    PartnerFaceIdentity.template_model == _model_id(probe))
                             .limit(MAX_SANDBOX_IDENTITIES + 1)).all()
    scores = []
    for row in rows:
        if row.enrollment_expires_at is not None and aware(row.enrollment_expires_at) <= now():
            continue
        template = deserialize_embedding(cipher.open(row.template_ciphertext, row.template_key_version, _template_context(row)))
        scores.append((row.id, float(np.dot(probe.vector.astype(np.float64), template.vector.astype(np.float64)))))
    return scores


def _production_match(caller: Caller, probe, values: RecognitionSettings) -> tuple[str, UUID | None, list[str], dict]:
    """The existing optional face-identity service: consented enrollments linked to VERIFIED KYC."""
    from kyc.db.session import set_tenant
    from kyc.face_identity.policy import decide
    service = caller.state.face_identity
    policy = service.require_ready()
    with service.factory() as db, db.begin():
        set_tenant(db, caller.organization_id)
        if db.get_bind().dialect.name == "postgresql":
            db.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                       {"scope": "face-identity/" + str(caller.organization_id)})
        scores = [(enrollment.id, float(np.dot(probe.vector, service._template(enrollment, template).vector)))
                  for enrollment, template in service._eligible(db, caller.organization_id)]
    outcome, identifier = decide(scores, policy)
    ranked = sorted((score for _, score in scores), reverse=True)
    reasons = {"MATCHED": ["FACE_MATCH_ABOVE_THRESHOLD"], "AMBIGUOUS": ["MULTIPLE_POSSIBLE_MATCHES"]}.get(
        outcome, ["NO_IDENTITY_ABOVE_THRESHOLD" if scores else "NO_ENROLLED_IDENTITIES"])
    if outcome == "NO_MATCH" and ranked and ranked[0] >= values.review_threshold and values.manual_review_on_uncertain:
        outcome, reasons = "MANUAL_REVIEW", ["INSUFFICIENT_CONFIDENCE"]
    return outcome, identifier, reasons, {"candidates_compared": len(scores), "policy": "approved-face-identification",
                                         "best_score": round(ranked[0], 4) if ranked else None}


def verify(caller: Caller, session_id: UUID) -> dict:
    """Search the authorized registry and decide. Idempotent: a finished session returns its result."""
    started = time.perf_counter()
    row = caller.db.scalar(sa.select(PartnerFaceSession).options(undefer(PartnerFaceSession.probe_ciphertext))
                           .where(PartnerFaceSession.partner_id == caller.partner_id,
                                  PartnerFaceSession.environment == caller.environment,
                                  PartnerFaceSession.id == session_id).with_for_update())
    if row is None:
        raise refuse(caller, 404, "SESSION_NOT_FOUND", "Face recognition session not found in this environment.")
    if row.status == "COMPLETED":
        return view(caller, row)
    if _expire_if_due(row):
        raise refuse(caller, 409, "SESSION_EXPIRED", "This session expired. Start a new one.")
    if row.scenario is not None:
        _simulate(caller, row)
        record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/verify", 200, started)
        return view(caller, row)
    if row.status != "CAPTURED":
        raise refuse(caller, 409, "CAPTURE_REQUIRED", "Capture the face before verifying.")
    values, _ = load_settings(caller.db, caller.partner_id)
    _gate(caller, values)
    try:
        probe = deserialize_embedding(_cipher(caller).open(row.probe_ciphertext, row.probe_key_version, _probe_context(row)))
        if caller.environment == "SANDBOX":
            scores = _sandbox_gallery(caller, probe)
            result, identifier, reasons = _decide(scores, values)
            ranked = sorted((score for _, score in scores), reverse=True)
            row.match = {"candidates_compared": len(scores), "policy": "platform-settings",
                         "best_score": round(ranked[0], 4) if ranked else None,
                         "margin": round(ranked[0] - ranked[1], 4) if len(ranked) > 1 else None}
        else:
            result, identifier, reasons, row.match = _production_match(caller, probe, values)
    except Refusal:
        raise
    except (InvalidTag, InvalidFaceEmbedding, ValueError, KeyError):
        _finish(caller, row, "TECHNICAL_ERROR", ["BIOMETRIC_EVIDENCE_UNAVAILABLE"], "BIOMETRIC_EVIDENCE_UNAVAILABLE")
        record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/verify", 200, started)
        return view(caller, row)
    if (result == "MATCHED" and caller.environment == "PRODUCTION" and row.liveness.get("accepted_uncalibrated")
            and values.manual_review_on_uncalibrated_liveness):
        result, identifier, reasons = "MANUAL_REVIEW", None, ["LIVENESS_NOT_CALIBRATED"]
    row.matched_identity_id = identifier
    if result == "MATCHED" and row.claimed_name:
        row.name_check = khmer_names.compare(row.claimed_name, _recorded_names(caller, row))
    _finish(caller, row, result, reasons)
    row.processing_ms += int((time.perf_counter() - started) * 1000)
    record_portal_call(caller, "/api/partner/face-recognition/sessions/{session_id}/verify", 200, started)
    return view(caller, row)


def _simulate(caller: Caller, row: PartnerFaceSession) -> None:
    """A labelled sandbox outcome. The matched identity, if any, is a mock record of this partner."""
    _, result, reasons = SCENARIOS[row.scenario]
    identifier = None
    if result == "MATCHED":
        mock = caller.db.scalar(sa.select(PartnerFaceIdentity).where(
            PartnerFaceIdentity.partner_id == caller.partner_id, PartnerFaceIdentity.kyc_status == "VERIFIED",
            PartnerFaceIdentity.enrollment_status.in_(("ENROLLED", "NOT_ENROLLED")))
            .order_by(PartnerFaceIdentity.enrollment_status, PartnerFaceIdentity.kyc_reference).limit(1))
        if mock is None:
            mock = seed_samples(caller)[0]
        identifier = mock.id
    row.matched_identity_id = identifier
    row.match = {"simulated": True}
    if result == "MATCHED" and row.claimed_name:
        row.name_check = khmer_names.compare(row.claimed_name, _recorded_names(caller, row))
    _finish(caller, row, result, ["SIMULATED_SCENARIO", *reasons], "PROVIDER_TIMEOUT" if row.scenario == "API_TIMEOUT" else None)


def _recorded_names(caller: Caller, row: PartnerFaceSession) -> list[str]:
    identity = _identity(caller, row)
    if identity is None:
        return []
    return [identity.get("full_name_km") or "", identity.get("full_name_en") or "", *identity.get("name_variants", [])]


def _identity(caller: Caller, row: PartnerFaceSession) -> dict | None:
    """The matched person's permitted fields, read at display time (never copied into the session)."""
    if row.result_status not in (None, "MATCHED") or row.matched_identity_id is None:
        return None
    if row.environment == "SANDBOX":
        mock = caller.db.scalar(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == row.partner_id,
                                                                     PartnerFaceIdentity.id == row.matched_identity_id))
        if mock is None or mock.enrollment_status in ("DELETION_REQUESTED", "DELETED"):
            return None
        return {"full_name_km": mock.full_name_km, "full_name_en": mock.full_name_en, "kyc_reference": mock.kyc_reference,
                "kyc_status": mock.kyc_status, "name_variants": list(mock.name_variants or []),
                "synthetic": mock.kyc_session_id is None, "sex": _linked_sex(caller, mock)}
    return _production_identity(caller, row)


def _linked_sex(caller: Caller, mock: PartnerFaceIdentity) -> str | None:
    """M or F from the linked KYC's document, for the spoken title (លោក / អ្នកនាង). Fails quietly."""
    if mock.kyc_session_id is None or mock.organization_id is None:
        return None
    from kyc.db.models import KYCSession
    from kyc.db.session import set_tenant
    try:
        set_tenant(caller.db, mock.organization_id)
        record = caller.db.scalar(sa.select(KYCSession).where(KYCSession.organization_id == mock.organization_id,
                                                              KYCSession.id == mock.kyc_session_id))
        value = _kyc_values(caller.db, record, getattr(caller.state, "field_cipher", None), ("sex",)).get("sex") if record else None
    except Exception:  # noqa: BLE001 - only the spoken title depends on it
        value = None
    finally:
        set_partner(caller.db, caller.partner_id)
    value = (value or "").strip().upper()
    return value if value in ("M", "F") else None


def _production_identity(caller: Caller, row: PartnerFaceSession) -> dict | None:
    import json
    from kyc.db.models import FaceEnrollment, FaceSubject, KYCSession
    from kyc.db.session import set_tenant
    from kyc.face_identity.service import profile_context
    service = caller.state.face_identity
    try:
        with service.factory() as db, db.begin():
            set_tenant(db, row.organization_id)
            found = db.execute(sa.select(FaceEnrollment, FaceSubject, KYCSession).join(FaceSubject, sa.and_(
                FaceSubject.organization_id == FaceEnrollment.organization_id, FaceSubject.id == FaceEnrollment.subject_id))
                .join(KYCSession, sa.and_(KYCSession.organization_id == FaceSubject.organization_id,
                                          KYCSession.id == FaceSubject.kyc_session_id))
                .where(FaceEnrollment.organization_id == row.organization_id, FaceEnrollment.id == row.matched_identity_id,
                       FaceEnrollment.status == "ACTIVE")).first()
            if found is None:
                return None
            _, subject, kyc = found
            if kyc.status.value != "VERIFIED" or kyc.erased_at or not subject.profile_ciphertext:
                return None
            profile = json.loads(caller.state.field_cipher.open(subject.profile_ciphertext, subject.profile_key_version,
                                                                profile_context(subject)))
    except Exception:  # noqa: BLE001 - disclosure fails closed
        return None
    return {"full_name_km": profile.get("display_name"), "full_name_en": None, "kyc_reference": str(kyc.id),
            "kyc_status": "VERIFIED", "name_variants": [], "synthetic": False}


def _store_name(caller: Caller) -> str | None:
    partner = caller.db.get(Partner, caller.partner_id)
    return partner.company_name if partner is not None else None


GREETING_WINDOW = timedelta(minutes=2)


def greeting(caller: Caller, session_id: UUID) -> bytes:
    """The self-hosted Khmer welcome for one just-finished session: by name for a match, a plain shop
    welcome for nobody found. Only for a couple of minutes after the result, so this is not a way to
    look people up or to have arbitrary text spoken."""
    engine = getattr(caller.state, "speech", None)
    if engine is None:
        raise Refusal(404, "VOICE_NOT_CONFIGURED", "The Khmer voice model is not installed; the device voice is used.")
    row = _session(caller, session_id)
    if row.result_status not in ("MATCHED", "NO_MATCH") or row.completed_at is None \
            or now() - aware(row.completed_at) > GREETING_WINDOW:
        raise Refusal(404, "NO_GREETING", "There is no welcome to speak for this session.")
    values, _ = load_settings(caller.db, caller.partner_id)
    if not (values.voice_khmer_preferred or values.voice_fallback_language.startswith("km")):
        raise Refusal(404, "NO_GREETING", "The self-hosted voice speaks Khmer only; the device voice is used.")
    identity = None
    if row.result_status == "MATCHED":
        identity = _identity(caller, row) if caller.may_see_identity else None
        if identity is None or not identity.get("full_name_km"):
            raise Refusal(404, "NO_GREETING", "There is no Khmer welcome to speak for this session.")
    parts = speech.welcome_parts_km(khmer=(identity or {}).get("full_name_km"), sex=(identity or {}).get("sex"),
                                    store=_store_name(caller), at=aware(row.completed_at))
    try:
        return engine.speak_parts(parts)
    except Exception as error:  # noqa: BLE001 - the browser falls back to the device voice
        raise Refusal(503, "VOICE_UNAVAILABLE", "The voice could not speak this line; the device voice is used.") from error


def view(caller: Caller, row: PartnerFaceSession, *, include_identity: bool = True) -> dict:
    identity = _identity(caller, row) if include_identity and row.result_status == "MATCHED" and caller.may_see_identity else None
    values = None
    if identity is not None:
        values, _ = load_settings(caller.db, caller.partner_id)
    english = (identity or {}).get("full_name_en")
    khmer = (identity or {}).get("full_name_km")
    announcement = None
    if identity is not None and values is not None:
        lines = speech.welcome_lines(khmer=khmer, english=english, sex=identity.get("sex"), store=_store_name(caller),
                                     at=aware(row.completed_at) if row.completed_at else None)
        announcement = {**lines, "fallback_language": values.voice_fallback_language,
                        "khmer_preferred": values.voice_khmer_preferred}
    public_identity = None if identity is None else {key: identity[key] for key in
                                                     ("full_name_km", "full_name_en", "kyc_reference", "kyc_status", "synthetic")}
    return {"id": row.id, "reference_id": row.reference_id, "environment": row.environment, "source": row.source,
            "status": row.status, "result_status": row.result_status,
            "message": MESSAGES.get(row.result_status or "", None),
            "reason_codes": list(row.reason_codes or []), "challenge_steps": [
                {"step": step, "instruction": liveness_challenge.INSTRUCTIONS[step]} for step in row.challenge_steps],
            "quality": {key: value for key, value in (row.quality or {}).items() if key != "scores"},
            "liveness": {key: value for key, value in (row.liveness or {}).items() if key != "diagnostics"},
            "name_check": row.name_check or {"result": "NOT_PROVIDED"},
            "check_mode": "QUICK" if (row.liveness or {}).get("result") == "NOT_REQUIRED" else "LIVENESS",
            "identity": public_identity, "identity_withheld": row.result_status == "MATCHED" and not caller.may_see_identity,
            "kyc_status": (identity or {}).get("kyc_status"), "announcement": announcement,
            "provider": row.provider, "simulated": row.simulated, "scenario": row.scenario,
            "processing_ms": row.processing_ms, "error_code": row.error_code, "review_status": row.review_status,
            "created_at": aware(row.created_at), "captured_at": aware(row.captured_at), "completed_at": aware(row.completed_at),
            "expires_at": aware(row.expires_at)}


def read_session(caller: Caller, session_id: UUID) -> dict:
    row = _session(caller, session_id)
    _expire_if_due(row)
    return view(caller, row)


def history(caller: Caller, result_status: str | None, search: str | None, page: int, page_size: int) -> dict:
    query = sa.select(PartnerFaceSession).where(PartnerFaceSession.partner_id == caller.partner_id,
                                                PartnerFaceSession.environment == caller.environment)
    if result_status:
        if result_status not in RESULTS:
            raise refuse(caller, 422, "RESULT_STATUS_UNKNOWN", "Unknown result status.")
        query = query.where(PartnerFaceSession.result_status == result_status)
    if search:
        query = query.where(PartnerFaceSession.reference_id == search.strip().upper())
    total = caller.db.scalar(sa.select(sa.func.count()).select_from(query.subquery()))
    rows = caller.db.scalars(query.order_by(PartnerFaceSession.created_at.desc())
                             .offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for row in rows:
        _expire_if_due(row)
        item = view(caller, row, include_identity=False)
        items.append({key: item[key] for key in ("id", "reference_id", "environment", "source", "status", "result_status",
                                                 "reason_codes", "provider", "simulated", "scenario", "processing_ms",
                                                 "error_code", "review_status", "created_at", "completed_at")})
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1)}


# --- Sandbox mock identities (partner-managed) ---

def identity_view(row: PartnerFaceIdentity) -> dict:
    return {"id": row.id, "kyc_reference": row.kyc_reference, "full_name_km": row.full_name_km, "full_name_en": row.full_name_en,
            "name_variants": list(row.name_variants or []), "kyc_status": row.kyc_status,
            "enrollment_status": row.enrollment_status, "has_template": row.template_key_version is not None,
            "consent": {"granted_at": aware(row.consent_granted_at), "withdrawn_at": aware(row.consent_withdrawn_at),
                        "purpose": row.consent_purpose, "notice_version": row.consent_notice_version},
            "enrolled_at": aware(row.enrolled_at), "enrollment_expires_at": aware(row.enrollment_expires_at),
            "revoked_at": aware(row.revoked_at), "revocation_reason": row.revocation_reason,
            "deletion_requested_at": aware(row.deletion_requested_at), "deleted_at": aware(row.deleted_at),
            "created_at": aware(row.created_at), "environment": "SANDBOX", "synthetic": row.kyc_session_id is None,
            "from_kyc": row.kyc_session_id is not None}


class MockIdentityIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kyc_reference: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    full_name_km: str = Field(min_length=1, max_length=200)
    full_name_en: str | None = Field(default=None, max_length=200)
    name_variants: list[str] = Field(default_factory=list, max_length=10)
    kyc_status: str = Field(default="VERIFIED", pattern=r"^(VERIFIED|PENDING|REJECTED)$")
    synthetic_data_confirmed: bool = Field(description="Confirms this is a fictional person, never a real customer.")

    @model_validator(mode="after")
    def _synthetic(self):
        if not self.synthetic_data_confirmed:
            raise ValueError("synthetic_data_confirmed: sandbox identities must be fictional people.")
        if any(len(item) > 200 for item in self.name_variants):
            raise ValueError("name_variants: each spelling is at most 200 characters.")
        return self


def _require_sandbox_enroll(portal) -> UUID:
    portal.require_active()
    portal.require("face_recognition:enroll")
    environment_or_404(portal.db, portal.actor.partner_id, "SANDBOX")
    return portal.actor.partner_id


def list_identities(portal) -> list[dict]:
    portal.require("face_recognition:run")
    sync_from_kyc(portal.db, portal.actor.partner_id)
    rows = portal.db.scalars(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == portal.actor.partner_id)
                             .order_by(PartnerFaceIdentity.kyc_reference).limit(MAX_SANDBOX_IDENTITIES)).all()
    return [identity_view(row) for row in rows]


def _mock(db: Session, partner_id: UUID, identity_id: UUID, lock: bool = False) -> PartnerFaceIdentity:
    query = sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == partner_id, PartnerFaceIdentity.id == identity_id)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, detail="Mock identity not found.")
    return row


def save_identity(portal, body: MockIdentityIn, identity_id: UUID | None = None) -> dict:
    partner_id = _require_sandbox_enroll(portal)
    db = portal.db
    duplicate = db.scalar(sa.select(PartnerFaceIdentity.id).where(PartnerFaceIdentity.partner_id == partner_id,
                                                                  PartnerFaceIdentity.kyc_reference == body.kyc_reference))
    if duplicate is not None and duplicate != identity_id:
        raise HTTPException(409, detail="Another mock identity already uses this KYC reference.")
    if identity_id is None:
        count = db.scalar(sa.select(sa.func.count()).select_from(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == partner_id))
        if count >= MAX_SANDBOX_IDENTITIES:
            raise HTTPException(409, detail=f"You have {MAX_SANDBOX_IDENTITIES} mock identities. Delete some first.")
        row = PartnerFaceIdentity(partner_id=partner_id, environment="SANDBOX", created_by_user_id=portal.actor.user_id)
        db.add(row)
    else:
        row = _mock(db, partner_id, identity_id, lock=True)
        if row.enrollment_status in ("DELETION_REQUESTED", "DELETED"):
            raise HTTPException(409, detail="This identity is being deleted and cannot be changed.")
        if row.kyc_session_id is not None:
            raise HTTPException(409, detail="This person came from a KYC verification; their details follow that KYC.")
    khmer = khmer_names.normalize_khmer(body.full_name_km)
    row.kyc_reference, row.full_name_km = body.kyc_reference, khmer
    row.full_name_en = (body.full_name_en or "").strip() or None
    row.name_variants = [name for name in khmer_names.variants(khmer, row.full_name_en, body.name_variants)
                         if name not in (khmer, row.full_name_en)]
    row.kyc_status = body.kyc_status
    db.flush()
    similar = [other.kyc_reference for other in db.scalars(sa.select(PartnerFaceIdentity).where(
        PartnerFaceIdentity.partner_id == partner_id, PartnerFaceIdentity.id != row.id,
        PartnerFaceIdentity.enrollment_status != "DELETED")) if khmer_names.similarity(other.full_name_km, khmer) >= khmer_names.POSSIBLE]
    audit(db, partner_id, "PARTNER_USER", portal.actor.actor_id, "FACE_MOCK_IDENTITY_SAVED", request=portal.request,
          environment="SANDBOX", target_type="face_mock_identity", target_id=row.id, created=identity_id is None)
    return identity_view(row) | {"similar_names": similar}


def seed_samples(caller_or_portal) -> list[PartnerFaceIdentity]:
    """Three fictional sandbox people (one with KYC still pending). Existing references are kept."""
    db = caller_or_portal.db
    partner_id = getattr(caller_or_portal, "partner_id", None) or caller_or_portal.actor.partner_id
    rows = []
    for reference, khmer, english, extra, status in SAMPLE_IDENTITIES:
        row = db.scalar(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == partner_id,
                                                             PartnerFaceIdentity.kyc_reference == reference))
        if row is None:
            row = PartnerFaceIdentity(partner_id=partner_id, environment="SANDBOX", kyc_reference=reference, full_name_km=khmer,
                                      full_name_en=english, name_variants=extra, kyc_status=status)
            db.add(row)
        rows.append(row)
    db.flush()
    return rows


def seed(portal) -> list[dict]:
    partner_id = _require_sandbox_enroll(portal)
    rows = seed_samples(portal)
    audit(portal.db, partner_id, "PARTNER_USER", portal.actor.actor_id, "FACE_MOCK_IDENTITIES_SEEDED", request=portal.request,
          environment="SANDBOX", count=len(rows))
    return list_identities(portal)


def enroll(portal, identity_id: UUID, frames: list[bytes], consent: bool, notice_version: str) -> dict:
    """Enroll a test face for a mock identity after explicit, separate consent. Frames are not kept."""
    partner_id = _require_sandbox_enroll(portal)
    if not consent or notice_version != NOTICE_VERSION:
        raise HTTPException(422, detail="Explicit biometric consent for the current notice is required.")
    caller = Caller(portal.db, portal.request, partner_id, "SANDBOX",
                    environment_or_404(portal.db, partner_id, "SANDBOX").organization_id, "PARTNER_USER",
                    portal.actor.actor_id, "PORTAL", True)
    values, _ = load_settings(portal.db, partner_id)
    _gate(caller, values)
    row = _mock(portal.db, partner_id, identity_id, lock=True)
    if row.kyc_session_id is not None:
        raise HTTPException(409, detail="This person's face comes from their KYC selfie and needs no camera enrollment.")
    if row.kyc_status != "VERIFIED":
        raise HTTPException(409, detail="Only identities with a VERIFIED KYC profile can be enrolled.")
    if row.enrollment_status in ("DELETION_REQUESTED", "DELETED"):
        raise HTTPException(409, detail="This identity is being deleted.")
    if not 1 <= len(frames) <= 5:
        raise HTTPException(422, detail="Send between 1 and 5 frontal frames.")
    engine, cipher = _engine(caller), _cipher(caller)
    best = None
    reasons: list[str] = []
    for data in frames:
        image = _decode(caller, data)
        assessment = assess_face_quality(image, engine.detect(image), policy=quality_policy(values))
        if assessment.accepted:
            rank = (min(assessment.scores.values()), sum(assessment.scores.values()))
            if best is None or rank > best[0]:
                best = (rank, image, assessment)
        else:
            reasons.extend(code for code in assessment.reason_codes if code not in UNVERIFIED_REASONS)
    if best is None:
        raise refuse(caller, 422, "POOR_QUALITY", MESSAGES["POOR_QUALITY"], reason_codes=sorted(set(reasons)))
    embedding = engine.embed(best[1], best[2].detection)
    stamp = now()
    row.template_model = _model_id(embedding)
    row.template_ciphertext, row.template_key_version = cipher.seal(serialize_embedding(embedding), _template_context(row))
    row.enrollment_status, row.enrolled_at = "ENROLLED", stamp
    row.enrollment_expires_at = stamp + timedelta(days=values.sandbox_enrollment_days)
    row.consent_purpose, row.consent_notice_version = CONSENT_PURPOSE, NOTICE_VERSION
    row.consent_granted_at, row.consent_withdrawn_at = stamp, None
    row.revoked_at = row.revoked_by = row.revocation_reason = None
    audit(portal.db, partner_id, "PARTNER_USER", portal.actor.actor_id, "FACE_ENROLLMENT_CREATED", request=portal.request,
          environment="SANDBOX", target_type="face_mock_identity", target_id=row.id, purpose=CONSENT_PURPOSE,
          notice_version=NOTICE_VERSION)
    return identity_view(row)


def revoke_mock(db: Session, row: PartnerFaceIdentity, actor_id: str, reason: str) -> None:
    """Withdraw consent and destroy the template immediately; the person is excluded from every search."""
    stamp = now()
    row.template_ciphertext = row.template_key_version = row.template_model = None
    if row.enrollment_status not in ("DELETION_REQUESTED", "DELETED"):
        row.enrollment_status = "REVOKED"
    row.revoked_at, row.revoked_by, row.revocation_reason = stamp, actor_id, reason[:300]
    if row.consent_granted_at and row.consent_withdrawn_at is None:
        row.consent_withdrawn_at = stamp


def revoke(portal, identity_id: UUID, reason: str) -> dict:
    partner_id = _require_sandbox_enroll(portal)
    row = _mock(portal.db, partner_id, identity_id, lock=True)
    revoke_mock(portal.db, row, portal.actor.actor_id, reason)
    audit(portal.db, partner_id, "PARTNER_USER", portal.actor.actor_id, "FACE_ENROLLMENT_REVOKED", request=portal.request,
          environment="SANDBOX", target_type="face_mock_identity", target_id=row.id)
    return identity_view(row)


def request_deletion(portal, identity_id: UUID) -> dict:
    partner_id = _require_sandbox_enroll(portal)
    row = _mock(portal.db, partner_id, identity_id, lock=True)
    if row.enrollment_status == "DELETED":
        raise HTTPException(409, detail="This identity is already deleted.")
    revoke_mock(portal.db, row, portal.actor.actor_id, "DELETION_REQUESTED")
    row.enrollment_status, row.deletion_requested_at = "DELETION_REQUESTED", now()
    row.deletion_requested_by = portal.actor.actor_id
    audit(portal.db, partner_id, "PARTNER_USER", portal.actor.actor_id, "FACE_DELETION_REQUESTED", request=portal.request,
          environment="SANDBOX", target_type="face_mock_identity", target_id=row.id)
    return identity_view(row)


def complete_deletion(db: Session, row: PartnerFaceIdentity, actor_id: str) -> None:
    """Erase names and template; keep a biometric-free tombstone (reference, dates) for the audit trail."""
    revoke_mock(db, row, actor_id, "DELETED")
    row.full_name_km, row.full_name_en, row.name_variants = "[deleted]", None, []
    row.enrollment_status, row.deleted_at = "DELETED", now()


# --- Retention ---

def purge(db: Session, values: RecognitionSettings) -> dict:
    """Expired probes, sessions past retention, and expired sandbox enrollments (platform scope)."""
    stamp = now()
    probes = db.execute(sa.update(PartnerFaceSession).where(PartnerFaceSession.probe_ciphertext.is_not(None),
                                                            PartnerFaceSession.expires_at <= stamp)
                        .values(status="EXPIRED", probe_ciphertext=None, probe_key_version=None,
                                error_code="SESSION_EXPIRED")).rowcount or 0
    sessions = db.execute(sa.delete(PartnerFaceSession).where(
        PartnerFaceSession.created_at < stamp - timedelta(days=values.session_retention_days))).rowcount or 0
    expired = 0
    for row in db.scalars(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.enrollment_status == "ENROLLED",
                                                               PartnerFaceIdentity.enrollment_expires_at <= stamp)):
        revoke_mock(db, row, "system:retention", "ENROLLMENT_EXPIRED")
        expired += 1
    return {"probes_cleared": probes, "sessions_deleted": sessions, "enrollments_expired": expired}


# --- Superadmin views ---

def partner_names(db: Session) -> dict[UUID, str]:
    return dict(db.execute(sa.select(Partner.id, Partner.company_name)).all())


def production_environments(db: Session) -> list[PartnerEnvironment]:
    return list(db.scalars(sa.select(PartnerEnvironment).where(PartnerEnvironment.environment == "PRODUCTION")))


def production_enrollments(state, organizations: list[tuple[UUID, UUID]]) -> list[dict]:
    """Metadata of consented production enrollments (existing face-identity tables). Never templates."""
    from kyc.db.models import FaceConsent, FaceEnrollment, FaceSubject
    from kyc.db.session import set_tenant
    service = state.face_identity
    items = []
    for partner_id, organization_id in organizations:
        try:
            with service.factory() as db, db.begin():
                set_tenant(db, organization_id)
                rows = db.execute(sa.select(FaceEnrollment, FaceSubject, FaceConsent).join(FaceSubject, sa.and_(
                    FaceSubject.organization_id == FaceEnrollment.organization_id, FaceSubject.id == FaceEnrollment.subject_id))
                    .join(FaceConsent, sa.and_(FaceConsent.organization_id == FaceEnrollment.organization_id,
                                               FaceConsent.id == FaceEnrollment.consent_id))
                    .where(FaceEnrollment.organization_id == organization_id)
                    .order_by(FaceEnrollment.created_at.desc()).limit(500)).all()
                for enrollment, subject, consent in rows:
                    items.append({"id": enrollment.id, "partner_id": partner_id, "environment": "PRODUCTION",
                                  "kyc_reference": str(subject.kyc_session_id), "enrollment_status": enrollment.status,
                                  "consent": {"granted_at": aware(consent.created_at), "withdrawn_at": aware(consent.withdrawn_at),
                                              "purpose": consent.purpose, "notice_version": consent.notice_version},
                                  "enrolled_at": aware(enrollment.created_at), "enrollment_expires_at": aware(enrollment.expires_at),
                                  "has_template": enrollment.status == "ACTIVE", "synthetic": False})
        except Exception:  # noqa: BLE001 - the biometric service may be unconfigured; sandbox data still shows
            continue
    return items


def revoke_production(state, organization_id: UUID, enrollment_id: UUID) -> bool:
    from kyc.db.models import FaceEnrollment
    from kyc.db.session import set_tenant
    service = state.face_identity
    with service.factory() as db, db.begin():
        set_tenant(db, organization_id)
        enrollment = db.scalar(sa.select(FaceEnrollment).where(FaceEnrollment.organization_id == organization_id,
                                                               FaceEnrollment.id == enrollment_id).with_for_update())
        if enrollment is None:
            return False
        if enrollment.status in ("ACTIVE", "DUPLICATE_REVIEW"):
            service.revoke(db, enrollment, "ADMIN_REVOCATION")
    return True



# --- From the person's own KYC (they agree on the verification page) ---

KYC_STATUS = {"VERIFIED": "VERIFIED", "REJECTED": "REJECTED"}  # anything else is still PENDING


def _kyc_reference(session_id: UUID) -> str:
    return "KYC-" + session_id.hex[:12].upper()


def kyc_offer(organization: Organization | None, workflow: dict, linked: bool = False) -> dict:
    """What the verification page may offer at the end. Sandbox partner environments only for now: production
    recognition uses the separate face-identity service and is not open to partners yet."""
    available = bool(workflow.get("offer_face_recognition")) and organization is not None \
        and organization.partner_id is not None and organization.environment == "SANDBOX"
    return {"available": available, "agreed": linked if available else False,
            "notice_version": NOTICE_VERSION if available else None}


def _kyc_values(db: Session, record, field_cipher, names: tuple[str, ...]) -> dict:
    from kyc.db.models import DocumentField, IdentityDocument
    if field_cipher is None:
        return {}
    document = db.scalar(sa.select(IdentityDocument).where(IdentityDocument.organization_id == record.organization_id,
                                                           IdentityDocument.session_id == record.id).limit(1))
    if document is None:
        return {}
    values = {}
    for field in db.scalars(sa.select(DocumentField).where(DocumentField.organization_id == record.organization_id,
                                                           DocumentField.document_id == document.id,
                                                           DocumentField.field_name.in_(names))):
        if field.normalized_value_ciphertext is not None:
            context = f"field/{record.organization_id}/{record.id}/{document.id}/{field.field_name}/normalized"
            values[field.field_name] = field_cipher.open(field.normalized_value_ciphertext, field.key_version, context)
    return values


def _kyc_names(db: Session, record, field_cipher) -> tuple[str | None, str | None]:
    values = _kyc_values(db, record, field_cipher, ("full_name", "full_name_local"))
    return values.get("full_name_local"), values.get("full_name")


def linked_identity(db: Session, partner_id: UUID, session_id: UUID) -> PartnerFaceIdentity | None:
    return db.scalar(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == partner_id,
                                                          PartnerFaceIdentity.kyc_session_id == session_id))


def agree_from_kyc(db: Session, request: Request, organization: Organization, record, agree: bool, notice_version: str) -> dict:
    """The person agreed (or declined) on the verification page to be recognized by this partner from their own
    KYC selfie. Nothing is created without a clear yes. The selfie template is copied, re-sealed for recognition;
    no photo is kept. The person is only searchable while their KYC is VERIFIED."""
    from kyc.db.models import AuditLog, BiometricTemplate
    from kyc.services.biometrics import _template_context as kyc_template_context
    state = request.app.state
    partner_id = organization.partner_id
    if not agree:
        db.add(AuditLog(organization_id=organization.id, session_id=record.id, actor_id="END_USER",
                        action="FACE_RECOGNITION_DECLINED", request_id=request.state.request_id,
                        from_status=record.status.value, to_status=record.status.value, reason_codes=["FACE_RECOGNITION_DECLINED"],
                        event_metadata={}))
        return {"agreed": False}
    if notice_version != NOTICE_VERSION:
        raise HTTPException(422, detail="Agree to the current notice.")
    if record.status.value not in ("VERIFIED", "MANUAL_REVIEW", "PROCESSING") or record.erased_at:
        raise HTTPException(409, detail="Face recognition can be turned on after a completed verification only.")
    template = db.scalar(sa.select(BiometricTemplate).where(
        BiometricTemplate.organization_id == organization.id, BiometricTemplate.session_id == record.id,
        BiometricTemplate.source == "LIVE_SELFIE", BiometricTemplate.delete_after > now())
        .order_by(BiometricTemplate.created_at.desc()).limit(1))
    cipher = state.biometric_cipher
    if template is None or cipher is None:
        raise HTTPException(409, detail="Your selfie is not ready yet. Try again in a moment.")
    embedding = deserialize_embedding(cipher.open(template.template_ciphertext, template.key_version,
                                                  kyc_template_context(record, template.id, "LIVE_SELFIE", template)))
    khmer, english = _kyc_names(db, record, getattr(state, "field_cipher", None))
    values, _ = load_settings(db, partner_id)
    set_partner(db, partner_id)
    row = linked_identity(db, partner_id, record.id)
    if row is None:
        row = PartnerFaceIdentity(partner_id=partner_id, environment="SANDBOX", kyc_reference=_kyc_reference(record.id),
                                  kyc_session_id=record.id, organization_id=organization.id)
        db.add(row)
    elif row.enrollment_status in ("DELETION_REQUESTED", "DELETED"):
        raise HTTPException(409, detail="Face recognition was removed for this verification.")
    khmer = khmer_names.normalize_khmer(khmer) if khmer else None
    row.full_name_km = khmer or english or "—"
    row.full_name_en = english
    row.name_variants = [name for name in khmer_names.variants(row.full_name_km, english, []) if name not in (row.full_name_km, english)] \
        if khmer else []
    row.kyc_status = KYC_STATUS.get(record.status.value, "PENDING")
    db.flush()
    stamp = now()
    row.template_model = _model_id(embedding)
    row.template_ciphertext, row.template_key_version = cipher.seal(serialize_embedding(embedding), _template_context(row))
    row.enrollment_status, row.enrolled_at = "ENROLLED", stamp
    row.enrollment_expires_at = stamp + timedelta(days=values.sandbox_enrollment_days)
    row.consent_purpose, row.consent_notice_version = CONSENT_PURPOSE, NOTICE_VERSION
    row.consent_granted_at, row.consent_withdrawn_at = stamp, None
    row.revoked_at = row.revoked_by = row.revocation_reason = None
    db.add(AuditLog(organization_id=organization.id, session_id=record.id, actor_id="END_USER",
                    action="FACE_RECOGNITION_AGREED", request_id=request.state.request_id,
                    from_status=record.status.value, to_status=record.status.value, reason_codes=["FACE_RECOGNITION_AGREED"],
                    event_metadata={"notice_version": NOTICE_VERSION, "purpose": CONSENT_PURPOSE}))
    audit(db, partner_id, "SYSTEM", "verification-page", "FACE_ENROLLMENT_CREATED", request=request, environment="SANDBOX",
          target_type="face_mock_identity", target_id=row.id, source="KYC_SELFIE", purpose=CONSENT_PURPOSE,
          notice_version=NOTICE_VERSION)
    return {"agreed": True}


def sync_from_kyc(db: Session, partner_id: UUID) -> None:
    """Identities that came from a KYC follow that KYC: verified → searchable, still in review → pending,
    rejected or erased → not searchable."""
    from kyc.db.models import KYCSession
    from kyc.db.session import set_tenant
    rows = db.scalars(sa.select(PartnerFaceIdentity).where(PartnerFaceIdentity.partner_id == partner_id,
                                                           PartnerFaceIdentity.kyc_session_id.is_not(None),
                                                           PartnerFaceIdentity.organization_id.is_not(None),
                                                           PartnerFaceIdentity.enrollment_status != "DELETED")).all()
    for row in rows:
        set_tenant(db, row.organization_id)
        record = db.scalar(sa.select(KYCSession).where(KYCSession.organization_id == row.organization_id,
                                                       KYCSession.id == row.kyc_session_id))
        status = "REJECTED" if record is None or record.erased_at else KYC_STATUS.get(record.status.value, "PENDING")
        if row.kyc_status != status:
            row.kyc_status = status
    set_partner(db, partner_id)
