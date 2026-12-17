"""Partner dashboard: statistics, charts and recent activity for one environment.

Everything is computed from recorded data: request logs and daily usage counters
(written by kyc.partners.usage for every partner-key API call and playground run),
sandbox test verifications, and the environment tenant's own KYC sessions.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import KYCSession
from kyc.db.partner_models import PartnerApiLog, PartnerAuditLog, PartnerQuota, PartnerTestVerification, PartnerUsage
from kyc.domain.state_machine import TERMINAL_STATUSES
from kyc.partners.context import enter_environment
from kyc.partners.service import aware, environments

TOTAL = "ALL"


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


def dashboard(db: Session, partner_id: UUID, environment: str) -> dict:
    today = datetime.now(timezone.utc).date()
    since = datetime.now(timezone.utc) - timedelta(days=30)
    counts = db.execute(sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(sa.case((PartnerApiLog.status_code < 400, 1), else_=0)), 0))
                        .where(PartnerApiLog.partner_id == partner_id, PartnerApiLog.environment == environment,
                               PartnerApiLog.created_at >= since)).one()
    total, successes = int(counts[0]), int(counts[1])
    verification_counts = {"total": 0, "passed": 0}
    if environment == "SANDBOX":
        row = db.execute(sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(sa.case((PartnerTestVerification.decision == "PASS", 1), else_=0)), 0))
                         .where(PartnerTestVerification.partner_id == partner_id,
                                PartnerTestVerification.created_at >= since)).one()
        verification_counts = {"total": int(row[0]), "passed": int(row[1])}
    pending = 0
    environment_row = environments(db, partner_id).get(environment)
    if environment_row is not None:
        enter_environment(db, environment_row.organization_id)
        pending = int(db.scalar(sa.select(sa.func.count()).select_from(KYCSession).where(
            KYCSession.organization_id == environment_row.organization_id,
            KYCSession.status.not_in([status.value for status in TERMINAL_STATUSES]))) or 0)
    quota = quota_for(db, partner_id, environment)
    used = month_usage(db, partner_id, environment, today)
    distribution: dict[str, int] = defaultdict(int)
    for row in usage_rows(db, partner_id, environment, today - timedelta(days=29), today):
        if row.metric.startswith("service:"):
            distribution[row.metric.removeprefix("service:")] += row.requests
    errors = db.execute(sa.select(PartnerApiLog.status_code, PartnerApiLog.error_code, sa.func.count())
                        .where(PartnerApiLog.partner_id == partner_id, PartnerApiLog.environment == environment,
                               PartnerApiLog.created_at >= since, PartnerApiLog.status_code >= 400)
                        .group_by(PartnerApiLog.status_code, PartnerApiLog.error_code)
                        .order_by(sa.func.count().desc()).limit(10)).all()
    return {
        "environment": environment,
        "environment_ready": environment_row is not None,
        "period_days": 30,
        "stats": {
            "total_requests": total, "successful_requests": successes, "failed_requests": total - successes,
            "test_verifications": verification_counts["total"], "successful_verifications": verification_counts["passed"],
            "pending_requests": pending,
            "monthly_quota": quota.monthly_quota if quota else 0,
            "monthly_used": used,
            "remaining_monthly_quota": max((quota.monthly_quota if quota else 0) - used, 0),
            "success_rate": round(successes / total, 4) if total else None,
        },
        "charts": series(db, partner_id, environment, today) | {
            "verification_types": [{"type": key, "requests": value} for key, value in sorted(distribution.items())],
            "errors": [{"status_code": code, "error_code": reason or "HTTP_ERROR", "count": count} for code, reason, count in errors],
        },
        "recent_activity": recent_activity(db, partner_id, environment, 15),
    }


ACTIVITY_LABELS = {
    "API_KEY_REVOKED_BY_ADMIN": "API key revoked by KYC platform support", "LOGIN_FAILED": "Failed sign-in",
    "ACCOUNT_LOCKED": "Account locked after failed sign-ins",
    "API_KEY_CREATED": "API key created", "API_KEY_ROTATED": "API key rotated", "API_KEY_REVOKED": "API key revoked",
    "WEBHOOK_CREATED": "Webhook added", "WEBHOOK_UPDATED": "Webhook changed", "WEBHOOK_DELETED": "Webhook removed",
    "WEBHOOK_SECRET_ROTATED": "Webhook signing secret rotated", "WEBHOOK_TEST_SENT": "Test webhook sent",
    "WEBHOOK_RETRIED": "Webhook delivery retried", "ENVIRONMENT_PROVISIONED": "Environment provisioned",
    "TEST_VERIFICATION_RUN": "Test verification", "PROFILE_UPDATED": "Company profile changed", "PROFILE_LOGO_UPDATED": "Company logo changed",
    "PROFILE_LOGO_REMOVED": "Company logo removed",
    "SECURITY_SETTINGS_UPDATED": "Security settings changed", "GO_LIVE_SUBMITTED": "Go Live request submitted",
    "GO_LIVE_APPROVED": "Production access approved", "GO_LIVE_REJECTED": "Go Live request declined",
    "APPLICATION_CREATED": "Application created", "APPLICATION_CONFIGURED": "Application changed",
    "APPLICATION_ENABLED": "Application enabled", "APPLICATION_DISABLED": "Application disabled",
    "APPLICATION_CREDENTIAL_CREATED": "Application credential created", "APPLICATION_CREDENTIAL_REVOKED": "Application credential revoked",
    "VERIFICATION_REPORT_DOWNLOADED": "Verification report downloaded",
    "QUOTA_UPDATED": "Quota changed by the platform", "MEMBER_INVITED": "Team member invited", "MEMBER_ROLE_CHANGED": "Team role changed", "MEMBER_REMOVED": "Team member removed",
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
