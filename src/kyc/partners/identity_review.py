"""OPS identity verification review (`/api/admin/identity/*`): level one of the two-level KYC review.

OPS Superadmins (platform admins with a reviewing role) work the identity verification queues across every
partner environment, open the evidence of one case (OCR and document checks, face comparison, liveness, risk
trace, images), take or assign the case, and record the identity decision: approve, reject or request
resubmission. Decisions go through the same guarded review engine as organization reviewers
(`kyc.services.review`): the reviewer must have seen the current case version, cannot approve missing or
failed required evidence, and every view and decision is audited.

The note is encrypted and stays inside OPS: partners receive the status and the fixed reason code only,
through the API, webhooks and their portal. Partner acceptance (level two) is read-only here.
"""

from datetime import datetime, timezone
import math
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from kyc.core.errors import error_response
from kyc.db.models import AuditLog, KYCSession, ManualReview, RiskAssessmentRecord, VerificationReviewTask
from kyc.db.partner_models import Partner, PartnerEnvironment, PlatformAdmin
from kyc.domain.enums import IdentityVerificationStatus as IV, SessionStatus
from kyc.partners import service
from kyc.partners.auth import Superadmin
from kyc.partners.context import enter_environment
from kyc.review.access import REASONS, SUPERADMIN_PERMISSIONS, ReviewerContext
from kyc.services import identity_status, review

router = APIRouter(prefix="/api/admin/identity", tags=["identity verification review"])

Page = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]
Environment = Literal["SANDBOX", "PRODUCTION"]
# QUEUE: still with the person or the engine (PENDING + PROCESSING); the rest are identity statuses.
View = Literal["QUEUE", "MANUAL_REVIEW", "VERIFIED", "REJECTED", "RESUBMISSION_REQUIRED", "EXPIRED", "ALL"]
VIEW_STATUSES = {"QUEUE": (IV.PENDING, IV.PROCESSING), "ALL": tuple(IV)} | {
    value.value: (value,) for value in IV if value not in (IV.PENDING, IV.PROCESSING)}

# Platform admin roles: who may decide identity verification, and who may only look.
DECIDING_ROLES = frozenset({"SUPERADMIN", "REVIEWER"})
ROLE_PERMISSIONS = {"SUPERADMIN": SUPERADMIN_PERMISSIONS, "REVIEWER": SUPERADMIN_PERMISSIONS,
                    "COMPLIANCE": SUPERADMIN_PERMISSIONS - {"DECIDE"}}
REVIEW_ACTIONS = ("REVIEW_CASE_VIEWED", "REVIEW_IMAGE_VIEWED", "REVIEW_DECISION", "REVIEW_APPROVAL_BLOCKED",
                  "REVIEW_OWN_SESSION_REFUSED", "REVIEW_ACCESS_DENIED", "REVIEW_ASSIGNED", "REVIEW_UNASSIGNED",
                  "PARTNER_ACCEPTANCE_DECIDED")
TASK_STATUS = {"APPROVE": "APPROVED", "REJECT": "REJECTED", "REQUEST_RECAPTURE": "RECAPTURE_REQUESTED"}
OPEN_TASK = ("OPEN", "ASSIGNED")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IdentityDecision(Strict):
    action: Literal["APPROVE", "REJECT", "REQUEST_RECAPTURE"] = Field(
        description="APPROVE (VERIFIED), REJECT (REJECTED) or REQUEST_RECAPTURE (RESUBMISSION_REQUIRED).")
    reason_code: str = Field(min_length=3, max_length=80, pattern=r"^[A-Z_]+$")
    note: str = Field(min_length=5, max_length=1000, description="Internal OPS note; encrypted, never shown to partners.")
    expected_version: int = Field(ge=1, description="The case version you reviewed.")


class Assignment(Strict):
    assignee_id: UUID | None = Field(default=None, description="A reviewing platform admin; null releases the case.")


# --- helpers ---------------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _admin_row(admin) -> PlatformAdmin:
    return admin.db.get(PlatformAdmin, admin.actor.admin_id)


def _permissions(admin) -> frozenset[str]:
    return ROLE_PERMISSIONS.get(_admin_row(admin).role, frozenset({"VIEW_CASE"}))


def _require(admin, permission: str) -> None:
    if permission not in _permissions(admin):
        admin.request.state.security_reason = "IDENTITY_REVIEW_PERMISSION_DENIED"
        raise HTTPException(403, detail="Your platform role does not allow this identity review action.")


def _reviewer(admin, organization_id: UUID) -> ReviewerContext:
    row = _admin_row(admin)
    return ReviewerContext(organization_id, row.id, row.full_name, row.role, _permissions(admin), actor_kind="platform_admin")


def _targets(db, environment: str | None = None, partner_id: UUID | None = None):
    query = sa.select(PartnerEnvironment, Partner).join(Partner, Partner.id == PartnerEnvironment.partner_id)
    if environment:
        query = query.where(PartnerEnvironment.environment == environment)
    if partner_id:
        query = query.where(PartnerEnvironment.partner_id == partner_id)
    return list(db.execute(query.order_by(Partner.company_name, PartnerEnvironment.environment)).all())


def _locate(admin, session_id: UUID) -> tuple[PartnerEnvironment, Partner]:
    """The partner environment holding this session (each is read inside its own tenant context)."""
    for env, partner in _targets(admin.db):
        enter_environment(admin.db, env.organization_id)
        if admin.db.scalar(sa.select(KYCSession.id).where(KYCSession.organization_id == env.organization_id,
                                                          KYCSession.id == session_id)):
            return env, partner
    raise HTTPException(404, detail="Verification not found.")


def _admin_names(db) -> dict[str, str]:
    return {f"platform_admin:{row.id}": row.full_name for row in db.scalars(sa.select(PlatformAdmin))}


def _task(db, record: KYCSession, lock: bool = False) -> VerificationReviewTask | None:
    query = sa.select(VerificationReviewTask).where(VerificationReviewTask.organization_id == record.organization_id,
                                                    VerificationReviewTask.session_id == record.id)
    return db.scalar(query.with_for_update() if lock else query)


def _assignment(task: VerificationReviewTask | None, names: dict[str, str], record: KYCSession) -> dict | None:
    # A task left over from an earlier review round does not hold a case that is back in review.
    if task is None or task.assigned_to_admin_id is None or task.status not in OPEN_TASK \
            or record.status != SessionStatus.MANUAL_REVIEW:
        return None
    return {"admin_id": task.assigned_to_admin_id, "name": names.get(f"platform_admin:{task.assigned_to_admin_id}"),
            "assigned_at": service.aware(task.assigned_at)}


def _tenant_audit(db, record: KYCSession, actor_id: str, request_id, action: str, **metadata) -> None:
    db.add(AuditLog(organization_id=record.organization_id, session_id=record.id, actor_id=actor_id, action=action,
                    request_id=request_id, from_status=record.status.value, to_status=record.status.value,
                    reason_codes=[action], event_metadata={"version": record.version, **metadata}))


def _item(db, record: KYCSession, env: PartnerEnvironment, partner: Partner, task, names: dict, now: datetime) -> dict:
    assessment = db.scalar(sa.select(RiskAssessmentRecord).where(
        RiskAssessmentRecord.organization_id == record.organization_id, RiskAssessmentRecord.session_id == record.id)
        .order_by(RiskAssessmentRecord.created_at.desc()).limit(1))
    in_review = record.status == SessionStatus.MANUAL_REVIEW
    return {"id": record.id, "partner": {"id": partner.id, "company_name": partner.company_name},
            "environment": env.environment, "country": record.country, "document_type": record.expected_document_type,
            "verification_level": record.verification_level, "session_status": record.status,
            **identity_status.fields(db, record),
            "risk_reason_codes": list(assessment.reason_codes) if assessment else [],
            "assignment": _assignment(task, names, record),
            "waiting_minutes": int((now - service.aware(record.updated_at)).total_seconds() // 60) if in_review else None,
            "created_at": service.aware(record.created_at), "updated_at": service.aware(record.updated_at),
            "erased": record.erased_at is not None}


# --- queues and registries -------------------------------------------------------------------

@router.get("/reviewers")
def reviewers(admin: Superadmin):
    """Platform admins who can be assigned identity reviews."""
    rows = admin.db.scalars(sa.select(PlatformAdmin).where(PlatformAdmin.active.is_(True),
                                                           PlatformAdmin.role.in_(DECIDING_ROLES))
                            .order_by(PlatformAdmin.full_name)).all()
    me = _admin_row(admin)
    return {"me": {"id": me.id, "role": me.role, "permissions": sorted(_permissions(admin))},
            "decision_options": {action: list(codes) for action, codes in REASONS.items()},
            "items": [{"id": row.id, "full_name": row.full_name, "email": row.email, "role": row.role} for row in rows]}


@router.get("/verifications")
def verifications(admin: Superadmin, view: View = "MANUAL_REVIEW", environment: Environment | None = None,
                  partner_id: UUID | None = None, assigned: Literal["ANY", "ME", "UNASSIGNED"] = "ANY",
                  page: Page = 1, page_size: PageSize = 25):
    """Identity verification queue (QUEUE), manual review queue (MANUAL_REVIEW), verified customer registry
    (VERIFIED), rejected applications (REJECTED), resubmission requests (RESUBMISSION_REQUIRED), EXPIRED or ALL.

    The manual review queue lists the oldest case first; every other view the newest change first. Items carry
    workflow metadata and the separate statuses only; open a case for its evidence.
    """
    _require(admin, "VIEW_CASE")
    db, now = admin.db, _now()
    statuses = VIEW_STATUSES[view]
    names = _admin_names(db)
    window = page * page_size
    total, merged = 0, []
    counts = {value.value: 0 for value in IV}
    unassigned_in_review = 0
    task_open = sa.and_(VerificationReviewTask.organization_id == KYCSession.organization_id,
                        VerificationReviewTask.session_id == KYCSession.id,
                        VerificationReviewTask.status.in_(OPEN_TASK),
                        VerificationReviewTask.assigned_to_admin_id.is_not(None))
    for env, partner in _targets(db, environment, partner_id):
        enter_environment(db, env.organization_id)
        scope = [KYCSession.organization_id == env.organization_id]
        for status, count in db.execute(sa.select(KYCSession.status, sa.func.count()).where(*scope)
                                        .group_by(KYCSession.status)).all():
            counts[identity_status.derive(status, None).value] += count
        resubmission = db.scalar(sa.select(sa.func.count()).select_from(KYCSession).where(
            *scope, identity_status.identity_filter(IV.RESUBMISSION_REQUIRED))) or 0
        counts[IV.PENDING.value] -= resubmission
        counts[IV.RESUBMISSION_REQUIRED.value] += resubmission
        unassigned_in_review += db.scalar(sa.select(sa.func.count()).select_from(KYCSession).where(
            *scope, KYCSession.status == SessionStatus.MANUAL_REVIEW, ~sa.exists().where(task_open))) or 0

        query = sa.select(KYCSession).where(*scope, sa.or_(*(identity_status.identity_filter(value) for value in statuses)))
        if assigned == "ME":
            query = query.where(KYCSession.status == SessionStatus.MANUAL_REVIEW, sa.exists().where(
                task_open, VerificationReviewTask.assigned_to_admin_id == admin.actor.admin_id))
        elif assigned == "UNASSIGNED":
            query = query.where(~sa.exists().where(task_open) | (KYCSession.status != SessionStatus.MANUAL_REVIEW))
        total += db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
        oldest = view == "MANUAL_REVIEW"
        order = (KYCSession.updated_at.asc(), KYCSession.id.asc()) if oldest else (KYCSession.updated_at.desc(), KYCSession.id.desc())
        rows = db.scalars(query.order_by(*order).limit(window)).all()
        tasks = {row.session_id: row for row in db.scalars(sa.select(VerificationReviewTask).where(
            VerificationReviewTask.organization_id == env.organization_id,
            VerificationReviewTask.session_id.in_([row.id for row in rows])))} if rows else {}
        merged.extend(_item(db, row, env, partner, tasks.get(row.id), names, now) for row in rows)
    merged.sort(key=lambda item: (item["updated_at"], str(item["id"])), reverse=view != "MANUAL_REVIEW")
    start = (page - 1) * page_size
    return {"view": view, "total": total, "page": page, "page_size": page_size,
            "pages": max(math.ceil(total / page_size), 1), "counts": counts,
            "unassigned_in_review": unassigned_in_review, "items": merged[start:start + page_size]}


# --- one case --------------------------------------------------------------------------------

@router.get("/verifications/{session_id}")
def case(session_id: UUID, admin: Superadmin):
    """The full evidence of one case for identity review (viewing is audited in the partner tenant's log)."""
    _require(admin, "VIEW_CASE")
    env, partner = _locate(admin, session_id)
    state = admin.request.app.state
    reviewer = _reviewer(admin, env.organization_id)
    names = _admin_names(admin.db)
    body = review.case(admin.db, reviewer, session_id, state.field_cipher, admin.request_id, reviewer_names=names)
    record = admin.db.get(KYCSession, session_id)
    if "DECIDE" not in reviewer.permissions:
        body["decision_options"] = {}
    return body | {"partner": {"id": partner.id, "company_name": partner.company_name}, "environment": env.environment,
                   "identity": identity_status.fields(admin.db, record),
                   "assignment": _assignment(_task(admin.db, record), names, record)}


@router.get("/verifications/{session_id}/images/{image_id}")
def case_image(session_id: UUID, image_id: UUID, admin: Superadmin):
    """A retained document photo or selfie of the case (audited; never cached)."""
    _require(admin, "VIEW_IMAGES")
    env, _ = _locate(admin, session_id)
    return review.image(admin.db, _reviewer(admin, env.organization_id), session_id, image_id,
                        admin.request.app.state.capture_store, admin.request_id)


@router.post("/verifications/{session_id}/assign")
def assign(session_id: UUID, body: Assignment, admin: Superadmin):
    """Assign a case in manual review to a reviewing platform admin, or release it (audited)."""
    _require(admin, "DECIDE")
    env, partner = _locate(admin, session_id)
    db = admin.db
    if body.assignee_id is not None:
        assignee = db.get(PlatformAdmin, body.assignee_id)
        if assignee is None or not assignee.active or assignee.role not in DECIDING_ROLES:
            raise HTTPException(422, detail="assignee_id: not an active reviewing platform admin.")
    record = db.scalar(sa.select(KYCSession).where(KYCSession.organization_id == env.organization_id,
                                                   KYCSession.id == session_id).with_for_update())
    if record.status != SessionStatus.MANUAL_REVIEW or record.erased_at is not None:
        return error_response(409, "CASE_NOT_IN_REVIEW",
                              f"Only cases in manual review can be assigned; this one is {record.status.value}.")
    task, now = _task(db, record, lock=True), _now()
    if task is None:
        task = VerificationReviewTask(organization_id=record.organization_id, session_id=record.id,
                                      partner_id=partner.id, status="OPEN")
        db.add(task)
    elif task.status not in OPEN_TASK:
        # A new review round (the case came back after resubmission): start the task afresh.
        task.status, task.first_decision, task.first_reason_code = "OPEN", None, None
        task.first_decided_by, task.first_decided_at = None, None
    previous = task.assigned_to_admin_id if task.status == "ASSIGNED" else None
    task.assigned_to_admin_id = body.assignee_id
    task.assigned_at = now if body.assignee_id else None
    task.status = "ASSIGNED" if body.assignee_id else "OPEN"
    action = "REVIEW_ASSIGNED" if body.assignee_id else "REVIEW_UNASSIGNED"
    _tenant_audit(db, record, admin.actor.actor_id, admin.request_id, action,
                  assignee=str(body.assignee_id) if body.assignee_id else None,
                  previous_assignee=str(previous) if previous else None)
    db.flush()
    return {"session_id": record.id, "assignment": _assignment(task, _admin_names(db), record)}


@router.post("/verifications/{session_id}/decision")
def decide(session_id: UUID, body: IdentityDecision, admin: Superadmin):
    """Record the OPS identity verification decision. The partner receives the new identity status and the
    reason code (API, webhook, portal), never the note. Partner acceptance is not changed."""
    _require(admin, "DECIDE")
    env, partner = _locate(admin, session_id)
    db, state = admin.db, admin.request.app.state
    record = db.get(KYCSession, session_id)
    task = _task(db, record, lock=True)
    if (task is not None and task.status == "ASSIGNED" and task.assigned_to_admin_id not in (None, admin.actor.admin_id)
            and record.status == SessionStatus.MANUAL_REVIEW):
        return error_response(409, "ASSIGNED_TO_ANOTHER_REVIEWER",
                              "Another reviewer is assigned to this case. Reassign it to yourself first.")
    result = review.decide(db, _reviewer(admin, env.organization_id), session_id, body.action, body.reason_code, body.note,
                           body.expected_version, state.field_cipher, state.assessor.policy, admin.request_id,
                           state.settings.session_ttl_seconds)
    if isinstance(result, JSONResponse):
        return result
    now = _now()
    if task is None:
        task = VerificationReviewTask(organization_id=record.organization_id, session_id=record.id, partner_id=partner.id)
        db.add(task)
    task.status = TASK_STATUS[body.action]
    task.assigned_to_admin_id = task.assigned_to_admin_id or admin.actor.admin_id
    task.assigned_at = task.assigned_at or now
    task.first_decision, task.first_reason_code = body.action, body.reason_code
    task.first_decided_by, task.first_decided_at = admin.actor.actor_id, now
    status = identity_status.identity_status(db, record)
    # Shown to the partner in their audit log: status and reason code only, never the note.
    service.audit(db, partner.id, "PLATFORM_ADMIN", admin.actor.actor_id, "IDENTITY_VERIFICATION_DECIDED",
                  request=admin.request, environment=env.environment, target_type="verification", target_id=record.id,
                  decision=body.action, reason_code=body.reason_code, identity_verification_status=status.value)
    db.flush()
    return result | {"identity_verification_status": status.value, "environment": env.environment,
                     "partner": {"id": partner.id, "company_name": partner.company_name}}


# --- history and audit -----------------------------------------------------------------------

@router.get("/history")
def history(admin: Superadmin, environment: Environment | None = None, partner_id: UUID | None = None,
            reviewer: Literal["ANY", "ME"] = "ANY", page: Page = 1, page_size: PageSize = 50):
    """Every identity review decision, newest first: who decided, the action and its reason code."""
    _require(admin, "VIEW_CASE")
    db, names = admin.db, _admin_names(admin.db)
    window, total, merged = page * page_size, 0, []
    for env, partner in _targets(db, environment, partner_id):
        enter_environment(db, env.organization_id)
        query = sa.select(ManualReview).where(ManualReview.organization_id == env.organization_id)
        if reviewer == "ME":
            query = query.where(ManualReview.reviewer_id == admin.actor.actor_id)
        total += db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
        for row in db.scalars(query.order_by(ManualReview.created_at.desc()).limit(window)):
            merged.append({"id": row.id, "session_id": row.session_id, "action": row.action, "reason_code": row.reason_code,
                           "reviewer": names.get(row.reviewer_id) or ("OPS Superadmin" if row.reviewer_id.startswith(
                               "platform_admin:") else "Organization reviewer"),
                           "reviewer_type": "PLATFORM_ADMIN" if row.reviewer_id.startswith("platform_admin:") else "ORGANIZATION_REVIEWER",
                           "case_version_seen": row.session_version, "decided_at": service.aware(row.created_at),
                           "partner": {"id": partner.id, "company_name": partner.company_name},
                           "environment": env.environment})
    merged.sort(key=lambda item: (item["decided_at"], str(item["id"])), reverse=True)
    start = (page - 1) * page_size
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "items": merged[start:start + page_size]}


@router.get("/audit")
def audit_log(admin: Superadmin, environment: Environment | None = None, partner_id: UUID | None = None,
              session_id: UUID | None = None, page: Page = 1, page_size: PageSize = 50):
    """Review audit log: case and image views, assignments, decisions, refusals and partner acceptance decisions."""
    _require(admin, "VIEW_CASE")
    db, names = admin.db, _admin_names(admin.db)
    window, total, merged = page * page_size, 0, []
    for env, partner in _targets(db, environment, partner_id):
        enter_environment(db, env.organization_id)
        query = sa.select(AuditLog).where(AuditLog.organization_id == env.organization_id, AuditLog.action.in_(REVIEW_ACTIONS))
        if session_id:
            query = query.where(AuditLog.session_id == session_id)
        total += db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
        for row in db.scalars(query.order_by(AuditLog.created_at.desc()).limit(window)):
            metadata = {key: value for key, value in (row.event_metadata or {}).items() if key != "note"}
            merged.append({"id": row.id, "at": service.aware(row.created_at), "action": row.action,
                           "actor": names.get(row.actor_id, row.actor_id), "session_id": row.session_id,
                           "from_status": row.from_status, "to_status": row.to_status, "reason_codes": row.reason_codes,
                           "details": metadata, "partner": {"id": partner.id, "company_name": partner.company_name},
                           "environment": env.environment})
    merged.sort(key=lambda item: (item["at"], str(item["id"])), reverse=True)
    start = (page - 1) * page_size
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "items": merged[start:start + page_size]}
