"""Verification management in the partner portal: sessions, lifecycle vs final decision,
9-tab evidence inspection, PDF/JSON reports, non-destructive retry attempts, cancellation, and support issues.

Lists carry workflow metadata only (reference, application, lifecycle status, decision, failure reasons).
Identity data and raw face similarity scores appear only with `verifications:report`, and every
report download is recorded in the partner's audit log.
"""

from datetime import date, datetime, time, timedelta, timezone
import math
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from kyc.api.dependencies import TenantContext
from kyc.api.schemas import SessionCreate
from kyc.db.models import (Application, AuditLog, BarcodeResult, DocumentCheck, DocumentField, DocumentImage, FaceComparison,
                           FaceQualityCheck, FraudSignal, IdentityDocument, KYCSession, LivenessCheck, ManualReview,
                           MRZResult, NFCResult, PartnerAcceptanceDecision, RiskAssessmentRecord, SelfieCapture,
                           VerificationAttempt, VerificationBinding, WebhookDelivery)
from kyc.db.partner_models import PartnerApiLog, PartnerAuditLog, PlatformNotification, SupportIssue
from kyc.domain.enums import (DocumentType, IdentityVerificationStatus as IV, PartnerAcceptanceStatus as PA,
                              SessionStatus)
from kyc.domain.state_machine import Event, TERMINAL_STATUSES
from kyc.partners.context import enter_environment, set_partner, set_platform
from kyc.partners.pdf import build_verification_pdf
from kyc.partners.service import audit, aware, environment_or_404
from kyc.services import identity_status
from kyc.services.results import build_result, collect_evidence, latest_decision, mask
from kyc.services.sessions import create_session, issue_client_token
from kyc.services.verdict import check_results, final_result, latest_assessment, review_summary, timeline
from kyc.webhooks.outbox import record_transition

STATUS_FILTERS = {"ACTIVE", "FINISHED", "CANCELLED", "TECHNICAL_ERROR", *(value.value for value in SessionStatus)}
FINISHED = (SessionStatus.VERIFIED, SessionStatus.REJECTED, SessionStatus.EXPIRED)
DECIDED_STATUSES = (SessionStatus.VERIFIED, SessionStatus.REJECTED, SessionStatus.MANUAL_REVIEW)


class SupportIssueCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    subject: str = Field(min_length=4, max_length=200)
    category: str = Field(default="VERIFICATION_DISPUTE", pattern=r"^(VERIFICATION_DISPUTE|TECHNICAL_ERROR|BILLING|GENERAL)$")
    description: str = Field(min_length=10, max_length=4000)


# Customer acceptance (level two): the partner's own business decision, never the identity verification.
ACCEPTANCE_REASONS = {
    "APPROVED": ("BUSINESS_REQUIREMENTS_MET", "CUSTOMER_ACCEPTED"),
    "REJECTED": ("BUSINESS_POLICY_NOT_MET", "RISK_APPETITE_EXCEEDED", "PRODUCT_NOT_AVAILABLE", "DUPLICATE_CUSTOMER",
                 "IDENTITY_NOT_VERIFIED", "OTHER"),
    "ON_HOLD": ("ADDITIONAL_INFORMATION_REQUESTED", "INTERNAL_REVIEW_PENDING", "OTHER"),
}


class AcceptanceDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: str = Field(pattern=r"^(APPROVED|REJECTED|ON_HOLD)$",
                        description="ON_HOLD with ADDITIONAL_INFORMATION_REQUESTED asks the customer for more information.")
    reason_code: str = Field(min_length=3, max_length=80, pattern=r"^[A-Z_]+$")
    note: str | None = Field(default=None, min_length=2, max_length=1000,
                             description="Your own note; encrypted and shown only to your team.")
    expected_version: int | None = Field(default=None, ge=1,
                                         description="The verification version you looked at; refused if it changed.")


def _reasons(record: KYCSession, decision, technical_error: bool = False) -> list[str]:
    """Why a verification did not pass: the decision's reason codes, or why it stopped."""
    if record.cancelled_at is not None:
        return ["SESSION_CANCELLED"]
    if technical_error:
        return ["TECHNICAL_ERROR"]
    if record.status == SessionStatus.EXPIRED:
        return ["SESSION_EXPIRED"]
    if decision is not None and decision.result != "PASS":
        return list(decision.reason_codes or [])
    return []


def _lifecycle_status(record: KYCSession, technical_error: bool) -> str:
    if record.cancelled_at is not None:
        return "CANCELLED"
    if technical_error:
        return "TECHNICAL_ERROR"
    if record.status == SessionStatus.EXPIRED:
        return "EXPIRED"
    if record.status in DECIDED_STATUSES:
        return "COMPLETED"
    if record.status == SessionStatus.CREATED:
        return "CREATED"
    return "IN_PROGRESS"


def _final_decision(record: KYCSession, technical_error: bool) -> str:
    if record.cancelled_at is not None or technical_error:
        return "NOT_DECIDED"
    if record.status == SessionStatus.VERIFIED:
        return "PASS"
    if record.status == SessionStatus.MANUAL_REVIEW:
        return "REVIEW"
    if record.status == SessionStatus.REJECTED:
        return "FAIL"
    return "NOT_DECIDED"


def _row(db, record: KYCSession, environment: str, binding: VerificationBinding | None = None,
         app: Application | None = None) -> dict:
    if binding is None:
        binding = db.scalar(sa.select(VerificationBinding).where(
            VerificationBinding.organization_id == record.organization_id,
            VerificationBinding.session_id == record.id))
    if app is None and binding is not None:
        app = db.get(Application, binding.application_id)
    technical_error = bool(binding and binding.technical_error)
    decision = latest_decision(db, record)
    outcome = final_result(db, record)
    lifecycle = _lifecycle_status(record, technical_error)
    final_dec = _final_decision(record, technical_error)
    completed_at = record.completed_at or (record.updated_at if lifecycle in ("COMPLETED", "EXPIRED", "CANCELLED") else None)
    return {
        "id": record.id,
        "reference_id": record.user_id,
        "application_id": binding.application_id if binding else None,
        "application_name": app.name if app else None,
        "environment": environment,
        "country": record.country,
        "document_type": record.expected_document_type,
        "verification_level": record.verification_level,
        "status": record.status,
        "lifecycle_status": lifecycle,
        "final_decision": final_dec,
        "final_result": outcome["final_result"],
        "decision": decision.result if decision else None,
        "failure_reasons": _reasons(record, decision, technical_error),
        "created_at": aware(record.created_at),
        "updated_at": aware(record.updated_at),
        "completed_at": aware(completed_at),
        "erased": record.erased_at is not None,
        "version": record.version,
        # Separate statuses: OPS identity verification and this partner's customer acceptance.
        **identity_status.fields(db, record),
    }


def _day(value: date, end: bool) -> datetime:
    return datetime.combine(value + timedelta(days=1) if end else value, time.min, tzinfo=timezone.utc)


def list_verifications(portal, environment: str, search: str | None, status: str | None, document_type: str | None,
                       date_from: date | None, date_to: date | None, page: int, page_size: int,
                       application_id: UUID | None = None, decision: str | None = None,
                       identity: str | None = None, acceptance: str | None = None) -> dict:
    portal.require("verifications:read")
    if identity and identity not in {value.value for value in IV}:
        raise HTTPException(422, detail="identity_verification_status: unknown status.")
    if acceptance and acceptance not in {value.value for value in PA} | {"PENDING"}:
        raise HTTPException(422, detail="partner_acceptance_status: unknown status.")
    if status and status not in STATUS_FILTERS:
        raise HTTPException(422, detail="status: unknown verification status.")
    if document_type and document_type not in {value.value for value in DocumentType}:
        raise HTTPException(422, detail="document_type: unknown document type.")
    if decision and decision not in {"PASS", "REVIEW", "FAIL", "NOT_DECIDED"}:
        raise HTTPException(422, detail="decision: unknown decision.")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, detail="from must be on or before to.")
    db = portal.db
    env = environment_or_404(db, portal.actor.partner_id, environment)
    enter_environment(db, env.organization_id)
    query = sa.select(KYCSession).where(KYCSession.organization_id == env.organization_id)
    if search:
        term = search.strip()
        try:
            query = query.where(KYCSession.id == UUID(term))
        except ValueError:
            query = query.where(sa.func.lower(KYCSession.user_id).like(f"%{term.lower()}%"))
    if application_id is not None:
        query = query.where(sa.exists(sa.select(VerificationBinding.id).where(
            VerificationBinding.organization_id == env.organization_id,
            VerificationBinding.session_id == KYCSession.id,
            VerificationBinding.application_id == application_id)))
    if status == "ACTIVE":
        query = query.where(KYCSession.status.not_in(FINISHED), KYCSession.cancelled_at.is_(None))
    elif status == "FINISHED":
        query = query.where(KYCSession.status.in_(FINISHED))
    elif status == "CANCELLED":
        query = query.where(KYCSession.cancelled_at.is_not(None))
    elif status == "TECHNICAL_ERROR":
        query = query.where(sa.exists(sa.select(VerificationBinding.id).where(
            VerificationBinding.organization_id == env.organization_id,
            VerificationBinding.session_id == KYCSession.id,
            VerificationBinding.technical_error.is_(True))))
    elif status:
        query = query.where(KYCSession.status == status)
    if decision == "PASS":
        query = query.where(KYCSession.status == SessionStatus.VERIFIED)
    elif decision == "REVIEW":
        query = query.where(KYCSession.status == SessionStatus.MANUAL_REVIEW)
    elif decision == "FAIL":
        query = query.where(KYCSession.status == SessionStatus.REJECTED)
    elif decision == "NOT_DECIDED":
        query = query.where(KYCSession.status.not_in(DECIDED_STATUSES))
    if document_type:
        query = query.where(KYCSession.expected_document_type == document_type)
    if identity:
        query = query.where(identity_status.identity_filter(IV(identity)))
    if acceptance == "PENDING":
        # Pending customer acceptance: identity verified, and no business decision yet (or on hold).
        latest = identity_status.latest_acceptance_sql()
        query = query.where(KYCSession.status == SessionStatus.VERIFIED, sa.or_(latest.is_(None), latest == PA.ON_HOLD.value))
    elif acceptance:
        query = query.where(identity_status.acceptance_filter(PA(acceptance)))
    if date_from:
        query = query.where(KYCSession.created_at >= _day(date_from, False))
    if date_to:
        query = query.where(KYCSession.created_at < _day(date_to, True))
    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(KYCSession.created_at.desc(), KYCSession.id.desc())
                      .limit(page_size).offset((page - 1) * page_size)).all()

    apps = {row.id: row for row in db.scalars(sa.select(Application).where(Application.organization_id == env.organization_id)).all()}
    bindings = {row.session_id: row for row in db.scalars(sa.select(VerificationBinding).where(
        VerificationBinding.organization_id == env.organization_id,
        VerificationBinding.session_id.in_([r.id for r in rows]))).all()} if rows else {}

    counts = dict(db.execute(sa.select(KYCSession.status, sa.func.count()).where(
        KYCSession.organization_id == env.organization_id).group_by(KYCSession.status)).all())
    summary = {"total": sum(counts.values()),
               "verified": counts.get(SessionStatus.VERIFIED, 0), "rejected": counts.get(SessionStatus.REJECTED, 0),
               "manual_review": counts.get(SessionStatus.MANUAL_REVIEW, 0), "expired": counts.get(SessionStatus.EXPIRED, 0)}
    summary["in_progress"] = summary["total"] - sum(summary[key] for key in ("verified", "rejected", "manual_review", "expired"))
    latest = identity_status.latest_acceptance_sql()
    accepted = dict(db.execute(sa.select(sa.func.coalesce(latest, PA.NOT_REVIEWED.value).label("acceptance"), sa.func.count())
                               .select_from(KYCSession).where(KYCSession.organization_id == env.organization_id)
                               .group_by("acceptance")).all())
    summary["acceptance"] = {value.value: accepted.get(value.value, 0) for value in PA}
    summary["pending_acceptance"] = db.scalar(sa.select(sa.func.count()).select_from(KYCSession).where(
        KYCSession.organization_id == env.organization_id, KYCSession.status == SessionStatus.VERIFIED,
        sa.or_(latest.is_(None), latest == PA.ON_HOLD.value))) or 0
    summary["resubmission_required"] = db.scalar(sa.select(sa.func.count()).select_from(KYCSession).where(
        KYCSession.organization_id == env.organization_id, identity_status.identity_filter(IV.RESUBMISSION_REQUIRED))) or 0
    return {"environment": environment, "total": total, "page": page, "page_size": page_size,
            "pages": max(math.ceil(total / page_size), 1), "summary": summary,
            "applications": [{"id": str(app.id), "name": app.name} for app in apps.values()],
            "items": [_row(db, record, environment, bindings.get(record.id),
                           apps.get(bindings[record.id].application_id) if record.id in bindings else None)
                      for record in rows]}


def _record(portal, environment: str, session_id: UUID, lock: bool = False) -> KYCSession:
    db = portal.db
    env = environment_or_404(db, portal.actor.partner_id, environment)
    enter_environment(db, env.organization_id)
    query = sa.select(KYCSession).where(KYCSession.organization_id == env.organization_id,
                                        KYCSession.id == session_id)
    record = db.scalar(query.with_for_update() if lock else query)
    if record is None:
        raise HTTPException(404, detail="Verification not found.")
    return record


def detail(portal, environment: str, session_id: UUID) -> dict:
    portal.require("verifications:read")
    db = portal.db
    record = _record(portal, environment, session_id)
    reveal = "verifications:report" in portal.actor.permissions
    cipher = portal.request.app.state.field_cipher
    result = build_result(db, record, cipher, reveal_identity=reveal)
    evidence = collect_evidence(db, record)
    document = evidence.document
    assessment = latest_assessment(db, record)
    checks_list = check_results(evidence.checks, record.verification_level, assessment)

    # B. Uploads & image quality
    uploads = []
    if document is not None:
        for img in db.scalars(sa.select(DocumentImage).where(
                DocumentImage.organization_id == record.organization_id,
                DocumentImage.document_id == document.id).order_by(DocumentImage.side)):
            uploads.append({"id": str(img.id), "side": img.side, "media_type": img.media_type,
                            "quality_scores": img.quality_scores or {}, "quality_policy_version": img.quality_policy_version,
                            "created_at": aware(img.created_at)})
    selfie = db.scalar(sa.select(SelfieCapture).where(
        SelfieCapture.organization_id == record.organization_id,
        SelfieCapture.session_id == record.id).order_by(SelfieCapture.created_at.desc()))

    # C. OCR Details (Khmer + Latin fields, confidence, warnings; values only if reveal)
    ocr_fields = []
    if document is not None:
        for row in db.scalars(sa.select(DocumentField).where(
                DocumentField.organization_id == record.organization_id,
                DocumentField.document_id == document.id).order_by(DocumentField.field_name)):
            val = None
            if reveal and row.normalized_value_ciphertext is not None and cipher is not None and record.erased_at is None:
                ctx = f"field/{record.organization_id}/{record.id}/{document.id}/{row.field_name}/normalized"
                val = cipher.open(row.normalized_value_ciphertext, row.key_version, ctx)
                if row.field_name == "document_number":
                    val = mask(val)
            ocr_fields.append({
                "field_name": row.field_name,
                "value": val,
                "masked": not reveal or row.field_name == "document_number",
                "confidence": round(row.confidence, 3),
                "source": row.source,
                "side": row.side,
                "flags": list(row.flags or []),
                "uncertain": row.confidence < 0.7 or bool(row.flags),
            })

    # D. Face matching
    comparisons = db.scalars(sa.select(FaceComparison).where(
        FaceComparison.organization_id == record.organization_id,
        FaceComparison.session_id == record.id).order_by(FaceComparison.created_at.desc())).all()
    face_qualities = db.scalars(sa.select(FaceQualityCheck).where(
        FaceQualityCheck.organization_id == record.organization_id,
        FaceQualityCheck.session_id == record.id).order_by(FaceQualityCheck.created_at.desc())).all()
    face_matching = {
        "face_detected": bool(comparisons or any(q.source == "LIVE_SELFIE" for q in face_qualities)),
        "portrait_quality": next(({"result": q.result.value, "metadata": q.evidence_metadata}
                                  for q in face_qualities if q.source == "DOCUMENT_PORTRAIT"), None),
        "selfie_quality": next(({"result": q.result.value, "metadata": q.evidence_metadata}
                                for q in face_qualities if q.source == "LIVE_SELFIE"), None),
        "comparisons": [
            {
                "result": c.result.value,
                "similarity_score": round(c.comparison_score, 4) if reveal else None,
                "threshold_policy_version": c.threshold_policy_version,
                "model_name": c.model_name,
                "model_version": c.model_version,
                "calibrated": bool((c.evidence_metadata or {}).get("calibrated")),
                "reason_codes": (c.evidence_metadata or {}).get("reason_codes", []),
            }
            for c in comparisons
        ],
    }

    # E. Liveness
    liveness_rows = db.scalars(sa.select(LivenessCheck).where(
        LivenessCheck.organization_id == record.organization_id,
        LivenessCheck.session_id == record.id).order_by(LivenessCheck.created_at.desc())).all()
    liveness_detail = next((
        {
            "method": lv.method,
            "result": lv.result.value,
            "score": round(lv.score, 4) if lv.score is not None and reveal else None,
            "attack_type": lv.attack_type,
            "model_name": lv.model_name,
            "model_version": lv.model_version,
            "calibrated": (lv.evidence_metadata or {}).get("calibrated"),
            "reason_codes": (lv.evidence_metadata or {}).get("reason_codes", []),
            "quality_status": lv.result.value,
        }
        for lv in liveness_rows if not (lv.evidence_metadata or {}).get("retryable")
    ), None)

    # F. Document authenticity
    doc_checks = []
    barcodes = []
    if document is not None:
        doc_checks = [
            {"check_type": dc.check_type, "result": dc.result.value, "metadata": dc.evidence_metadata or {}}
            for dc in db.scalars(sa.select(DocumentCheck).where(
                DocumentCheck.organization_id == record.organization_id,
                DocumentCheck.document_id == document.id).order_by(DocumentCheck.created_at))
        ]
        barcodes = [
            {"symbology": bc.symbology, "decoded": bc.decoded, "format_valid": bc.format_valid,
             "signature_present": bc.signature_present, "signature_valid": bc.signature_valid}
            for bc in db.scalars(sa.select(BarcodeResult).where(
                BarcodeResult.organization_id == record.organization_id,
                BarcodeResult.document_id == document.id))
        ]
    nfc_row = next((row for row in db.scalars(sa.select(NFCResult).where(
        NFCResult.organization_id == record.organization_id, NFCResult.session_id == record.id)
        .order_by(NFCResult.created_at.desc())) if not (row.evidence_metadata or {}).get("retryable")), None)

    # G. Risk assessment & Manual review (kept separate!)
    reviews = [
        {"action": rev.action.value, "reason_code": rev.reason_code, "decided_at": aware(rev.created_at)}
        for rev in db.scalars(sa.select(ManualReview).where(
            ManualReview.organization_id == record.organization_id,
            ManualReview.session_id == record.id).order_by(ManualReview.created_at.asc()))
    ]
    risk_detail = None if assessment is None else {
        "decision": assessment.decision.value,
        "policy_version": assessment.policy_version,
        "reason_codes": list(assessment.reason_codes or []),
        "assessed_at": aware(assessment.created_at),
        "trace": assessment.check_summary.get("trace", []),
        "explanation": review_summary(assessment, checks_list),
    }

    # H. Attempts & Timeline
    attempt_rows = db.scalars(sa.select(VerificationAttempt).where(
        VerificationAttempt.organization_id == record.organization_id,
        VerificationAttempt.session_id == record.id).order_by(VerificationAttempt.attempt_number.asc())).all()
    row_meta = _row(db, record, environment)
    attempts = [
        {"attempt_number": a.attempt_number, "trigger": a.trigger, "status": a.status, "decision": a.decision,
         "ruleset_version": a.ruleset_version, "parent_session_id": str(a.parent_session_id) if a.parent_session_id else None,
         "started_at": aware(a.started_at), "completed_at": aware(a.completed_at), "notes": a.notes}
        for a in attempt_rows
    ] or [{
        "attempt_number": 1, "trigger": "INITIAL", "status": row_meta["lifecycle_status"],
        "decision": row_meta["final_decision"], "ruleset_version": assessment.policy_version if assessment else None,
        "parent_session_id": None, "started_at": aware(record.created_at), "completed_at": row_meta["completed_at"], "notes": None,
    }]

    # I. API & Webhook deliveries + Support issues
    deliveries = [
        {"id": str(d.id), "event_id": str(d.event_id), "event_type": d.event_type, "status": d.status,
         "attempts": d.attempts, "last_status_code": d.last_status_code, "last_error": d.last_error,
         "next_attempt_at": aware(d.next_attempt_at) if d.status == "PENDING" else None,
         "delivered_at": aware(d.delivered_at), "created_at": aware(d.created_at)}
        for d in db.scalars(sa.select(WebhookDelivery).where(
            WebhookDelivery.organization_id == record.organization_id,
            WebhookDelivery.session_id == record.id).order_by(WebhookDelivery.created_at.desc()).limit(50))
    ]

    set_partner(db, portal.actor.partner_id)
    api_logs = [
        {"request_id": str(log.request_id), "method": log.method, "endpoint": log.endpoint,
         "status_code": log.status_code, "response_time_ms": log.response_time_ms,
         "error_code": log.error_code, "created_at": aware(log.created_at)}
        for log in db.scalars(sa.select(PartnerApiLog).where(
            PartnerApiLog.partner_id == portal.actor.partner_id,
            PartnerApiLog.environment == environment,
            PartnerApiLog.endpoint.contains("verification") | PartnerApiLog.endpoint.contains("kyc"),
        ).order_by(PartnerApiLog.created_at.desc()).limit(15))
    ]
    issues = [
        {"id": str(iss.id), "subject": iss.subject, "category": iss.category, "status": iss.status,
         "created_at": aware(iss.created_at), "resolution_note": iss.resolution_note}
        for iss in db.scalars(sa.select(SupportIssue).where(
            SupportIssue.partner_id == portal.actor.partner_id,
            SupportIssue.session_id == record.id).order_by(SupportIssue.created_at.desc()))
    ]
    enter_environment(db, record.organization_id)

    return row_meta | {
        "result": result.model_dump(mode="json"),
        "identity_visible": reveal,
        "expires_at": aware(record.expires_at),
        "attempts": attempts,
        "customer_document": {
            "uploads": uploads,
            "selfie_quality": selfie.quality_scores if selfie else None,
            "document_extraction_version": document.extraction_version if document else None,
            "classification_confidence": document.classification_confidence if document else None,
        },
        "ocr_details": {
            "engine_version": document.extraction_version if document else None,
            "classification_confidence": document.classification_confidence if document else None,
            "fields": ocr_fields,
            "uncertain_fields": [f["field_name"] for f in ocr_fields if f["uncertain"]],
        },
        "face_matching": face_matching,
        "liveness_detail": liveness_detail,
        "authenticity_detail": {
            "checks": doc_checks,
            "barcodes": barcodes,
            "nfc": None if nfc_row is None else {
                "status": nfc_row.status.value, "passive_authentication": nfc_row.passive_authentication,
                "active_authentication": nfc_row.active_authentication, "trust_store_version": nfc_row.trust_store_version,
            },
            "check_results": checks_list,
        },
        "risk_assessment": risk_detail,
        "manual_reviews": reviews,
        "timeline": timeline(db, record),
        "api_webhook": {
            "api_logs": api_logs,
            "webhook_deliveries": deliveries,
        },
        "support_issues": issues,
        "acceptance": _acceptance_view(portal, record),
        "customer_history": _customer_history(db, record, environment),
    }


def report(portal, environment: str, session_id: UUID) -> dict:
    """The full result, identity included, as a downloadable record. Audited."""
    portal.require("verifications:report")
    record = _record(portal, environment, session_id)
    result = build_result(portal.db, record, portal.request.app.state.field_cipher, reveal_identity=True)
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "VERIFICATION_REPORT_DOWNLOADED",
          request=portal.request, environment=environment, target_type="verification", target_id=record.id)
    return {"report_type": "KYC_VERIFICATION_REPORT", "generated_at": datetime.now(timezone.utc).isoformat(),
            "generated_by": portal.actor.email, "environment": environment,
            "verification": _row(portal.db, record, environment) | {"expires_at": aware(record.expires_at)},
            "result": result.model_dump(mode="json")}


def pdf_report(portal, environment: str, session_id: UUID) -> bytes:
    """Authorized PDF verification report. Audited separately."""
    portal.require("verifications:report")
    record = _record(portal, environment, session_id)
    result = build_result(portal.db, record, portal.request.app.state.field_cipher, reveal_identity=True)
    payload = {
        "report_type": "KYC_VERIFICATION_PDF_REPORT",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_by": portal.actor.email,
        "environment": environment,
        "verification": _row(portal.db, record, environment) | {"expires_at": aware(record.expires_at)},
        "result": result.model_dump(mode="json"),
    }
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "VERIFICATION_PDF_REPORT_DOWNLOADED",
          request=portal.request, environment=environment, target_type="verification", target_id=record.id)
    return build_verification_pdf(payload)


def cancel_verification(portal, environment: str, session_id: UUID) -> dict:
    portal.require("applications:manage")
    record = _record(portal, environment, session_id, lock=True)
    if record.status in TERMINAL_STATUSES:
        raise HTTPException(409, detail="This verification has already finished.")
    if record.status == SessionStatus.MANUAL_REVIEW:
        # Identity verification is OPS's decision: a partner cannot end a case while OPS reviews it.
        raise HTTPException(409, detail="This verification is in OPS manual review and cannot be cancelled.")
    now = datetime.now(timezone.utc)
    previous = record.status
    record.cancelled_at = now
    record.completed_at = now
    record.status = SessionStatus.EXPIRED
    record.updated_at = now
    record.version += 1
    # Close the attempt in progress; a session without attempt rows is its own first attempt.
    current = portal.db.scalar(sa.select(VerificationAttempt).where(
        VerificationAttempt.organization_id == record.organization_id, VerificationAttempt.session_id == record.id)
        .order_by(VerificationAttempt.attempt_number.desc()).limit(1))
    if current is None:
        portal.db.add(VerificationAttempt(
            organization_id=record.organization_id, session_id=record.id, attempt_number=1, trigger="INITIAL",
            status="CANCELLED", decision="NOT_DECIDED", started_at=record.created_at, completed_at=now,
            notes="Cancelled by partner portal user"))
    else:
        current.status, current.decision, current.completed_at = "CANCELLED", "NOT_DECIDED", now
        current.notes = "Cancelled by partner portal user"
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "VERIFICATION_CANCELLED",
          request=portal.request, environment=environment, target_type="verification", target_id=record.id)
    record_transition(portal.db, record, Event.EXPIRE, previous)  # identity status → EXPIRED: notify webhooks
    return _row(portal.db, record, environment)


def start_retry_attempt(portal, environment: str, session_id: UUID) -> dict:
    """Create a NEW verification session linked to the original session; never overwrites original evidence."""
    portal.require("applications:manage")
    original = _record(portal, environment, session_id)
    binding = portal.db.scalar(sa.select(VerificationBinding).where(
        VerificationBinding.organization_id == original.organization_id,
        VerificationBinding.session_id == original.id))
    tenant = TenantContext(original.organization_id, actor_id=f"partner_user:{portal.actor.user_id}")
    settings = portal.request.app.state.settings
    body = SessionCreate(
        user_id=original.user_id,
        country=original.country,
        expected_document_type=original.expected_document_type,
        verification_level=original.verification_level,
    )
    new_record, _ = create_session(portal.db, tenant, body, settings.session_ttl_seconds, portal.request_id)
    token = issue_client_token(portal.db, tenant, new_record, portal.request_id)
    if binding is not None:
        portal.db.add(VerificationBinding(
            organization_id=original.organization_id, session_id=new_record.id, application_id=binding.application_id,
            subject_id=binding.subject_id, workflow_id=binding.workflow_id, reference=binding.reference,
            return_url=binding.return_url, locale=binding.locale, mode=binding.mode,
            request_fingerprint=f"retry-{new_record.id}", capture_expires_at=new_record.expires_at,
        ))
    # The original's own number (1 when it has no attempt row), so retries count 1, 2, 3… across linked sessions.
    previous = portal.db.scalar(sa.select(sa.func.max(VerificationAttempt.attempt_number)).where(
        VerificationAttempt.organization_id == original.organization_id,
        VerificationAttempt.session_id == original.id)) or 1
    portal.db.add(VerificationAttempt(
        organization_id=original.organization_id, session_id=new_record.id, attempt_number=previous + 1,
        trigger="RETRY", status="CREATED", decision="NOT_DECIDED", parent_session_id=original.id,
        notes=f"New attempt started from verification {original.id}",
    ))
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "VERIFICATION_RETRY_STARTED",
          request=portal.request, environment=environment, target_type="verification", target_id=new_record.id,
          parent_session_id=str(original.id))
    return {
        "verification": _row(portal.db, new_record, environment),
        "capture": {"session_id": new_record.id, "organization_id": original.organization_id,
                    "client_token": token, "expires_at": aware(new_record.expires_at)},
        "parent_session_id": str(original.id),
    }


def submit_issue(portal, environment: str, session_id: UUID, body: SupportIssueCreate) -> dict:
    portal.require("verifications:read")
    record = _record(portal, environment, session_id)
    db = portal.db
    set_partner(db, portal.actor.partner_id)
    issue = SupportIssue(
        partner_id=portal.actor.partner_id,
        environment=environment,
        session_id=record.id,
        submitted_by_user_id=portal.actor.user_id,
        subject=body.subject,
        category=body.category,
        description=body.description,
        status="OPEN",
    )
    db.add(issue)
    db.flush()
    audit(db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "SUPPORT_ISSUE_SUBMITTED",
          request=portal.request, environment=environment, target_type="support_issue", target_id=issue.id,
          session_id=str(record.id))
    set_platform(db)
    db.add(PlatformNotification(
        partner_id=portal.actor.partner_id,
        kind="SUPPORT_ISSUE_SUBMITTED",
        message=f"Support issue on {environment} verification {str(record.id)[:8]}: {body.subject}",
    ))
    db.flush()
    return {"id": str(issue.id), "subject": issue.subject, "category": issue.category,
            "status": issue.status, "created_at": aware(issue.created_at)}


# --- Customer acceptance (level two) ---------------------------------------------------------

def _note_context(record: KYCSession, decision_id: UUID) -> str:
    return f"acceptance/{record.organization_id}/{record.id}/{decision_id}/note"


def _acceptance_rows(db, record: KYCSession) -> list[PartnerAcceptanceDecision]:
    return list(db.scalars(sa.select(PartnerAcceptanceDecision).where(
        PartnerAcceptanceDecision.organization_id == record.organization_id,
        PartnerAcceptanceDecision.session_id == record.id)
        .order_by(PartnerAcceptanceDecision.created_at.desc(), PartnerAcceptanceDecision.id.desc())))


def _allowed_statuses(status: IV, erased: bool) -> list[str]:
    """APPROVED needs a verified identity; REJECTED and ON_HOLD need a completed identity verification."""
    if erased or status not in identity_status.COMPLETED:
        return []
    return ["APPROVED", "REJECTED", "ON_HOLD"] if status == IV.VERIFIED else ["REJECTED", "ON_HOLD"]


def _acceptance_view(portal, record: KYCSession) -> dict:
    db, cipher = portal.db, portal.request.app.state.field_cipher
    status = identity_status.identity_status(db, record)
    names = _team_names(portal)
    history = []
    for row in _acceptance_rows(db, record):
        note = None
        if row.note_ciphertext is not None and cipher is not None and record.erased_at is None:
            note = cipher.open(row.note_ciphertext, row.key_version, _note_context(record, row.id))
        history.append({"id": row.id, "status": row.status, "reason_code": row.reason_code, "note": note,
                        "decided_by": names.get(row.decided_by, "former team member"),
                        "identity_verification_status": row.identity_status, "decided_at": aware(row.created_at)})
    allowed = _allowed_statuses(status, record.erased_at is not None)
    return {"status": history[0]["status"] if history else PA.NOT_REVIEWED.value,
            "identity_verification_status": status.value,
            "can_decide": "customers:accept" in portal.actor.permissions and bool(allowed),
            "allowed_statuses": allowed,
            "reason_codes": {key: list(ACCEPTANCE_REASONS[key]) for key in allowed},
            "history": history}


def _team_names(portal) -> dict[str, str]:
    from kyc.db.partner_models import PartnerUser
    return {f"partner_user:{row.id}": row.full_name for row in portal.db.scalars(
        sa.select(PartnerUser).where(PartnerUser.partner_id == portal.actor.partner_id))}


def _customer_history(db, record: KYCSession, environment: str) -> list[dict]:
    """Every verification of the same customer reference in this environment, newest first."""
    rows = db.scalars(sa.select(KYCSession).where(KYCSession.organization_id == record.organization_id,
                                                  KYCSession.user_id == record.user_id)
                      .order_by(KYCSession.created_at.desc(), KYCSession.id.desc()).limit(25)).all()
    return [{"id": row.id, "current": row.id == record.id, "status": row.status, "created_at": aware(row.created_at),
             **identity_status.fields(db, row)} for row in rows]


def acceptance(portal, environment: str, session_id: UUID) -> dict:
    portal.require("verifications:read")
    record = _record(portal, environment, session_id)
    return {"verification_reference_id": str(record.id), **_acceptance_view(portal, record)}


def decide_acceptance(portal, environment: str, session_id: UUID, body: AcceptanceDecision) -> dict:
    """Record this partner's customer acceptance decision. The identity verification is never changed."""
    portal.require("customers:accept")
    if body.reason_code not in ACCEPTANCE_REASONS[body.status]:
        raise HTTPException(422, detail=f"reason_code: use one of {', '.join(ACCEPTANCE_REASONS[body.status])}.")
    cipher = portal.request.app.state.field_cipher
    if body.note and cipher is None:
        raise HTTPException(503, detail="Notes cannot be stored securely right now; decide without a note.")
    db = portal.db
    record = _record(portal, environment, session_id, lock=True)
    if body.expected_version is not None and body.expected_version != record.version:
        raise HTTPException(409, detail="The verification changed since you opened it. Reload and decide again.")
    status = identity_status.identity_status(db, record)
    if body.status not in _allowed_statuses(status, record.erased_at is not None):
        detail = ("Only a customer whose identity OPS has verified can be approved." if body.status == "APPROVED"
                  else "Decide after the identity verification is complete.")
        raise HTTPException(409, detail=f"{detail} Identity verification is {status.value}.")
    previous = identity_status.acceptance_status(db, record)
    row = PartnerAcceptanceDecision(id=uuid4(), organization_id=record.organization_id, session_id=record.id,
                                    partner_id=portal.actor.partner_id, environment=environment, status=body.status,
                                    reason_code=body.reason_code, decided_by=portal.actor.actor_id,
                                    identity_status=status.value, session_version=record.version)
    if body.note:
        row.note_ciphertext, row.key_version = cipher.seal(body.note, _note_context(record, row.id))
    db.add(row)
    # The session row is untouched: same status, same version. Both audit trails record the decision.
    db.add(AuditLog(organization_id=record.organization_id, session_id=record.id, actor_id=portal.actor.actor_id,
                    action="PARTNER_ACCEPTANCE_DECIDED", request_id=portal.request_id, from_status=record.status.value,
                    to_status=record.status.value, reason_codes=[body.reason_code],
                    event_metadata={"version": record.version, "acceptance": body.status,
                                    "previous_acceptance": previous.value, "identity_verification_status": status.value}))
    audit(db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "CUSTOMER_ACCEPTANCE_DECIDED",
          request=portal.request, environment=environment, target_type="verification", target_id=record.id,
          acceptance=body.status, previous_acceptance=previous.value, reason_code=body.reason_code,
          identity_verification_status=status.value)
    db.flush()
    return {"verification_reference_id": str(record.id), **_acceptance_view(portal, record)}
