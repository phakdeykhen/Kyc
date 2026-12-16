"""Sandbox playground: synthetic applicants, real sandbox sessions, and the labelled NFC simulation."""

from datetime import datetime, timezone
import json
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.api.schemas import FaceComparisonSummary, ResultDecision, ResultMRZ, SessionResult
from kyc.db.models import KYCSession, Organization
from kyc.db.partner_models import PartnerTestVerification
from kyc.domain.enums import SessionStatus
from kyc.partners.playground import summarize
from tests.partner_helpers import PortalCase


def applicant(**overrides) -> dict:
    return {"full_name": "Dara Sok", "date_of_birth": "1990-03-15", "gender": "F", "nationality": "UTO",
            "document_type": "PASSPORT", "document_number": "T1234567", "expiry_date": "2031-08-11",
            "synthetic_data_confirmed": True} | overrides


class PlaygroundTests(PortalCase):
    async def test_applicant_crud_requires_synthetic_confirmation(self):
        browser, _ = await self.approved_partner()
        code, refused, _ = await browser.post("/api/partner/playground/applicants", applicant(synthetic_data_confirmed=False))
        self.assertEqual(code, 422, refused)
        for bad in ({"date_of_birth": "2999-01-01"}, {"nationality": "K1"}, {"document_number": "no spaces"}):
            code, _, _ = await browser.post("/api/partner/playground/applicants", applicant(**bad))
            self.assertEqual(code, 422, bad)
        code, created, _ = await browser.post("/api/partner/playground/applicants", applicant())
        self.assertEqual(code, 201, created)
        self.assertTrue(created["synthetic"])
        code, updated, _ = await browser.put(f"/api/partner/playground/applicants/{created['id']}", applicant(full_name="Bopha Keo"))
        self.assertEqual((code, updated["full_name"]), (200, "Bopha Keo"))
        code, listed, _ = await browser.get("/api/partner/playground/applicants")
        self.assertEqual([item["id"] for item in listed["items"]], [created["id"]])
        code, generated, _ = await browser.get("/api/partner/playground/applicants/synthetic")
        self.assertEqual((code, generated["nationality"]), (200, "UTO"))
        code, _, _ = await browser.delete(f"/api/partner/playground/applicants/{created['id']}")
        self.assertEqual(code, 200)
        code, listed, _ = await browser.get("/api/partner/playground/applicants")
        self.assertEqual(listed["items"], [])

    async def test_pending_partner_cannot_run_tests(self):
        browser, _ = await self.register()
        code, _, _ = await browser.post("/api/partner/playground/applicants", applicant())
        self.assertEqual(code, 403)
        code, _, _ = await browser.post("/api/partner/playground/nfc-simulations", {})
        self.assertEqual(code, 403)

    async def test_session_run_is_a_real_sandbox_session(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        code, started, _ = await browser.post("/api/partner/playground/runs",
                                              {"kind": "FULL", "document_type": "KH_PASSPORT", "country": "kh"})
        self.assertEqual(code, 201, started)
        capture = started["capture"]
        self.assertEqual(str(capture["organization_id"]), org)
        self.assertTrue(capture["client_token"].startswith("kst_"))
        self.assertEqual(started["run"]["status"], "IN_PROGRESS")
        self.assertFalse(started["run"]["simulated"])
        # The client token works on the public API for this session only, like any integration's.
        api = self.browser()
        headers = {"Authorization": f"Bearer {capture['client_token']}", "X-Organization-ID": org}
        code, session, _ = await api.get(f"/v1/kyc/{capture['session_id']}", headers=headers)
        self.assertEqual(code, 200, session)
        with Session(self.engine) as db:
            record = db.get(KYCSession, UUID(str(capture["session_id"])))
            self.assertEqual(str(record.organization_id), org)
            self.assertEqual(db.get(Organization, record.organization_id).environment, "SANDBOX")
            self.assertEqual(record.verification_level.value, "DOCUMENT_FACE_LIVENESS")
        self.assertNotIn(capture["client_token"], json.dumps(started["run"]))
        # A new capture token replaces the previous one.
        code, fresh, _ = await browser.post(f"/api/partner/playground/runs/{started['run']['id']}/capture-token")
        self.assertEqual(code, 201, fresh)
        code, _, _ = await api.get(f"/v1/kyc/{capture['session_id']}", headers=headers)
        self.assertEqual(code, 401)
        # Still running: the run stays IN_PROGRESS and reports the session status.
        code, run, _ = await browser.get(f"/api/partner/playground/runs/{started['run']['id']}")
        self.assertEqual((code, run["status"], run["result"]["session_status"]), (200, "IN_PROGRESS", "CREATED"))

    async def test_run_finishes_from_the_session_outcome(self):
        browser, _ = await self.approved_partner()
        runs = {}
        for kind in ("FULL", "LIVENESS"):
            code, started, _ = await browser.post("/api/partner/playground/runs",
                                                  {"kind": kind, "document_type": "PASSPORT", "country": "FR"})
            self.assertEqual(code, 201, started)
            runs[kind] = started
        with Session(self.engine) as db, db.begin():
            db.get(KYCSession, UUID(str(runs["FULL"]["capture"]["session_id"]))).status = SessionStatus.REJECTED
            db.get(KYCSession, UUID(str(runs["LIVENESS"]["capture"]["session_id"]))).status = SessionStatus.EXPIRED
        code, listed, _ = await browser.get("/api/partner/playground/runs")
        self.assertEqual(code, 200, listed)
        by_kind = {item["kind"]: item for item in listed["items"]}
        self.assertEqual((by_kind["FULL"]["status"], by_kind["FULL"]["decision"]), ("COMPLETED", "FAIL"))
        self.assertEqual((by_kind["LIVENESS"]["status"], by_kind["LIVENESS"]["error_code"]), ("FAILED", "SESSION_EXPIRED"))
        self.assertEqual((await self.audit_actions(browser)).count("PLAYGROUND_RUN_FINISHED"), 2)

    async def test_nfc_simulation_runs_the_real_verifier_and_is_labelled(self):
        browser, _ = await self.approved_partner()
        code, person, _ = await browser.post("/api/partner/playground/applicants", applicant())
        self.assertEqual(code, 201, person)
        expected = {"GENUINE": "PASS", "TAMPERED_DATA": "FAIL", "UNTRUSTED_ISSUER": "REVIEW", "CLONED_CHIP": "FAIL"}
        for scenario, decision in expected.items():
            code, run, _ = await browser.post("/api/partner/playground/nfc-simulations",
                                              {"scenario": scenario, "applicant_id": person["id"]})
            self.assertEqual(code, 201, run)
            self.assertTrue(run["simulated"])
            self.assertIn("simulated", run["engine"])
            self.assertIn("fictional", run["result"]["simulation_notice"])
            self.assertEqual(run["decision"], decision, (scenario, run["result"]))
        code, genuine, _ = await browser.post("/api/partner/playground/nfc-simulations",
                                              {"scenario": "GENUINE", "applicant_id": person["id"]})
        self.assertEqual(genuine["result"]["applicant_consistency"],
                         {"document_number": "MATCH", "surname": "MATCH", "date_of_birth": "MATCH", "expiry_date": "MATCH"})
        self.assertTrue(genuine["result"]["active_authentication"])
        code, no_aa, _ = await browser.post("/api/partner/playground/nfc-simulations", {"scenario": "NO_ACTIVE_AUTHENTICATION"})
        self.assertEqual(code, 201)
        self.assertIsNone(no_aa["result"]["active_authentication"])

    async def test_runs_and_applicants_are_private_to_the_partner(self):
        first, _ = await self.approved_partner()
        second, _ = await self.approved_partner()
        code, person, _ = await first.post("/api/partner/playground/applicants", applicant())
        code, run, _ = await first.post("/api/partner/playground/nfc-simulations", {})
        for call in (second.get(f"/api/partner/playground/runs/{run['id']}"),
                     second.put(f"/api/partner/playground/applicants/{person['id']}", applicant()),
                     second.delete(f"/api/partner/playground/applicants/{person['id']}"),
                     second.post("/api/partner/playground/nfc-simulations", {"applicant_id": person["id"]})):
            code, _, _ = await call
            self.assertEqual(code, 404)
        code, listed, _ = await second.get("/api/partner/playground/runs")
        self.assertEqual(listed["items"], [])
        with Session(self.engine) as db:
            self.assertTrue(all(row.environment == "SANDBOX" for row in db.scalars(sa.select(PartnerTestVerification))))


class SummaryTests(PortalCase):
    async def test_summaries_per_kind(self):
        result = SessionResult(
            session_id=UUID(int=1), status=SessionStatus.PROCESSING, checks={"document_data": "PASS", "liveness": "REVIEW"},
            mrz=ResultMRZ(format="TD3", mrz_valid=True, check_digit_results={}, field_consistency={"surname": "MISMATCH"}),
            face_comparison=FaceComparisonSummary(score=.61, metric="COSINE_SIMILARITY", result="PASS", policy_version="p",
                                                  model_name="sface", model_version="1", calibrated=False))
        self.assertEqual(summarize("OCR", result, False)[0], "PASS")
        self.assertEqual(summarize("MRZ", result, False)[0], "REVIEW")
        self.assertEqual(summarize("FACE_MATCH", result, False)[0], "PASS")
        self.assertEqual(summarize("LIVENESS", result, False)[0], "REVIEW")
        self.assertIsNone(summarize("FULL", result, False)[0])
        result.decision = ResultDecision(result="FAIL", reason_codes=["X"], policy_version="r", assessed_at=datetime.now(timezone.utc))
        decision, summary = summarize("FULL", result, True)
        self.assertEqual(decision, "FAIL")
        self.assertEqual(summary["face_match"]["score"], .61)
        self.assertNotIn("identity", summary)
        # Partner-facing results withhold the raw similarity (score None); History must still load.
        result.face_comparison = result.face_comparison.model_copy(update={"score": None})
        decision, summary = summarize("FACE_MATCH", result, True)
        self.assertEqual((decision, summary["face_match"]["score"], summary["face_match"]["result"]), ("PASS", None, "PASS"))

    async def test_invalid_session_run_explains_why(self):
        browser, _ = await self.approved_partner()
        code, refused, _ = await browser.post("/api/partner/playground/runs",
                                              {"kind": "OCR", "document_type": "KH_NATIONAL_ID", "country": "FR"})
        self.assertEqual(code, 422)
        self.assertIn("KH", refused["detail"])
