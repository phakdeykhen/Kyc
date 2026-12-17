"""Go Live: readiness from the sandbox, the partner's request, superadmin approval and production keys."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import KYCSession
from kyc.db.partner_models import PartnerQuota, PlatformNotification
from kyc.domain.enums import SessionStatus
from tests.partner_helpers import PortalCase

SUBMISSION = {
    "production_use_case": "Verify new customers' Cambodian ID cards when they open a savings account in our app.",
    "estimated_monthly_volume": 5000, "integration_status": "COMPLETE",
    "security_contact_name": "Sok Dara", "security_contact_email": "security@example.com",
    "compliance": {"lawful_basis": True, "privacy_notice": True, "data_protection": True, "terms_accepted": True},
}


class GoLiveTests(PortalCase):
    async def prepare_tested_sandbox(self, browser):
        """A sandbox with one successful API call and one finished verification."""
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        headers = {"X-API-Key": secret, "X-Organization-ID": org}
        code, created, _ = await self.browser().post(
            "/v1/kyc/sessions", {"user_id": "go-live-test", "country": "KH", "expected_document_type": "KH_NATIONAL_ID",
                                 "verification_level": "DOCUMENT_ONLY"}, headers=headers | {"Idempotency-Key": "go-live-1"})
        self.assertEqual(code, 201, created)
        with Session(self.engine) as db, db.begin():
            db.execute(sa.update(KYCSession).where(KYCSession.id == UUID(created["session_id"]))
                       .values(status=SessionStatus.VERIFIED))

    async def test_request_needs_a_prepare_tested_sandbox_then_approval_opens_production(self):
        browser, _ = await self.approved_partner()
        code, overview, _ = await browser.get("/api/partner/go-live")
        self.assertEqual(code, 200, overview)
        self.assertEqual(overview["production_status"], "NOT_REQUESTED")
        self.assertFalse(overview["can_submit"])
        code, refused, _ = await browser.post("/api/partner/go-live", SUBMISSION)
        self.assertEqual(code, 409, refused)
        self.assertIn("sandbox", refused["detail"])
        code, refused, _ = await browser.post("/api/partner/api-keys", {"environment": "PRODUCTION", "name": "Live"})
        self.assertEqual(code, 409, refused)  # no production environment yet

        await self.prepare_tested_sandbox(browser)
        code, overview, _ = await browser.get("/api/partner/go-live")
        self.assertTrue(overview["readiness"]["ready"], overview)
        self.assertTrue(overview["can_submit"])
        unconfirmed = SUBMISSION | {"compliance": SUBMISSION["compliance"] | {"terms_accepted": False}}
        code, refused, _ = await browser.post("/api/partner/go-live", unconfirmed)
        self.assertEqual(code, 422, refused)
        code, submitted, _ = await browser.post("/api/partner/go-live", SUBMISSION)
        self.assertEqual(code, 201, submitted)
        self.assertEqual(submitted["status"], "SUBMITTED")
        code, refused, _ = await browser.post("/api/partner/go-live", SUBMISSION)
        self.assertEqual(code, 409, refused)  # one open request at a time

        admin = await self.admin()
        code, inbox, _ = await admin.get("/api/admin/go-live?status=SUBMITTED")
        self.assertEqual(code, 200, inbox)
        item = next(row for row in inbox["items"] if row["id"] == submitted["id"])
        self.assertEqual(item["estimated_monthly_volume"], 5000)
        with Session(self.engine) as db:
            kinds = set(db.scalars(sa.select(PlatformNotification.kind)))
        self.assertIn("GO_LIVE_SUBMITTED", kinds)
        code, approved, _ = await admin.post(f"/api/admin/go-live/{submitted['id']}/approve", {"note": "Use case checked."})
        self.assertEqual(code, 200, approved)
        self.assertEqual(approved["status"], "APPROVED")
        code, again, _ = await admin.post(f"/api/admin/go-live/{submitted['id']}/approve", {"note": "Twice."})
        self.assertEqual(code, 409, again)

        code, overview, _ = await browser.get("/api/partner/go-live")
        self.assertEqual(overview["production_status"], "APPROVED")
        self.assertFalse(overview["can_submit"])
        code, environments, _ = await browser.get("/api/partner/environments")
        production = next(row for row in environments["environments"] if row["environment"] == "PRODUCTION")
        self.assertTrue(production["available"], production)
        code, created, _ = await browser.post("/api/partner/api-keys", {"environment": "PRODUCTION", "name": "Live"})
        self.assertEqual(code, 201, created)
        self.assertTrue(created["secret"].startswith("kyc_live_"))
        _, me, _ = await browser.get("/api/partner/auth/me")
        partner_id = UUID(me["partner"]["id"])
        with Session(self.engine) as db:
            quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == partner_id,
                                                            PartnerQuota.environment == "PRODUCTION"))
        self.assertEqual(quota.daily_limit, self.settings.production_daily_limit)
        self.assertIn("GO_LIVE_APPROVED", await self.audit_actions(browser))

    async def test_rejected_request_can_be_sent_again(self):
        browser, _ = await self.approved_partner()
        await self.prepare_tested_sandbox(browser)
        code, submitted, _ = await browser.post("/api/partner/go-live", SUBMISSION)
        self.assertEqual(code, 201, submitted)
        admin = await self.admin()
        code, rejected, _ = await admin.post(f"/api/admin/go-live/{submitted['id']}/reject", {"note": "Describe the data retention."})
        self.assertEqual((code, rejected["status"]), (200, "REJECTED"), rejected)
        code, overview, _ = await browser.get("/api/partner/go-live")
        self.assertEqual(overview["production_status"], "REJECTED")
        self.assertEqual(overview["request"]["decision_note"], "Describe the data retention.")
        self.assertTrue(overview["can_submit"])
        code, environments, _ = await browser.get("/api/partner/environments")
        production = next(row for row in environments["environments"] if row["environment"] == "PRODUCTION")
        self.assertFalse(production["available"])
        code, again, _ = await browser.post("/api/partner/go-live", SUBMISSION)
        self.assertEqual(code, 201, again)

    async def test_only_the_partner_side_and_admins_reach_their_routes(self):
        browser, _ = await self.approved_partner()
        code, _, _ = await self.browser().get("/api/partner/go-live")
        self.assertEqual(code, 401)
        code, _, _ = await browser.get("/api/admin/go-live")
        self.assertEqual(code, 401)
