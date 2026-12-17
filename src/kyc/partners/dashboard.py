"""Partner dashboard: verification statistics, charts, filters, errors and recent activity.

KYC verification success rate is strictly separated from HTTP API success rate:
  verification_success_rate = completed PASS sessions / completed eligible sessions (PASS + REVIEW + FAIL).
Everything is computed from recorded database rows scoped to the partner's authorized environment.
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import Application, KYCSession, VerificationBinding, WebhookDelivery, WebhookEndpoint
from kyc.db.partner_models import PartnerApiLog, PartnerAuditLog, PartnerQuota, PartnerTestVerification, PartnerUsage
from kyc.domain.enums import SessionStatus
from kyc.domain.state_machine import TERMINAL_STATUSES
from kyc.partners.context import enter_environment
from kyc.partners.service import aware, environments
from kyc.services.results import latest_decision
from kyc.services.verdict import final_result

TOTAL = "ALL"
DECIDED_STATUSES = {SessionStatus.VERIFIED, SessionStatus.MANUAL_REVIEW, SessionStatus.REJECTED}


def month_start(day: date) -> date:
    return day.replace(day=1)


def usage_rows(db: Session, partner_id: UUID, environment: str, start: date, end: date, metric: str | None = None):
    query = sa.select(PartnerUsage).where(PartnerUsage.partner_id == partner_id, PartnerUsage.environment == environment,
                                          PartnerUsage.day >= start, PartnerUsage.day <= end)
    if metric is not None:
        query = query.where(PartnerUsage.metric == metric)
    return db.scalars(query).all()


def month_usage(db: Session, partner_id: UUID, environment: str, today: date | None = None) -> int:
    today = today or datetime.now(timezone.utc).date()
    return int(db.scalar(sa.select(sa.func.coalesce(sa.func.sum(PartnerUsage.requests), 0)).where(
        PartnerUsage.partner_id == partner_id, PartnerUsage.environment == environment, PartnerUsage.metric == TOTAL,
        PartnerUsage.day >= month_start(today), PartnerUsage.day <= today)) or 0)


def quota_for(db: Session, partner_id: UUID, environment: str) -> PartnerQuota | None:
    return db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == partner_id,
                                                   PartnerQuota.environment == environment))


def series(db: Session, partner_id: UUID, environment: str, today: date) -> dict:
    daily_start = today - timedelta(days=29)
    year_start = (month_start(today) - timedelta(days=330)).replace(day=1)
    rows = usage_rows(db, partner_id, environment, min(year_start, today - timedelta(weeks=12)), today, TOTAL)
    by_day = {row.day: row for row in rows}
    daily = []
    for offset in range(30):
        day = daily_start + timedelta(days=offset)
        row = by_day.get(day)
        daily.append({"date": day.isoformat(), "requests": row.requests if row else 0,
                      "successes": row.successes if row else 0, "errors": row.errors if row else 0})
    weekly: dict[date, int] = defaultdict(int)
    monthly: dict[str, int] = defaultdict(int)
    this_week = today - timedelta(days=today.weekday())
    for row in rows:
        week = row.day - timedelta(days=row.day.weekday())
        if week > this_week - timedelta(weeks=12):
            weekly[week] += row.requests
        monthly[row.day.strftime("%Y-%m")] += row.requests
    weeks = [this_week - timedelta(weeks=index) for index in range(11, -1, -1)]
    months, cursor = [], month_start(today)
    for _ in range(12):
        months.append(cursor.strftime("%Y-%m"))
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    return {"daily": daily,
            "weekly": [{"week_start": week.isoformat(), "requests": weekly.get(week, 0)} for week in weeks],
            "monthly": [{"month": month, "requests": monthly.get(month, 0)} for month in reversed(months)]}


def _session_decision(record: KYCSession, technical_error: bool) -> str:
    if record.cancelled_at is not None or technical_error:
        return "NOT_DECIDED"
    if record.status == SessionStatus.VERIFIED:
        return "PASS"
    if record.status == SessionStatus.MANUAL_REVIEW:
        return "REVIEW"
    if record.status == SessionStatus.REJECTED:
        return "FAIL"
    return "NOT_DECIDED"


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


def dashboard(db: Session, partner_id: UUID, environment: str, *,
              date_from: date | None = None, date_to: date | None = None,
              application_id: UUID | None = None, document_type: str | None = None,
              decision: str | None = None) -> dict:
    today = datetime.now(timezone.utc).date()
    start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc) if date_from else (datetime.now(timezone.utc) - timedelta(days=30))
    end_dt = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc) if date_to else None
    period_days = ((date_to or today) - date_from).days + 1 if date_from else 30

    log_query = sa.select(
        sa.func.count(),
        sa.func.coalesce(sa.func.sum(sa.case((PartnerApiLog.status_code < 400, 1), else_=0)), 0),
    ).where(
        PartnerApiLog.partner_id == partner_id,
        PartnerApiLog.environment == environment,
        PartnerApiLog.created_at >= start_dt,
    )
    if end_dt is not None:
        log_query = log_query.where(PartnerApiLog.created_at < end_dt)
    counts = db.execute(log_query).one()
    total, successes = int(counts[0]), int(counts[1])

    verification_counts = {"total": 0, "passed": 0}
    if environment == "SANDBOX":
        tv_query = sa.select(
            sa.func.count(),
            sa.func.coalesce(sa.func.sum(sa.case((PartnerTestVerification.decision == "PASS", 1), else_=0)), 0),
        ).where(
            PartnerTestVerification.partner_id == partner_id,
            PartnerTestVerification.created_at >= start_dt,
        )
        if end_dt is not None:
            tv_query = tv_query.where(PartnerTestVerification.created_at < end_dt)
        row = db.execute(tv_query).one()
        verification_counts = {"total": int(row[0]), "passed": int(row[1])}

    pending = 0
    total_sessions = 0
    pass_count = 0
    review_count = 0
    fail_count = 0
    technical_error_count = 0
    expired_count = 0
    cancelled_count = 0
    in_progress_count = 0
    by_doc: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "pass": 0, "review": 0, "fail": 0})
    recent_verifications: list[dict] = []
    recent_webhook_failures: list[dict] = []
    app_options: list[dict] = []

    environment_row = environments(db, partner_id).get(environment)
    if environment_row is not None:
        enter_environment(db, environment_row.organization_id)
        org_id = environment_row.organization_id
        apps = {row.id: row for row in db.scalars(sa.select(Application).where(Application.organization_id == org_id).order_by(Application.name))}
        app_options = [{"id": str(app.id), "name": app.name} for app in apps.values()]

        bindings = {
            row.session_id: row
            for row in db.scalars(sa.select(VerificationBinding).where(VerificationBinding.organization_id == org_id))
        }
        session_q = sa.select(KYCSession).where(
            KYCSession.organization_id == org_id,
            KYCSession.created_at >= start_dt,
        )
        if end_dt is not None:
            session_q = session_q.where(KYCSession.created_at < end_dt)
        if document_type:
            session_q = session_q.where(KYCSession.expected_document_type == document_type)
        if application_id is not None:
            session_q = session_q.where(sa.exists(sa.select(VerificationBinding.id).where(
                VerificationBinding.organization_id == org_id,
                VerificationBinding.session_id == KYCSession.id,
                VerificationBinding.application_id == application_id,
            )))
        session_rows = db.scalars(session_q.order_by(KYCSession.created_at.desc(), KYCSession.id.desc())).all()

        for rec in session_rows:
            binding = bindings.get(rec.id)
            tech_err = bool(binding and binding.technical_error)
            dec = _session_decision(rec, tech_err)
            if decision and dec != decision:
                continue
            total_sessions += 1
            lifecycle = _lifecycle_status(rec, tech_err)
            doc_key = rec.expected_document_type.value if hasattr(rec.expected_document_type, "value") else str(rec.expected_document_type)
            by_doc[doc_key]["total"] += 1
            if dec == "PASS":
                pass_count += 1
                by_doc[doc_key]["pass"] += 1
            elif dec == "REVIEW":
                review_count += 1
                by_doc[doc_key]["review"] += 1
            elif dec == "FAIL":
                fail_count += 1
                by_doc[doc_key]["fail"] += 1
            if lifecycle == "TECHNICAL_ERROR":
                technical_error_count += 1
            elif lifecycle == "EXPIRED":
                expired_count += 1
            elif lifecycle == "CANCELLED":
                cancelled_count += 1
            elif lifecycle in ("CREATED", "IN_PROGRESS"):
                in_progress_count += 1
            if rec.status not in TERMINAL_STATUSES and rec.cancelled_at is None and not tech_err:
                pending += 1
            if len(recent_verifications) < 10:
                app = apps.get(binding.application_id) if binding else None
                latest_dec = latest_decision(db, rec)
                recent_verifications.append({
                    "id": str(rec.id),
                    "reference_id": rec.user_id,
                    "application_id": str(binding.application_id) if binding else None,
                    "application_name": app.name if app else None,
                    "document_type": doc_key,
                    "lifecycle_status": lifecycle,
                    "status": rec.status.value if hasattr(rec.status, "value") else str(rec.status),
                    "final_decision": dec,
                    "reason_codes": list(latest_dec.reason_codes) if latest_dec and dec != "PASS" else [],
                    "created_at": aware(rec.created_at),
                    "completed_at": aware(rec.completed_at or (rec.updated_at if lifecycle == "COMPLETED" else None)),
                })

        endpoints = {row.id: row for row in db.scalars(sa.select(WebhookEndpoint).where(WebhookEndpoint.organization_id == org_id))}
        failed_deliveries = db.scalars(
            sa.select(WebhookDelivery).where(
                WebhookDelivery.organization_id == org_id,
                sa.or_(WebhookDelivery.status == "ABANDONED", sa.and_(WebhookDelivery.status == "PENDING", WebhookDelivery.attempts > 0)),
            ).order_by(WebhookDelivery.created_at.desc()).limit(10)
        ).all()
        for d in failed_deliveries:
            ep = endpoints.get(d.endpoint_id)
            recent_webhook_failures.append({
                "id": str(d.id),
                "event_type": d.event_type,
                "status": d.status,
                "attempts": d.attempts,
                "last_status_code": d.last_status_code,
                "last_error": d.last_error,
                "endpoint_url": ep.url if ep else None,
                "created_at": aware(d.created_at),
            })

    quota = quota_for(db, partner_id, environment)
    used = month_usage(db, partner_id, environment, today)
    monthly_quota = quota.monthly_quota if quota else 0
    quota_pct = round(min((used / monthly_quota) * 100.0, 100.0), 1) if monthly_quota else 0.0

    distribution: dict[str, int] = defaultdict(int)
    for row in usage_rows(db, partner_id, environment, today - timedelta(days=29), today):
        if row.metric.startswith("service:"):
            distribution[row.metric.removeprefix("service:")] += row.requests

    err_query = sa.select(PartnerApiLog.status_code, PartnerApiLog.error_code, sa.func.count()).where(
        PartnerApiLog.partner_id == partner_id,
        PartnerApiLog.environment == environment,
        PartnerApiLog.created_at >= start_dt,
        PartnerApiLog.status_code >= 400,
    )
    if end_dt is not None:
        err_query = err_query.where(PartnerApiLog.created_at < end_dt)
    errors = db.execute(err_query.group_by(PartnerApiLog.status_code, PartnerApiLog.error_code)
                        .order_by(sa.func.count().desc()).limit(10)).all()

    recent_api_errors = [
        {
            "id": str(row.id),
            "request_id": str(row.request_id),
            "method": row.method,
            "endpoint": row.endpoint,
            "status_code": row.status_code,
            "error_code": row.error_code,
            "error_message": row.error_message,
            "created_at": aware(row.created_at),
        }
        for row in db.scalars(
            sa.select(PartnerApiLog).where(
                PartnerApiLog.partner_id == partner_id,
                PartnerApiLog.environment == environment,
                PartnerApiLog.status_code >= 400,
            ).order_by(PartnerApiLog.created_at.desc()).limit(10)
        ).all()
    ]

    eligible_completed = pass_count + review_count + fail_count
    verification_success_rate = round(pass_count / eligible_completed, 4) if eligible_completed else None

    return {
        "environment": environment,
        "environment_ready": environment_row is not None,
        "period_days": period_days,
        "stats": {
            "total_requests": total, "successful_requests": successes, "failed_requests": total - successes,
            "test_verifications": verification_counts["total"], "successful_verifications": verification_counts["passed"],
            "pending_requests": pending,
            "monthly_quota": monthly_quota,
            "monthly_used": used,
            "remaining_monthly_quota": max(monthly_quota - used, 0),
            "quota_percentage": quota_pct,
            "success_rate": round(successes / total, 4) if total else None,
        },
        "verification_stats": {
            "total_sessions": total_sessions,
            "completed_eligible": eligible_completed,
            "pass_count": pass_count,
            "review_count": review_count,
            "fail_count": fail_count,
            "technical_error_count": technical_error_count,
            "expired_count": expired_count,
            "cancelled_count": cancelled_count,
            "in_progress_count": in_progress_count,
            "verification_success_rate": verification_success_rate,
            "success_rate_formula": "completed PASS sessions / completed eligible sessions (PASS + REVIEW + FAIL)",
            "success_rate_numerator": pass_count,
            "success_rate_denominator": eligible_completed,
        },
        "applications": app_options,
        "verification_by_document": [
            {"document_type": doc, **vals} for doc, vals in sorted(by_doc.items())
        ],
        "recent_verifications": recent_verifications,
        "recent_api_errors": recent_api_errors,
        "recent_webhook_failures": recent_webhook_failures,
        "charts": series(db, partner_id, environment, today) | {
            "verification_types": [{"type": key, "requests": value} for key, value in sorted(distribution.items())],
            "errors": [{"status_code": code, "error_code": reason or "HTTP_ERROR", "count": count} for code, reason, count in errors],
        },
        "recent_activity": recent_activity(db, partner_id, environment, 15),
    }


ACTIVITY_LABELS = {
    "API_KEY_REVOKED_BY_ADMIN": "API key revoked by KYC platform support", "LOGIN_FAILED": "Failed sign-in",
    "ANNOUNCEMENT_SENT": "Notice from KYC platform support",
    "ANNOUNCEMENT_WITHDRAWN": "Notice withdrawn by KYC platform support",
    "ACCOUNT_LOCKED": "Account locked after failed sign-ins",
    "API_KEY_CREATED": "API key created", "API_KEY_ROTATED": "API key rotated", "API_KEY_REVOKED": "API key revoked",
    "WEBHOOK_CREATED": "Webhook added", "WEBHOOK_UPDATED": "Webhook changed", "WEBHOOK_DELETED": "Webhook removed",
    "WEBHOOK_SECRET_ROTATED": "Webhook signing secret rotated", "WEBHOOK_TEST_SENT": "Test webhook sent",
    "WEBHOOK_RETRIED": "Webhook delivery retried", "ENVIRONMENT_PROVISIONED": "Environment provisioned",
    "TEST_VERIFICATION_RUN": "Test verification", "PROFILE_UPDATED": "Company profile changed", "PROFILE_LOGO_UPDATED": "Company logo changed",
    "PROFILE_LOGO_REMOVED": "Company logo removed",
    "SECURITY_SETTINGS_UPDATED": "Security settings changed", "GO_LIVE_SUBMITTED": "Go Live request submitted",
    "GO_LIVE_APPROVED": "Production access approved", "GO_LIVE_REJECTED": "Go Live request declined",
    "GO_LIVE_INFO_REQUESTED": "More information requested for Go Live",
    "APPLICATION_INFO_REQUESTED": "More information requested for application",
    "APPLICATION_CREATED": "Application created", "APPLICATION_CONFIGURED": "Application changed",
    "APPLICATION_ENABLED": "Application enabled", "APPLICATION_DISABLED": "Application disabled",
    "APPLICATION_CREDENTIAL_CREATED": "Application credential created", "APPLICATION_CREDENTIAL_REVOKED": "Application credential revoked",
    "VERIFICATION_REPORT_DOWNLOADED": "Verification report downloaded",
    "VERIFICATION_PDF_REPORT_DOWNLOADED": "Verification PDF report downloaded",
    "VERIFICATION_CANCELLED": "Verification session cancelled",
    "VERIFICATION_RETRY_STARTED": "New verification attempt started",
    "SUPPORT_ISSUE_SUBMITTED": "Support issue submitted",
    "QUOTA_UPDATED": "Quota changed by the platform", "MEMBER_INVITED": "Team member invited",
    "MEMBER_JOINED": "Team member accepted invitation", "MEMBER_ROLE_CHANGED": "Team role changed",
    "MEMBER_DISABLED": "Team member disabled", "MEMBER_ENABLED": "Team member enabled",
    "MEMBER_REMOVED": "Team member removed", "SUBSCRIPTION_CHANGED": "Subscription plan updated",
    "INVOICE_CREATED": "Invoice generated", "INVOICE_ISSUED": "Invoice issued", "PAYMENT_RECORDED": "Payment recorded",
    "KYB_SUBMITTED": "KYB verification submitted", "KYB_UPDATED": "KYB verification status updated",
    "SENSITIVE_EVIDENCE_ACCESSED": "Sensitive verification evidence accessed",
}


def recent_activity(db: Session, partner_id: UUID, environment: str, limit: int) -> list[dict]:
    audits = db.scalars(sa.select(PartnerAuditLog).where(
        PartnerAuditLog.partner_id == partner_id,
        sa.or_(PartnerAuditLog.environment == environment, PartnerAuditLog.environment.is_(None)))
        .order_by(PartnerAuditLog.created_at.desc()).limit(limit)).all()
    items = [{"type": "configuration", "action": row.action, "label": ACTIVITY_LABELS.get(row.action, row.action.replace("_", " ").capitalize()),
              "actor": row.actor_id, "target": row.target_id, "environment": row.environment,
              "at": aware(row.created_at)} for row in audits if row.action not in {"SIGNED_IN"}]
    requests = db.scalars(sa.select(PartnerApiLog).where(PartnerApiLog.partner_id == partner_id,
                                                         PartnerApiLog.environment == environment)
                          .order_by(PartnerApiLog.created_at.desc()).limit(limit)).all()
    for row in requests:
        failed = row.status_code >= 400
        items.append({"type": "api_error" if failed else "api_request", "action": "API_ERROR" if failed else "API_REQUEST",
                      "label": f"{row.method} {row.endpoint} → {row.status_code}" + (f" ({row.error_code})" if row.error_code else ""),
                      "actor": row.api_key_prefix, "target": str(row.request_id), "environment": row.environment,
                      "at": aware(row.created_at)})
    items.sort(key=lambda item: item["at"], reverse=True)
    return items[:limit]
