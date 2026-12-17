"""Partner portal: verification management and applications."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import KYCSession
from kyc.domain.enums import SessionStatus
from kyc.partners.roles import permissions_for
from tests.partner_helpers import PortalCase

APP = {"name": "Savings app", "workflows": {"onboarding": {"country": "KH", "expected_document_type": "KH_NATIONAL_ID"}},
       "return_urls": ["https://1.1.1.1/return"], "branding": {"display_name": "Savings"}}


class VerificationManagementTests(PortalCase):
    async def make_sessions(self, browser):
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        headers = {"X-API-Key": secret, "X-Organization-ID": org}
        ids = []
        for number, reference in enumerate(("cust-42", "cust-77")):
            code, created, _ = await self.browser().post(
                "/v1/kyc/sessions", {"user_id": reference, "country": "KH", "expected_document_type": "KH_NATIONAL_ID",
                                     "verification_level": "DOCUMENT_ONLY"}, headers=headers | {"Idempotency-Key": f"verification-mgmt-{number}"})
            self.assertEqual(code, 201, created)
            ids.append(created["session_id"])
        with Session(self.engine) as db, db.begin():
            db.execute(sa.update(KYCSession).where(KYCSession.id == UUID(ids[1])).values(status=SessionStatus.EXPIRED))
        return ids

    async def test_list_search_filter_detail_and_audited_report(self):
        browser, _ = await self.approved_partner()
        first, second = await self.make_sessions(browser)
        code, listing, _ = await browser.get("/api/partner/verifications?environment=SANDBOX")
        self.assertEqual(code, 200, listing)
        self.assertEqual(listing["total"], 2)
        self.assertEqual(listing["summary"]["expired"], 1)
        expired = next(item for item in listing["items"] if item["id"] == second)
        self.assertEqual(expired["failure_reasons"], ["SESSION_EXPIRED"])
        self.assertEqual(expired["reference_id"], "cust-77")

        code, found, _ = await browser.get("/api/partner/verifications?search=CUST-4")
        self.assertEqual([item["id"] for item in found["items"]], [first])
        code, found, _ = await browser.get(f"/api/partner/verifications?search={second}")
        self.assertEqual([item["id"] for item in found["items"]], [second])
        code, found, _ = await browser.get("/api/partner/verifications?status=FINISHED")
        self.assertEqual([item["id"] for item in found["items"]], [second])
        code, found, _ = await browser.get("/api/partner/verifications?document_type=PASSPORT")
        self.assertEqual(found["total"], 0)
        code, _, _ = await browser.get("/api/partner/verifications?status=NOPE")
        self.assertEqual(code, 422)
        code, _, _ = await browser.get("/api/partner/verifications?from=2026-02-01&to=2026-01-01")
        self.assertEqual(code, 422)

        code, detail, _ = await browser.get(f"/api/partner/verifications/{first}")
        self.assertEqual(code, 200, detail)
        self.assertTrue(detail["identity_visible"])  # the owner may see identity data
        self.assertIn("result", detail)
        code, _, _ = await browser.get("/api/partner/verifications/00000000-0000-0000-0000-000000000000")
        self.assertEqual(code, 404)

        code, report, headers = await browser.get(f"/api/partner/verifications/{first}/report")
        self.assertEqual(code, 200, report)
        self.assertIn("attachment", headers["content-disposition"])
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(report["verification"]["id"], first)
        self.assertIn("VERIFICATION_REPORT_DOWNLOADED", await self.audit_actions(browser))

        code, _, _ = await browser.get("/api/partner/verifications?environment=PRODUCTION")
        self.assertEqual(code, 409)  # no production environment before Go Live

    def test_identity_data_and_reports_are_for_owners_and_admins(self):
        for role in ("OWNER", "ADMIN"):
            self.assertIn("verifications:report", permissions_for(role))
        for role in ("DEVELOPER", "VIEWER"):
            self.assertIn("verifications:read", permissions_for(role))
            self.assertNotIn("verifications:report", permissions_for(role))
        self.assertNotIn("verifications:read", permissions_for("BILLING"))


class ApplicationTests(PortalCase):
    async def test_create_configure_credentials_and_disable(self):
        browser, _ = await self.approved_partner()
        code, created, _ = await browser.post("/api/partner/applications?environment=SANDBOX", APP)
        self.assertEqual(code, 201, created)
        self.assertEqual((created["environment"], created["status"]), ("SANDBOX", "ACTIVE"))
        app_id = created["id"]

        code, refused, _ = await browser.post("/api/partner/applications", APP | {"return_urls": ["http://127.0.0.1/back"]})
        self.assertEqual(code, 422, refused)  # callback URLs must be public HTTPS
        code, refused, _ = await browser.post("/api/partner/applications", APP | {"rate_limit_per_minute": 100_000})
        self.assertEqual(code, 422, refused)  # above the environment's per-minute ceiling

        changed = APP | {"name": "Savings app v2", "return_urls": ["https://1.1.1.1/return", "https://1.0.0.1/back"]}
        code, updated, _ = await browser.put(f"/api/partner/applications/{app_id}", changed)
        self.assertEqual(code, 200, updated)
        self.assertEqual(updated["return_urls"], changed["return_urls"])

        code, issued, _ = await browser.post(f"/api/partner/applications/{app_id}/credentials", {"name": "Backend"})
        self.assertEqual(code, 201, issued)
        self.assertTrue(issued["secret"].startswith("kyc_test_"))
        code, listing, _ = await browser.get("/api/partner/applications")
        self.assertEqual(listing["items"][0]["active_credentials"], 1)
        code, creds, _ = await browser.get(f"/api/partner/applications/{app_id}/credentials")
        self.assertNotIn(issued["secret"], str(creds))  # secrets are never listed
        code, revoked, _ = await browser.delete(f"/api/partner/applications/{app_id}/credentials/{issued['credential']['id']}")
        self.assertEqual((code, revoked["status"]), (200, "REVOKED"), revoked)

        code, disabled, _ = await browser.post(f"/api/partner/applications/{app_id}/disable")
        self.assertEqual((code, disabled["status"]), (200, "DISABLED"))
        code, refused, _ = await browser.post(f"/api/partner/applications/{app_id}/credentials", {"name": "Again"})
        self.assertEqual(code, 409, refused)
        code, enabled, _ = await browser.post(f"/api/partner/applications/{app_id}/enable")
        self.assertEqual(enabled["status"], "ACTIVE")
        actions = await self.audit_actions(browser)
        for action in ("APPLICATION_CREATED", "APPLICATION_CONFIGURED", "APPLICATION_CREDENTIAL_CREATED",
                       "APPLICATION_CREDENTIAL_REVOKED", "APPLICATION_DISABLED"):
            self.assertIn(action, actions)

    async def test_application_credential_works_on_the_integration_api(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        code, created, _ = await browser.post("/api/partner/applications", APP)
        code, issued, _ = await browser.post(f"/api/partner/applications/{created['id']}/credentials", {"name": "Backend"})
        self.assertEqual(code, 201, issued)
        code, started, _ = await self.browser().post(
            "/v1/verification-sessions", {"external_subject_id": "cust-9", "workflow_id": "onboarding", "return_url": "https://1.1.1.1/return"},
            headers={"X-API-Key": issued["secret"], "X-Organization-ID": org, "Idempotency-Key": "application-credential-1"})
        self.assertIn(code, (201, 503), started)  # 503 only when the hosted capture page is not configured
