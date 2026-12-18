"""Two-level KYC status: OPS identity verification and partner customer acceptance, never combined.

* Identity verification status is derived, not stored: from the session status (owned by the engine
  and OPS reviewers) plus the latest OPS review. There is one record per verification, so the
  status can never disagree with the evidence behind it.
* Partner acceptance status is the newest `partner_acceptance_decisions` row, or NOT_REVIEWED.
  Those rows are the partner's own business records; nothing here lets them change the session.
"""

from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import KYCSession, ManualReview, PartnerAcceptanceDecision
from kyc.domain.enums import IdentityVerificationStatus as IV, PartnerAcceptanceStatus as PA, ReviewAction, SessionStatus as S

_BY_STATUS = {
    S.CREATED: IV.PENDING,
    S.DOCUMENT_REQUIRED: IV.PENDING,
    S.DOCUMENT_PROCESSING: IV.PROCESSING,
    S.SELFIE_REQUIRED: IV.PROCESSING,
    S.LIVENESS_REQUIRED: IV.PROCESSING,
    S.NFC_REQUIRED: IV.PROCESSING,
    S.PROCESSING: IV.PROCESSING,
    S.MANUAL_REVIEW: IV.MANUAL_REVIEW,
    S.VERIFIED: IV.VERIFIED,
    S.REJECTED: IV.REJECTED,
    S.EXPIRED: IV.EXPIRED,
}
# Session statuses behind each identity status, for SQL filters.
SESSION_STATUSES = {value: tuple(status for status, mapped in _BY_STATUS.items() if mapped == value) for value in IV}
SESSION_STATUSES[IV.RESUBMISSION_REQUIRED] = (S.DOCUMENT_REQUIRED,)
COMPLETED = frozenset({IV.VERIFIED, IV.REJECTED, IV.EXPIRED})


def derive(status: S, latest_review_action: ReviewAction | str | None) -> IV:
    """An OPS recapture request puts the person back at document capture: that is RESUBMISSION_REQUIRED
    until they submit again (and again if the resubmitted document is unreadable)."""
    if status == S.DOCUMENT_REQUIRED and latest_review_action == ReviewAction.REQUEST_RECAPTURE:
        return IV.RESUBMISSION_REQUIRED
    return _BY_STATUS[status]


def _latest_review(db: Session, record: KYCSession) -> ManualReview | None:
    return db.scalar(sa.select(ManualReview).where(ManualReview.organization_id == record.organization_id,
                                                   ManualReview.session_id == record.id)
                     .order_by(ManualReview.created_at.desc(), ManualReview.id.desc()).limit(1))


def identity_status(db: Session, record: KYCSession) -> IV:
    review = _latest_review(db, record) if record.status == S.DOCUMENT_REQUIRED else None
    return derive(record.status, review.action if review else None)


def latest_acceptance(db: Session, record: KYCSession) -> PartnerAcceptanceDecision | None:
    return db.scalar(sa.select(PartnerAcceptanceDecision).where(
        PartnerAcceptanceDecision.organization_id == record.organization_id,
        PartnerAcceptanceDecision.session_id == record.id)
        .order_by(PartnerAcceptanceDecision.created_at.desc(), PartnerAcceptanceDecision.id.desc()).limit(1))


def acceptance_status(db: Session, record: KYCSession) -> PA:
    row = latest_acceptance(db, record)
    return PA(row.status) if row else PA.NOT_REVIEWED


def completed_at(record: KYCSession, status: IV) -> datetime | None:
    if status not in COMPLETED:
        return None
    value = record.completed_at or record.updated_at
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def review_reason(db: Session, record: KYCSession) -> str | None:
    """The OPS reviewer's fixed reason code for the current outcome. Never the reviewer's note or name."""
    review = _latest_review(db, record)
    return review.reason_code if review else None


def fields(db: Session, record: KYCSession, include_reason: bool = True) -> dict:
    """The separate status fields every API, portal view and webhook returns."""
    review = _latest_review(db, record)
    status = derive(record.status, review.action if review else None)
    done = completed_at(record, status)
    return {
        "identity_verification_status": status.value,
        "partner_acceptance_status": acceptance_status(db, record).value,
        "verification_reference_id": str(record.id),
        "verification_completed_at": done.isoformat() if done else None,
        "review_reason": review.reason_code if review and include_reason else None,
    }


# SQL helpers for list filters -----------------------------------------------------------
def latest_review_action_sql():
    """Correlated subquery: the newest OPS review action of the outer KYCSession row."""
    return (sa.select(ManualReview.action).where(ManualReview.organization_id == KYCSession.organization_id,
                                                 ManualReview.session_id == KYCSession.id)
            .order_by(ManualReview.created_at.desc(), ManualReview.id.desc()).limit(1).correlate(KYCSession).scalar_subquery())


def latest_acceptance_sql():
    return (sa.select(PartnerAcceptanceDecision.status).where(
        PartnerAcceptanceDecision.organization_id == KYCSession.organization_id,
        PartnerAcceptanceDecision.session_id == KYCSession.id)
        .order_by(PartnerAcceptanceDecision.created_at.desc(), PartnerAcceptanceDecision.id.desc())
        .limit(1).correlate(KYCSession).scalar_subquery())


def identity_filter(value: IV):
    """A WHERE clause selecting sessions whose derived identity status is `value`."""
    recapture = sa.func.coalesce(latest_review_action_sql(), "") == ReviewAction.REQUEST_RECAPTURE.value
    if value == IV.RESUBMISSION_REQUIRED:
        return sa.and_(KYCSession.status == S.DOCUMENT_REQUIRED, recapture)
    clause = KYCSession.status.in_(SESSION_STATUSES[value])
    if value == IV.PENDING:
        clause = sa.and_(clause, sa.or_(KYCSession.status != S.DOCUMENT_REQUIRED, sa.not_(recapture)))
    return clause


def acceptance_filter(value: PA):
    latest = latest_acceptance_sql()
    return latest.is_(None) if value == PA.NOT_REVIEWED else latest == value.value
