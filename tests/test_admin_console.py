"""Superadmin console: every menu view answers with real data, keys can be revoked, failed sign-ins are recorded."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import ApiKey, KYCSession
from kyc.db.partner_models import PartnerAuditLog
from kyc.domain.enums import SessionStatus
from tests.partner_helpers import PortalCase

APP = {"name": "Wallet", "workflows": {"onboarding": {"country": "KH", "expected_document_type": "KH_NATIONAL_ID"}},
       "return_urls": ["https://1.1.1.1/return"], "branding": {"display_name": "Wallet"}}

READ_ONLY = [
    "/api/admin/console/partner-status", "/api/admin/console/kyb", "/api/admin/console/subscriptions",
    "/api/admin/console/plans", "/api/admin/console/usage", "/api/admin/console/usage?warnings_only=true",
    "/api/admin/console/applications", "/api/admin/console/keys", "/api/admin/console/keys?kind=APPLICATION",
    "/api/admin/console/permissions", "/api/admin/console/scopes", "/api/admin/console/rate-limits",
    "/api/admin/console/kyc/documents", "/api/admin/console/kyc/face", "/api/admin/console/kyc/liveness",
    "/api/admin/console/kyc/ocr", "/api/admin/console/kyc/failures", "/api/admin/console/api-versions",
    "/api/admin/console/api-usage", "/api/admin/console/webhooks", "/api/admin/console/logs?outcome=ERRORS",
    "/api/admin/console/invoices", "/api/admin/console/invoices?view=OUTSTANDING", "/api/admin/console/billable-usage",
    "/api/admin/console/sandbox-limits", "/api/admin/console/audit", "/api/admin/console/logins",
    "/api/admin/console/failed-logins", "/api/admin/console/rbac", "/api/admin/console/ip-allowlists",
    "/api/admin/console/rotation", "/api/admin/console/health", "/api/admin/console/jobs", "/api/admin/console/admins",
    *(f"/api/admin/console/config/{section}" for section in ("kyc", "rules", "retention", "ocr", "face", "api", "documents", "countries")),
]


class AdminConsoleTests(PortalCase):
    async def seeded(self):
        """A partner with a portal key, an application credential and a rejected verification."""
        browser, body = await self.approved_partner()
        org = await self.environment_org(browser)
        key, secret = await self.sandbox_key(browser)
        code, app, _ = await browser.post("/api/partner/applications", APP)
        self.assertEqual(code, 201, app)
        code, issued, _ = await browser.post(f"/api/partner/applications/{app['id']}/credentials", {"name": "Backend"})
        self.assertEqual(code, 201, issued)
        code, created, _ = await self.browser().post(
            "/v1/kyc/sessions", {"user_id": "console-1", "country": "KH", "expected_document_type": "KH_NATIONAL_ID",
                                 "verification_level": "DOCUMENT_ONLY"},
            headers={"X-API-Key": secret, "X-Organization-ID": org, "Idempotency-Key": "console-session-1"})
        self.assertEqual(code, 201, created)
        with Session(self.engine) as db, db.begin():
            db.execute(sa.update(KYCSession).where(KYCSession.id == UUID(created["session_id"])).values(status=SessionStatus.REJECTED))
        return browser, body, org, key, app, issued

    async def test_every_view_answers_and_shows_the_partner(self):
        browser, body, org, key, app, issued = await self.seeded()
        admin = await self.admin()
        for path in READ_ONLY:
            code, payload, _ = await admin.get(path)
            self.assertEqual(code, 200, f"{path}: {payload}")
            self.assertIn("items", payload, path)
            self.assertIn("summary", payload, path)

        company = body["company_name"]
        code, keys, _ = await admin.get("/api/admin/console/keys")
        mine = [row for row in keys["items"] if row["partner"]["company_name"] == company]
        self.assertEqual({row["kind"] for row in mine}, {"PORTAL", "APPLICATION"})
        self.assertNotIn(issued["secret"], str(keys))  # prefixes only
        code, apps, _ = await admin.get("/api/admin/console/applications")
        row = next(item for item in apps["items"] if item["id"] == app["id"])
        self.assertEqual((row["credentials"], row["workflows"]), (1, ["onboarding"]))
        self.assertTrue(row["created_by"])  # the partner user who created it
        code, usage, _ = await admin.get("/api/admin/console/usage?page_size=200")
        self.assertTrue(any(item["partner"]["company_name"] == company for item in usage["items"]))
        code, billable, _ = await admin.get("/api/admin/console/billable-usage")
        self.assertEqual(code, 200, billable)  # sandbox-only partners are not billable
        self.assertFalse(any(item["partner"]["company_name"] == company for item in billable["items"]))
        code, health, _ = await admin.get("/api/admin/console/health")
        self.assertTrue(any(item["name"] == "postgresql" for item in health["items"]))
        code, documents, _ = await admin.get("/api/admin/console/config/documents")
        self.assertIn("KH_NATIONAL_ID", [item["name"] for item in documents["items"]])
        code, rules, _ = await admin.get("/api/admin/console/config/api")
        self.assertNotIn("secret", str(rules).lower())

    async def test_admin_can_revoke_a_partner_key_and_it_stops_working(self):
        browser, body, org, key, app, issued = await self.seeded()
        admin = await self.admin()
        credential = issued["credential"]
        code, before, _ = await self.browser().post(
            "/v1/verification-sessions", {"external_subject_id": "before-revoke", "workflow_id": "onboarding",
                                           "return_url": "https://1.1.1.1/return"},
            headers={"X-API-Key": issued["secret"], "X-Organization-ID": org, "Idempotency-Key": "before-revoke-1"})
        self.assertIn(code, (201, 503), before)  # accepted until revoked (503 only when hosted capture is off)
        code, refused, _ = await admin.post(f"/api/admin/console/keys/{credential['id']}/revoke", {"organization_id": org, "note": "x"})
        self.assertEqual(code, 422, refused)  # a reason is required
        code, done, _ = await admin.post(f"/api/admin/console/keys/{credential['id']}/revoke",
                                         {"organization_id": org, "note": "Leaked in a public repository."})
        self.assertEqual((code, done["status"]), (200, "REVOKED"), done)
        with Session(self.engine) as db:
            self.assertIsNotNone(db.scalar(sa.select(ApiKey.revoked_at).where(ApiKey.id == UUID(credential["id"]))))
        self.assertIn("API_KEY_REVOKED_BY_ADMIN", await self.audit_actions(browser))
        code, refused, _ = await self.browser().post(
            "/v1/verification-sessions", {"external_subject_id": "after-revoke", "workflow_id": "onboarding",
                                           "return_url": "https://1.1.1.1/return"},
            headers={"X-API-Key": issued["secret"], "X-Organization-ID": org, "Idempotency-Key": "after-revoke-1"})
        self.assertEqual(code, 401, refused)
        code, audit, _ = await admin.get("/api/admin/console/audit")
        self.assertIn("API_KEY_REVOKED_BY_ADMIN", [item["action"] for item in audit["items"]])
        code, _, _ = await admin.post("/api/admin/console/keys/00000000-0000-0000-0000-000000000000/revoke",
                                      {"organization_id": org, "note": "Not a real key."})
        self.assertEqual(code, 404)

    async def test_failed_sign_ins_and_lockouts_are_recorded_without_the_password(self):
        _, body = await self.register()
        for _ in range(5):
            code, _, _ = await self.browser().post("/api/partner/auth/login", {"email": body["owner_email"], "password": "Wrong-password-1!"})
            self.assertEqual(code, 401)
        code, _, _ = await self.browser().post("/api/partner/auth/login", {"email": "nobody@example.com", "password": "Wrong-password-1!"})
        self.assertEqual(code, 401)
        admin = await self.admin()
        code, failed, _ = await admin.get("/api/admin/console/failed-logins?page_size=50")
        self.assertEqual(code, 200, failed)
        actions = [item["action"] for item in failed["items"]]
        self.assertIn("ACCOUNT_LOCKED", actions)
        self.assertIn("LOGIN_FAILED", actions)
        self.assertNotIn("Wrong-password", str(failed))
        self.assertNotIn("nobody@example.com", str(failed))
        locked = next(tile for tile in failed["summary"] if tile["label"] == "Accounts locked now")
        self.assertGreaterEqual(locked["value"], 1)
        code, logins, _ = await admin.get("/api/admin/console/logins?who=ADMINS")
        self.assertIn("ADMIN_SIGNED_IN", [item["action"] for item in logins["items"]])

    async def test_partners_and_strangers_cannot_open_the_console(self):
        browser, _ = await self.approved_partner()
        for client in (browser, self.browser()):
            code, _, _ = await client.get("/api/admin/console/keys")
            self.assertEqual(code, 401)
            code, _, _ = await client.post("/api/admin/console/keys/00000000-0000-0000-0000-000000000000/revoke",
                                           {"organization_id": "00000000-0000-0000-0000-000000000000", "note": "Nope nope."})
            self.assertIn(code, (401, 403))


