"""Two-level KYC review: OPS Superadmin identity verification and partner customer acceptance, kept separate."""

import json
import unittest
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import AuditLog, KYCSession, ManualReview, PartnerAcceptanceDecision, VerificationReviewTask
from kyc.db.partner_models import PlatformAdmin
from kyc.domain.enums import IdentityVerificationStatus as IV, ReviewAction, SessionStatus as S
from kyc.partners.roles import ROLES
from kyc.partners.security import hash_password
from kyc.services.identity_status import derive
from tests.helpers import call
from tests.partner_helpers import ADMIN_PASSWORD, FAST_SCRYPT, PortalCase

ADMIN = "/api/admin/identity"
PARTNER = "/api/partner/verifications"
NOTE = "Internal: called the branch, card hologram looked re-printed."


class DerivationTests(unittest.TestCase):
    def test_identity_status_comes_from_session_status_and_latest_ops_review(self):
        self.assertEqual(derive(S.CREATED, None), IV.PENDING)
        self.assertEqual(derive(S.DOCUMENT_REQUIRED, None), IV.PENDING)
        self.assertEqual(derive(S.DOCUMENT_REQUIRED, ReviewAction.REQUEST_RECAPTURE), IV.RESUBMISSION_REQUIRED)
        self.assertEqual(derive(S.DOCUMENT_REQUIRED, ReviewAction.APPROVE), IV.PENDING)
        for status in (S.DOCUMENT_PROCESSING, S.SELFIE_REQUIRED, S.LIVENESS_REQUIRED, S.NFC_REQUIRED, S.PROCESSING):
            self.assertEqual(derive(status, ReviewAction.REQUEST_RECAPTURE), IV.PROCESSING)
        self.assertEqual(derive(S.MANUAL_REVIEW, ReviewAction.REQUEST_RECAPTURE), IV.MANUAL_REVIEW)
        self.assertEqual((derive(S.VERIFIED, None), derive(S.REJECTED, None), derive(S.EXPIRED, None)),
                         (IV.VERIFIED, IV.REJECTED, IV.EXPIRED))

    def test_only_owner_and_admin_may_decide_customer_acceptance(self):
        granted = {code for code, (_, _, permissions) in ROLES.items() if "customers:accept" in permissions}
        self.assertEqual(granted, {"OWNER", "ADMIN"})


class TwoLevelReviewTests(PortalCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.partner, _ = await self.approved_partner()
        self.org = await self.environment_org(self.partner)
        _, self.secret = await self.sandbox_key(self.partner)
        self.ops = await self.admin()

    async def session(self, user_id: str, status: S | None = None) -> str:
        code, created, _ = await self.browser().post(
            "/v1/kyc/sessions", {"user_id": user_id, "country": "KH", "expected_document_type": "KH_NATIONAL_ID",
                                 "verification_level": "DOCUMENT_ONLY"},
            headers={"X-API-Key": self.secret, "X-Organization-ID": self.org, "Idempotency-Key": f"two-level-{user_id}"})
        self.assertEqual(code, 201, created)
        if status is not None:
            with Session(self.engine) as db, db.begin():
                db.execute(sa.update(KYCSession).where(KYCSession.id == UUID(created["session_id"])).values(status=status))
        return created["session_id"]

    async def decide(self, browser, session_id, action, reason_code, note=NOTE):
        code, case, _ = await browser.get(f"{ADMIN}/verifications/{session_id}")
        self.assertEqual(code, 200, case)
        return await browser.post(f"{ADMIN}/verifications/{session_id}/decision", {
            "action": action, "reason_code": reason_code, "note": note, "expected_version": case["session"]["version"]})

    async def platform_admin(self, role: str):
        email = f"{role.lower()}-{uuid4().hex[:6]}@platform.example"
        with Session(self.engine) as db, db.begin():
            row = PlatformAdmin(email=email, full_name=f"OPS {role.title()}", role=role,
                                password_hash=hash_password(ADMIN_PASSWORD, FAST_SCRYPT))
            db.add(row)
            db.flush()
            admin_id = row.id
        browser = self.browser()
        code, body, _ = await browser.post("/api/admin/auth/login", {"email": email, "password": ADMIN_PASSWORD})
        self.assertEqual(code, 200, body)
        return browser, admin_id

    async def row(self, session_id):
        code, detail, _ = await self.partner.get(f"{PARTNER}/{session_id}")
        self.assertEqual(code, 200, detail)
        return detail

    # --- level one: OPS identity verification ------------------------------------------------

    async def test_superadmin_queue_assignment_and_resubmission_reach_the_partner_without_notes(self):
        session_id = await self.session("cust-resubmit", S.MANUAL_REVIEW)
        code, queue, _ = await self.ops.get(f"{ADMIN}/verifications?view=MANUAL_REVIEW")
        self.assertEqual(code, 200, queue)
        item = next(row for row in queue["items"] if row["id"] == session_id)
        self.assertEqual((item["identity_verification_status"], item["partner_acceptance_status"]), ("MANUAL_REVIEW", "NOT_REVIEWED"))
        self.assertIsNone(item["assignment"])
        self.assertGreaterEqual(queue["unassigned_in_review"], 1)

        code, reviewers, _ = await self.ops.get(f"{ADMIN}/reviewers")
        me = reviewers["me"]["id"]
        code, assigned, _ = await self.ops.post(f"{ADMIN}/verifications/{session_id}/assign", {"assignee_id": me})
        self.assertEqual(code, 200, assigned)
        self.assertEqual(assigned["assignment"]["name"], "Platform Admin")
        code, mine, _ = await self.ops.get(f"{ADMIN}/verifications?view=MANUAL_REVIEW&assigned=ME")
        self.assertEqual([row["id"] for row in mine["items"]], [session_id])

        # Approval is guarded by the review engine: a document-only case with no evidence cannot be approved.
        code, blocked, _ = await self.decide(self.ops, session_id, "APPROVE", "DOCUMENT_CONFIRMED_GENUINE")
        self.assertEqual((code, blocked["reason_code"]), (409, "APPROVAL_BLOCKED"), blocked)
        code, decided, _ = await self.decide(self.ops, session_id, "REQUEST_RECAPTURE", "GLARE_OR_BLUR")
        self.assertEqual(code, 200, decided)
        self.assertEqual((decided["status"], decided["identity_verification_status"]), ("DOCUMENT_REQUIRED", "RESUBMISSION_REQUIRED"))

        code, resubmissions, _ = await self.ops.get(f"{ADMIN}/verifications?view=RESUBMISSION_REQUIRED")
        self.assertIn(session_id, [row["id"] for row in resubmissions["items"]])
        self.assertGreaterEqual(resubmissions["counts"]["RESUBMISSION_REQUIRED"], 1)

        detail = await self.row(session_id)
        self.assertEqual((detail["identity_verification_status"], detail["review_reason"]), ("RESUBMISSION_REQUIRED", "GLARE_OR_BLUR"))
        self.assertEqual(detail["verification_reference_id"], session_id)
        self.assertNotIn("hologram", json.dumps(detail))  # the OPS note never reaches the partner
        code, listed, _ = await self.partner.get(f"{PARTNER}?identity_verification_status=RESUBMISSION_REQUIRED")
        self.assertEqual([row["id"] for row in listed["items"]], [session_id])
        self.assertEqual(listed["summary"]["resubmission_required"], 1)

        code, case, _ = await self.ops.get(f"{ADMIN}/verifications/{session_id}")
        self.assertEqual(case["history"][-1]["reviewer"], "Platform Admin")
        self.assertEqual(case["history"][-1]["note"], NOTE)  # OPS sees its own note
        code, history, _ = await self.ops.get(f"{ADMIN}/history?reviewer=ME")
        self.assertEqual([(row["session_id"], row["action"], row["reviewer_type"]) for row in history["items"]],
                         [(session_id, "REQUEST_RECAPTURE", "PLATFORM_ADMIN")])
        code, audit, _ = await self.ops.get(f"{ADMIN}/audit?session_id={session_id}")
        actions = {row["action"] for row in audit["items"]}
        self.assertTrue({"REVIEW_ASSIGNED", "REVIEW_CASE_VIEWED", "REVIEW_APPROVAL_BLOCKED", "REVIEW_DECISION"} <= actions, actions)
        self.assertIn("IDENTITY_VERIFICATION_DECIDED", await self.audit_actions(self.partner))
        with Session(self.engine) as db:
            task = db.scalar(sa.select(VerificationReviewTask).where(VerificationReviewTask.session_id == UUID(session_id)))
            self.assertEqual((task.status, task.first_decision), ("RECAPTURE_REQUESTED", "REQUEST_RECAPTURE"))
            review = db.scalar(sa.select(ManualReview).where(ManualReview.session_id == UUID(session_id)))
            self.assertTrue(review.reviewer_id.startswith("platform_admin:"))
            self.assertNotIn(b"hologram", review.reason_ciphertext)  # encrypted at rest

    async def test_only_the_assigned_reviewer_decides_and_viewing_roles_cannot(self):
        session_id = await self.session("cust-assigned", S.MANUAL_REVIEW)
        _, colleague_id = await self.platform_admin("REVIEWER")
        code, _, _ = await self.ops.post(f"{ADMIN}/verifications/{session_id}/assign", {"assignee_id": str(colleague_id)})
        self.assertEqual(code, 200)
        code, refused, _ = await self.decide(self.ops, session_id, "REJECT", "POLICY_NOT_MET")
        self.assertEqual((code, refused["reason_code"]), (409, "ASSIGNED_TO_ANOTHER_REVIEWER"), refused)

        compliance, _ = await self.platform_admin("COMPLIANCE")
        code, case, _ = await compliance.get(f"{ADMIN}/verifications/{session_id}")
        self.assertEqual((code, case["decision_options"]), (200, {}))
        code, _, _ = await compliance.post(f"{ADMIN}/verifications/{session_id}/decision", {
            "action": "REJECT", "reason_code": "POLICY_NOT_MET", "note": NOTE, "expected_version": case["session"]["version"]})
        self.assertEqual(code, 403)
        code, _, _ = await compliance.post(f"{ADMIN}/verifications/{session_id}/assign", {"assignee_id": None})
        self.assertEqual(code, 403)

        code, me, _ = await self.ops.get(f"{ADMIN}/reviewers")
        await self.ops.post(f"{ADMIN}/verifications/{session_id}/assign", {"assignee_id": me["me"]["id"]})
        code, decided, _ = await self.decide(self.ops, session_id, "REJECT", "POLICY_NOT_MET")
        self.assertEqual((code, decided["identity_verification_status"]), (200, "REJECTED"), decided)

    async def test_partners_cannot_reach_identity_review_or_end_a_case_in_review(self):
        session_id = await self.session("cust-guard", S.MANUAL_REVIEW)
        for path in (f"{ADMIN}/verifications", f"{ADMIN}/verifications/{session_id}"):
            self.assertEqual((await self.partner.get(path))[0], 401)
        code, _, _ = await self.partner.post(f"{ADMIN}/verifications/{session_id}/decision", {
            "action": "APPROVE", "reason_code": "DOCUMENT_CONFIRMED_GENUINE", "note": NOTE, "expected_version": 1})
        self.assertEqual(code, 401)
        code, refused, _ = await self.partner.post(f"{PARTNER}/{session_id}/cancel")
        self.assertEqual(code, 409, refused)
        # A partner's acceptance decision cannot be recorded while OPS has not finished, and never moves the case.
        code, refused, _ = await self.partner.post(f"{PARTNER}/{session_id}/acceptance",
                                                   {"status": "APPROVED", "reason_code": "BUSINESS_REQUIREMENTS_MET"})
        self.assertEqual(code, 409, refused)
        with Session(self.engine) as db:
            self.assertEqual(db.get(KYCSession, UUID(session_id)).status, S.MANUAL_REVIEW)

    # --- level two: partner customer acceptance ----------------------------------------------

    async def test_partner_acceptance_is_separate_audited_and_never_changes_identity(self):
        session_id = await self.session("cust-accept", S.VERIFIED)
        with Session(self.engine) as db:
            before = db.get(KYCSession, UUID(session_id)).version
        code, pending, _ = await self.partner.get(f"{PARTNER}?partner_acceptance_status=PENDING")
        self.assertEqual([row["id"] for row in pending["items"]], [session_id])
        self.assertEqual(pending["summary"]["pending_acceptance"], 1)

        code, view, _ = await self.partner.get(f"{PARTNER}/{session_id}/acceptance")
        self.assertEqual((view["status"], view["can_decide"], view["allowed_statuses"]),
                         ("NOT_REVIEWED", True, ["APPROVED", "REJECTED", "ON_HOLD"]))
        code, bad, _ = await self.partner.post(f"{PARTNER}/{session_id}/acceptance",
                                               {"status": "APPROVED", "reason_code": "RISK_APPETITE_EXCEEDED"})
        self.assertEqual(code, 422, bad)
        code, held, _ = await self.partner.post(f"{PARTNER}/{session_id}/acceptance", {
            "status": "ON_HOLD", "reason_code": "ADDITIONAL_INFORMATION_REQUESTED", "note": "Need proof of address.",
            "expected_version": before})
        self.assertEqual((code, held["status"]), (201, "ON_HOLD"), held)
        code, approved, _ = await self.partner.post(f"{PARTNER}/{session_id}/acceptance",
                                                    {"status": "APPROVED", "reason_code": "BUSINESS_REQUIREMENTS_MET"})
        self.assertEqual((code, approved["status"]), (201, "APPROVED"), approved)
        self.assertEqual([item["status"] for item in approved["history"]], ["APPROVED", "ON_HOLD"])
        self.assertEqual(approved["history"][1]["note"], "Need proof of address.")

        detail = await self.row(session_id)
        self.assertEqual((detail["identity_verification_status"], detail["partner_acceptance_status"]), ("VERIFIED", "APPROVED"))
        self.assertEqual([row["id"] for row in detail["customer_history"]], [session_id])
        code, listed, _ = await self.partner.get(f"{PARTNER}?partner_acceptance_status=APPROVED")
        self.assertEqual([row["id"] for row in listed["items"]], [session_id])
        self.assertEqual(listed["summary"]["acceptance"]["APPROVED"], 1)
        with Session(self.engine) as db:
            record = db.get(KYCSession, UUID(session_id))
            self.assertEqual((record.status, record.version), (S.VERIFIED, before))  # identity untouched
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PartnerAcceptanceDecision)), 2)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(AuditLog).where(
                AuditLog.session_id == UUID(session_id), AuditLog.action == "PARTNER_ACCEPTANCE_DECIDED")), 2)
        self.assertIn("CUSTOMER_ACCEPTANCE_DECIDED", await self.audit_actions(self.partner))

        # The API returns both statuses side by side; the superadmin sees acceptance but cannot change it.
        code, result, _ = await call(self.app, f"/v1/kyc/{session_id}/result",
                                     headers={"X-API-Key": self.secret, "X-Organization-ID": self.org})
        self.assertEqual(code, 200, result)
        self.assertEqual((result["identity_verification_status"], result["partner_acceptance_status"],
                          result["verification_reference_id"]), ("VERIFIED", "APPROVED", session_id))
        code, registry, _ = await self.ops.get(f"{ADMIN}/verifications?view=VERIFIED")
        self.assertEqual(next(row for row in registry["items"] if row["id"] == session_id)["partner_acceptance_status"], "APPROVED")
        self.assertEqual((await self.ops.post(f"{PARTNER}/{session_id}/acceptance",
                                              {"status": "REJECTED", "reason_code": "OTHER"}))[0], 401)

    async def test_rejected_identity_cannot_be_accepted_and_partners_only_see_their_own(self):
        session_id = await self.session("cust-rejected", S.REJECTED)
        code, refused, _ = await self.partner.post(f"{PARTNER}/{session_id}/acceptance",
                                                   {"status": "APPROVED", "reason_code": "BUSINESS_REQUIREMENTS_MET"})
        self.assertEqual(code, 409, refused)
        code, rejected, _ = await self.partner.post(f"{PARTNER}/{session_id}/acceptance",
                                                    {"status": "REJECTED", "reason_code": "IDENTITY_NOT_VERIFIED"})
        self.assertEqual((code, rejected["status"]), (201, "REJECTED"), rejected)

        other, _ = await self.approved_partner()
        self.assertEqual((await other.get(f"{PARTNER}/{session_id}/acceptance"))[0], 404)
        code, _, _ = await other.post(f"{PARTNER}/{session_id}/acceptance", {"status": "REJECTED", "reason_code": "OTHER"})
        self.assertEqual(code, 404)
        code, listed, _ = await other.get(PARTNER)
        self.assertEqual(listed["items"], [])
