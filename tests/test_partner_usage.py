"""Partner API logs, usage counters, quota enforcement and superadmin quota controls."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.partner_models import PartnerApiLog, PartnerAuditLog, PartnerQuota, PartnerUsage
from kyc.partners.usage import counted, purge_logs, service_for
from tests.partner_helpers import PortalCase


class PartnerUsageTests(PortalCase):
    async def api_call(self, secret, org, path="/v1/document-types", **headers):
        return await self.browser().get(path, headers={"X-API-Key": secret, "X-Organization-ID": org} | headers)

    async def setup_partner(self):
        browser, body = await self.approved_partner()
        org = await self.environment_org(browser)
        key, secret = await self.sandbox_key(browser)
        return browser, body, org, key, secret

    async def partner_id(self, browser) -> str:
        code, me, _ = await browser.get("/api/partner/auth/me")
        return me["partner"]["id"]

    async def set_quota(self, browser, environment="SANDBOX", **values):
        partner_id = await self.partner_id(browser)
        admin = await self.admin()
        code, current, _ = await admin.get(f"/api/admin/partners/{partner_id}/quotas")
        self.assertEqual(code, 200, current)
        body = {key: current["environments"][environment]["quota"][key]
                for key in ("monthly_quota", "daily_limit", "requests_per_minute", "allowed_services")} | values
        code, updated, _ = await admin.put(f"/api/admin/partners/{partner_id}/quotas/{environment}", body)
        self.assertEqual(code, 200, updated)
        return updated

    def test_service_classification(self):
        self.assertEqual(service_for("/v1/kyc/abc/documents/front"), "DOCUMENT")
        self.assertEqual(service_for("/v1/kyc/abc/selfie"), "FACE_MATCH")
        self.assertEqual(service_for("/v1/kyc/abc/liveness/frames"), "LIVENESS")
        self.assertEqual(service_for("/v1/kyc/sessions"), "SESSION")
        self.assertEqual(service_for("/v1/document-types"), "OTHER")

    def test_liveness_frames_and_device_polling_are_not_counted(self):
        self.assertFalse(counted("/v1/kyc/{session_id}/liveness/guide", "POST", bearer=True))
        self.assertFalse(counted("/v1/verification-sessions/{session_id}/capture-status", "GET", bearer=True))
        self.assertFalse(counted("/v1/kyc/{session_id}", "GET", bearer=True))
        self.assertTrue(counted("/v1/kyc/{session_id}/documents", "POST", bearer=True))
        self.assertTrue(counted("/v1/kyc/{session_id}/liveness", "POST", bearer=True))
        self.assertTrue(counted("/v1/kyc/{session_id}/result", "GET", bearer=False))

    async def test_calls_are_logged_without_secrets_and_counted(self):
        browser, _, org, key, secret = await self.setup_partner()
        code, _, headers = await self.api_call(secret, org)
        self.assertEqual(code, 200)
        request_id = headers["x-request-id"]
        code, _, _ = await self.api_call(secret, org, "/v1/kyc/00000000-0000-0000-0000-000000000000/result")
        self.assertGreaterEqual(code, 400)
        pid = UUID(await self.partner_id(browser))
        with Session(self.engine) as db:
            logs = db.scalars(sa.select(PartnerApiLog).where(PartnerApiLog.partner_id == pid).order_by(PartnerApiLog.created_at)).all()
            usage = {row.metric: row.requests for row in db.scalars(sa.select(PartnerUsage).where(PartnerUsage.partner_id == pid))}
        self.assertEqual(len(logs), 2)
        stored = json.dumps([{column.name: str(getattr(row, column.name)) for column in PartnerApiLog.__table__.columns}
                             for row in logs])
        self.assertNotIn(secret, stored)
        self.assertNotIn("00000000-0000-0000-0000-000000000000", stored)  # route templates, never raw paths
        self.assertEqual(logs[0].api_key_prefix, key["key_prefix"])
        self.assertEqual(logs[0].endpoint, "/v1/document-types")
        self.assertEqual(logs[1].endpoint, "/v1/kyc/{session_id}/result")
        self.assertEqual(usage["ALL"], 2)
        # Search, filter and detail.
        code, found, _ = await browser.get("/api/partner/logs?environment=SANDBOX")
        self.assertEqual((code, found["total"]), (200, 2), found)
        code, errors, _ = await browser.get("/api/partner/logs?status=error")
        self.assertEqual([item["endpoint"] for item in errors["items"]], ["/v1/kyc/{session_id}/result"])
        code, by_id, _ = await browser.get(f"/api/partner/logs?request_id={request_id}")
        self.assertEqual(by_id["total"], 1)
        code, by_endpoint, _ = await browser.get("/api/partner/logs?endpoint=document")
        self.assertEqual(by_endpoint["total"], 1)
        code, detail, _ = await browser.get(f"/api/partner/logs/{by_id['items'][0]['id']}")
        self.assertEqual((code, detail["credential"], detail["client_network"]), (200, "api_key", "127.0.0.0/24"))
        code, _, _ = await browser.get("/api/partner/logs?from=2026-01-10&to=2026-01-01")
        self.assertEqual(code, 422)
        code, report, _ = await browser.get("/api/partner/usage?environment=SANDBOX")
        self.assertEqual(code, 200, report)
        self.assertEqual(report["consumption"]["today"]["used"], 2)
        self.assertEqual(report["consumption"]["month"]["limit"], report["quota"]["monthly_quota"])
        self.assertEqual(sum(day["requests"] for day in report["charts"]["daily"]), 2)

    async def test_other_organizations_are_not_logged(self):
        await self.setup_partner()
        count = sa.select(sa.func.count()).select_from(PartnerApiLog)
        with Session(self.engine) as db:
            before = db.scalar(count)
        code, _, _ = await self.api_call("not-a-key", str(self.org))
        self.assertEqual(code, 401)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(count), before)

    async def test_daily_monthly_service_and_rate_limits(self):
        browser, _, org, _, secret = await self.setup_partner()
        await self.set_quota(browser, daily_limit=2, monthly_quota=10)
        for _ in range(2):
            code, _, _ = await self.api_call(secret, org)
            self.assertEqual(code, 200)
        code, refused, headers = await self.api_call(secret, org)
        self.assertEqual(code, 429, refused)
        self.assertIn("daily", refused["detail"])
        self.assertTrue(int(headers["retry-after"]) > 0)
        partner_id = UUID(await self.partner_id(browser))
        with Session(self.engine) as db:  # the refusal is logged but does not use up quota
            self.assertEqual(db.scalar(sa.select(PartnerUsage.requests).where(PartnerUsage.partner_id == partner_id, PartnerUsage.metric == "ALL")), 2)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PartnerApiLog).where(PartnerApiLog.partner_id == partner_id)), 3)
        # Monthly quota counts earlier days too.
        await self.set_quota(browser, daily_limit=5, monthly_quota=5)
        today = datetime.now(timezone.utc).date()
        with Session(self.engine) as db, db.begin():
            if today.day > 1:  # earlier usage this month
                db.add(PartnerUsage(partner_id=partner_id, environment="SANDBOX", day=today.replace(day=1), metric="ALL", requests=3))
            else:
                db.execute(sa.update(PartnerUsage).where(PartnerUsage.partner_id == partner_id, PartnerUsage.metric == "ALL").values(requests=5))
        code, refused, _ = await self.api_call(secret, org)
        self.assertEqual(code, 429, refused)
        if today.day > 1:  # on the 1st the daily limit is reached by the same requests
            self.assertIn("monthly", refused["detail"])
        # Services that are not enabled are refused before any processing.
        await self.set_quota(browser, daily_limit=100, monthly_quota=1000, allowed_services=["OCR", "MRZ"])
        code, refused, _ = await self.browser().post("/v1/kyc/00000000-0000-0000-0000-000000000000/selfie", {},
                                                     headers={"X-API-Key": secret, "X-Organization-ID": org})
        self.assertEqual(code, 403, refused)
        self.assertIn("FACE_MATCH", refused["detail"])
        # Per-minute: the lower of the key's and the environment's limit.
        # Earlier calls this minute already used the single request allowed.
        await self.set_quota(browser, requests_per_minute=1)
        code, refused, _ = await self.api_call(secret, org)
        self.assertEqual(code, 429, refused)
        with Session(self.engine) as db:
            reasons = {row.error_code for row in db.scalars(sa.select(PartnerApiLog).where(PartnerApiLog.partner_id == partner_id))}
        self.assertTrue({"DAILY_QUOTA_EXCEEDED", "SERVICE_NOT_ENABLED", "RATE_LIMITED"} <= reasons, reasons)

    async def test_admin_quota_controls_are_validated_and_audited(self):
        browser, *_ = await self.setup_partner()
        partner_id = await self.partner_id(browser)
        admin = await self.admin()
        body = {"monthly_quota": 50, "daily_limit": 60, "requests_per_minute": 10, "allowed_services": ["OCR"]}
        code, _, _ = await admin.put(f"/api/admin/partners/{partner_id}/quotas/SANDBOX", body)
        self.assertEqual(code, 422)  # daily above monthly
        code, _, _ = await admin.put(f"/api/admin/partners/{partner_id}/quotas/PRODUCTION", body | {"daily_limit": 5})
        self.assertEqual(code, 404)  # no production before Go Live
        code, _, _ = await admin.put(f"/api/admin/partners/{partner_id}/quotas/SANDBOX", body | {"allowed_services": ["PAYMENTS"]})
        self.assertEqual(code, 422)
        code, updated, _ = await admin.put(f"/api/admin/partners/{partner_id}/quotas/SANDBOX", body | {"daily_limit": 5})
        self.assertEqual((code, updated["quota"]["monthly_quota"]), (200, 50))
        # Partners cannot change their own quota.
        code, _, _ = await browser.put(f"/api/admin/partners/{partner_id}/quotas/SANDBOX", body | {"daily_limit": 5})
        self.assertEqual(code, 401)
        with Session(self.engine) as db:
            quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == UUID(partner_id), PartnerQuota.environment == "SANDBOX"))
            audit = db.scalar(sa.select(PartnerAuditLog).where(PartnerAuditLog.partner_id == UUID(partner_id), PartnerAuditLog.action == "QUOTA_UPDATED"))
        self.assertEqual((quota.daily_limit, quota.allowed_services), (5, ["OCR"]))
        self.assertEqual(audit.event_metadata["new_daily_limit"], 5)
        self.assertIn("monthly_quota", audit.event_metadata["changed"])

    async def test_logs_need_permission_and_stay_with_their_partner(self):
        browser, _, org, _, secret = await self.setup_partner()
        await self.api_call(secret, org)
        other, _ = await self.approved_partner()
        code, found, _ = await other.get("/api/partner/logs")
        self.assertEqual((code, found["total"]), (200, 0))
        code, mine, _ = await browser.get("/api/partner/logs")
        code, _, _ = await other.get(f"/api/partner/logs/{mine['items'][0]['id']}")
        self.assertEqual(code, 404)
        code, _, _ = await self.browser().get("/api/partner/logs")
        self.assertEqual(code, 401)

    async def test_retention_purge(self):
        browser, _, org, _, secret = await self.setup_partner()
        await self.api_call(secret, org)
        await self.api_call(secret, org)
        pid = UUID(await self.partner_id(browser))
        with Session(self.engine) as db, db.begin():
            row = db.scalars(sa.select(PartnerApiLog).where(PartnerApiLog.partner_id == pid)).first()
            row.created_at = datetime.now(timezone.utc) - timedelta(days=100)
        self.assertEqual(purge_logs(lambda: Session(self.engine), 90), 1)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PartnerApiLog).where(PartnerApiLog.partner_id == pid)), 1)
