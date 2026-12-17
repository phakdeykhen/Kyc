"""Verification management in the partner portal: the sessions of one environment, their outcome and why.

Lists carry workflow metadata only (reference, status, document type, result, failure reasons).
Identity data (names, numbers, dates of birth) appears only with `verifications:report`, and every
report download is recorded in the partner's audit log.
"""

from datetime import date, datetime, time, timedelta, timezone
import math
from uuid import UUID

from fastapi import HTTPException
import sqlalchemy as sa

from kyc.db.models import KYCSession
from kyc.domain.enums import DocumentType, SessionStatus
from kyc.partners.context import enter_environment
from kyc.partners.service import audit, aware, environment_or_404
from kyc.services.results import build_result, latest_decision
from kyc.services.verdict import final_result

STATUS_FILTERS = {"ACTIVE", "FINISHED", *(value.value for value in SessionStatus)}
FINISHED = (SessionStatus.VERIFIED, SessionStatus.REJECTED, SessionStatus.EXPIRED)


def _reasons(record: KYCSession, decision) -> list[str]:
    """Why a verification did not pass: the decision's reason codes, or why it stopped."""
    if record.status == SessionStatus.EXPIRED:
        return ["SESSION_EXPIRED"]
    if decision is not None and decision.result != "PASS":
        return list(decision.reason_codes or [])
    return []


def _row(db, record: KYCSession, environment: str) -> dict:
    decision = latest_decision(db, record)
    outcome = final_result(db, record)
    return {"id": record.id, "reference_id": record.user_id, "environment": environment, "country": record.country,
            "document_type": record.expected_document_type, "verification_level": record.verification_level,
            "status": record.status, "final_result": outcome["final_result"],
            "decision": decision.result if decision else None, "failure_reasons": _reasons(record, decision),
            "created_at": aware(record.created_at), "updated_at": aware(record.updated_at),
            "erased": record.erased_at is not None}


def _day(value: date, end: bool) -> datetime:
    moment = datetime.combine(value + timedelta(days=1) if end else value, time.min, tzinfo=timezone.utc)
    return moment


def list_verifications(portal, environment: str, search: str | None, status: str | None, document_type: str | None,
                       date_from: date | None, date_to: date | None, page: int, page_size: int) -> dict:
    portal.require("verifications:read")
    if status and status not in STATUS_FILTERS:
        raise HTTPException(422, detail="status: unknown verification status.")
    if document_type and document_type not in {value.value for value in DocumentType}:
        raise HTTPException(422, detail="document_type: unknown document type.")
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
    if status == "ACTIVE":
        query = query.where(KYCSession.status.not_in(FINISHED))
    elif status == "FINISHED":
        query = query.where(KYCSession.status.in_(FINISHED))
    elif status:
        query = query.where(KYCSession.status == status)
    if document_type:
        query = query.where(KYCSession.expected_document_type == document_type)
    if date_from:
        query = query.where(KYCSession.created_at >= _day(date_from, False))
    if date_to:
        query = query.where(KYCSession.created_at < _day(date_to, True))
    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(KYCSession.created_at.desc(), KYCSession.id.desc())
                      .limit(page_size).offset((page - 1) * page_size)).all()
    counts = dict(db.execute(sa.select(KYCSession.status, sa.func.count()).where(
        KYCSession.organization_id == env.organization_id).group_by(KYCSession.status)).all())
    summary = {"total": sum(counts.values()),
               "verified": counts.get(SessionStatus.VERIFIED, 0), "rejected": counts.get(SessionStatus.REJECTED, 0),
               "manual_review": counts.get(SessionStatus.MANUAL_REVIEW, 0), "expired": counts.get(SessionStatus.EXPIRED, 0)}
    summary["in_progress"] = summary["total"] - sum(summary[key] for key in ("verified", "rejected", "manual_review", "expired"))
    return {"environment": environment, "total": total, "page": page, "page_size": page_size,
            "pages": max(math.ceil(total / page_size), 1), "summary": summary,
            "items": [_row(db, record, environment) for record in rows]}


def _record(portal, environment: str, session_id: UUID) -> KYCSession:
    db = portal.db
    env = environment_or_404(db, portal.actor.partner_id, environment)
    enter_environment(db, env.organization_id)
    record = db.scalar(sa.select(KYCSession).where(KYCSession.organization_id == env.organization_id,
                                                   KYCSession.id == session_id))
    if record is None:
        raise HTTPException(404, detail="Verification not found.")
    return record


def detail(portal, environment: str, session_id: UUID) -> dict:
    portal.require("verifications:read")
    record = _record(portal, environment, session_id)
    reveal = "verifications:report" in portal.actor.permissions
    result = build_result(portal.db, record, portal.request.app.state.field_cipher, reveal_identity=reveal)
    return _row(portal.db, record, environment) | {"result": result.model_dump(mode="json"), "identity_visible": reveal,
                                                   "expires_at": aware(record.expires_at)}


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
