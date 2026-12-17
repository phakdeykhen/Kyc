"""Partner verification actions: separate lifecycle and decision, cancel, retry as a new attempt, support issues,
PDF report, application detail and key usage history."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import KYCSession, VerificationAttempt
from kyc.db.partner_models import SupportIssue
from kyc.domain.enums import SessionStatus
from tests.partner_helpers import PortalCase

APP = {"name": "Wallet", "workflows": {"onboarding": {"country": "KH", "expected_document_type": "KH_NATIONAL_ID"}},
       "return_urls": ["https://1.1.1.1/return"], "branding": {"display_name": "Wallet"}}
BASE = "/api/partner/verifications"


class VerificationActionTests(PortalCase):
    async def session(self, browser, org, secret, user_id):
        code, created, _ = await self.browser().post(
            "/v1/kyc/sessions", {"user_id": user_id, "country": "KH", "expected_document_type": "KH_NATIONAL_ID",
                                 "verification_level": "DOCUMENT_ONLY"},
            headers={"X-API-Key": secret, "X-Organization-ID": org, "Idempotency-Key": f"actions-{user_id}"})
        self.assertEqual(code, 201, created)
        return created["session_id"]

    async def test_lifecycle_and_decision_are_separate(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        rejected = await self.session(browser, org, secret, "split-1")
        open_one = await self.session(browser, org, secret, "split-2")
        with Session(self.engine) as db, db.begin():
            db.execute(sa.update(KYCSession).where(KYCSession.id == UUID(rejected)).values(status=SessionStatus.REJECTED))
        code, listed, _ = await browser.get(BASE)
        self.assertEqual(code, 200, listed)
        rows = {row["id"]: row for row in listed["items"]}
        self.assertEqual((rows[rejected]["lifecycle_status"], rows[rejected]["final_decision"]), ("COMPLETED", "FAIL"))
        self.assertEqual((rows[open_one]["lifecycle_status"], rows[open_one]["final_decision"]), ("CREATED", "NOT_DECIDED"))
        code, failed, _ = await browser.get(f"{BASE}?decision=FAIL")
        self.assertEqual([row["id"] for row in failed["items"]], [rejected])

    async def test_cancel_then_retry_keeps_the_original(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        original = await self.session(browser, org, secret, "retry-1")
        code, cancelled, _ = await browser.post(f"{BASE}/{original}/cancel")
        self.assertEqual(code, 200, cancelled)
        self.assertEqual((cancelled["lifecycle_status"], cancelled["final_decision"]), ("CANCELLED", "NOT_DECIDED"))
        code, again, _ = await browser.post(f"{BASE}/{original}/cancel")
        self.assertEqual(code, 409, again)  # already finished
        code, retried, _ = await browser.post(f"{BASE}/{original}/retry")
        self.assertEqual(code, 201, retried)
        new_id = str(retried["verification"]["id"])
        self.assertNotEqual(new_id, original)
        self.assertEqual(retried["parent_session_id"], original)
        code, detail, _ = await browser.get(f"{BASE}/{original}")
        self.assertEqual(detail["lifecycle_status"], "CANCELLED")  # the original result is preserved
        self.assertEqual([attempt["status"] for attempt in detail["attempts"]], ["CANCELLED"])
        code, detail, _ = await browser.get(f"{BASE}/{new_id}")
        self.assertEqual(code, 200, detail)
        self.assertEqual((detail["attempts"][0]["parent_session_id"], detail["attempts"][0]["attempt_number"]), (original, 2))
        code, cancelled, _ = await browser.post(f"{BASE}/{new_id}/cancel")
        code, third, _ = await browser.post(f"{BASE}/{new_id}/retry")  # a retry of a retry is attempt 3
        code, detail, _ = await browser.get(f"{BASE}/{third['verification']['id']}")
        self.assertEqual(detail["attempts"][0]["attempt_number"], 3)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(VerificationAttempt)
                                       .where(VerificationAttempt.session_id == UUID(original))), 1)
        actions = await self.audit_actions(browser)
        self.assertIn("VERIFICATION_CANCELLED", actions)
        self.assertIn("VERIFICATION_RETRY_STARTED", actions)

    async def test_support_issue_pdf_report_and_permissions(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        session_id = await self.session(browser, org, secret, "issue-1")
        code, bad, _ = await browser.post(f"{BASE}/{session_id}/issues", {"subject": "Hi", "description": "short"})
        self.assertEqual(code, 422, bad)
        code, issue, _ = await browser.post(f"{BASE}/{session_id}/issues", {
            "subject": "Customer says the ID is valid", "category": "VERIFICATION_DISPUTE",
            "description": "The customer insists the card is genuine; please check."})
        self.assertEqual(code, 201, issue)
        with Session(self.engine) as db:
            self.assertIsNotNone(db.get(SupportIssue, UUID(issue["id"])))
        code, detail, _ = await browser.get(f"{BASE}/{session_id}")
        self.assertEqual([item["subject"] for item in detail["support_issues"]], ["Customer says the ID is valid"])
        code, pdf, headers = await browser.get(f"{BASE}/{session_id}/report.pdf")
        self.assertEqual(code, 200)
        self.assertTrue(bytes(pdf).startswith(b"%PDF"), pdf[:20])
        self.assertIn("VERIFICATION_PDF_REPORT_DOWNLOADED", await self.audit_actions(browser))
        other, _ = await self.approved_partner()
        code, _, _ = await other.get(f"{BASE}/{session_id}")
        self.assertEqual(code, 404)  # another partner never sees it
        code, _, _ = await other.post(f"{BASE}/{session_id}/cancel")
        self.assertEqual(code, 404)

    async def test_application_detail_and_key_usage(self):
        browser, _ = await self.approved_partner()
        key, _ = await self.sandbox_key(browser)
        code, app, _ = await browser.post("/api/partner/applications", APP)
        self.assertEqual(code, 201, app)
        code, detail, _ = await browser.get(f"/api/partner/applications/{app['id']}")
        self.assertEqual(code, 200, detail)
        self.assertEqual(detail["id"], app["id"])
        code, usage, _ = await browser.get(f"/api/partner/api-keys/{key['id']}/usage")
        self.assertEqual(code, 200, usage)
        other, _ = await self.approved_partner()
        code, _, _ = await other.get(f"/api/partner/applications/{app['id']}")
        self.assertEqual(code, 404)
        code, _, _ = await other.get(f"/api/partner/api-keys/{key['id']}/usage")
        self.assertEqual(code, 404)
