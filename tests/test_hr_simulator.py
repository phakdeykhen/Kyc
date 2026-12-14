"""The HR simulator is the pattern the HR system copies, so its integration rules are tested here."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

import asyncio
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk" / "python"))
from kyc.webhooks.signing import sign  # noqa: E402

spec = importlib.util.spec_from_file_location("hr_simulator", ROOT / "examples" / "hr-simulator" / "app.py")
simulator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(simulator)

SECRET = "whsec_synthetic"
CONFIG = {"KYC_TENANT_ID": "tenant", "KYC_APPLICATION_ID": "app", "KYC_WEBHOOK_SECRETS": [SECRET]}


class Response:
    def __init__(self, status_code, headers, body):
        self.status_code, self.headers, self.text = status_code, headers, body.decode()

    def json(self):
        return json.loads(self.text)


class Client:
    """Minimal in-process ASGI caller (the project has no HTTP test client dependency)."""

    def __init__(self, app):
        self.app = app

    def request(self, method, path, body=b"", headers=None):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
                 "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "server": ("test", 80),
                 "client": ("127.0.0.1", 1), "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
        sent, messages = [{"type": "http.request", "body": body, "more_body": False}], []

        async def receive():
            return sent.pop(0) if sent else {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        asyncio.run(self.app(scope, receive, send))
        start = next(m for m in messages if m["type"] == "http.response.start")
        return Response(start["status"], {k.decode(): v.decode() for k, v in start["headers"]},
                        b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body"))

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, data=None, content=None, headers=None, follow_redirects=False):
        if data is not None:
            content, headers = urlencode(data).encode(), {"content-type": "application/x-www-form-urlencoded", **(headers or {})}
        return self.request("POST", path, content or b"", headers)


class FakeKYC:
    def __init__(self):
        self.sessions, self.results, self.created, self.fail_result = {}, {}, [], False

    def create(self, employee_id, attempt, locale="en"):
        key = (employee_id, attempt)
        if key not in self.sessions:  # idempotency: same attempt, same session
            session_id = str(uuid4())
            self.sessions[key] = {"session_id": session_id, "hosted_verification_url": f"https://kyc.example/verify/{session_id}",
                                  "expires_at": "2999-01-01T00:00:00+00:00", "capture_expires_at": "2999-01-01T00:00:00+00:00",
                                  "sandbox": True}
            self.results[session_id] = {"session_id": session_id, "outcome": None, "result_version": 0, "sandbox": True}
            self.created.append(key)
        return self.sessions[key]

    def result(self, session_id):
        if self.fail_result:
            raise RuntimeError("KYC unavailable")
        return self.results[session_id]

    def decide(self, session_id, outcome, version, name="KHEN PHAKDEY"):
        self.results[session_id] = {"session_id": session_id, "outcome": outcome, "result_version": version,
                                    "sandbox": True, "identity": {"full_name": name}}
        return self.results[session_id]

    def simulate(self, session_id, outcome):
        return self.decide(session_id, outcome, self.results[session_id]["result_version"] + 1)


class HRSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.kyc = FakeKYC()
        self.app = simulator.create_app(self.kyc, dict(CONFIG), str(Path(self.root.name) / "hr.sqlite"))
        self.client = Client(self.app)

    def tearDown(self):
        self.root.cleanup()

    def status(self, employee="EMP-001"):
        return self.client.get(f"/api/profile/{employee}/kyc").json()

    def start(self, employee="EMP-001"):
        return self.client.post(f"/profile/{employee}/kyc/start", data={"locale": "en"})

    def session(self, employee="EMP-001"):
        return self.kyc.created and self.kyc.sessions[self.kyc.created[-1]]["session_id"]

    def webhook(self, session_id, event_id=None, secret=SECRET, application="app"):
        body = json.dumps({"id": event_id or str(uuid4()), "type": "verification.result.updated", "organization_id": "tenant",
                           "data": {"application_id": application, "session_id": session_id, "result_version": 1,
                                    "sandbox": True}}).encode()
        return self.client.post("/webhooks/kyc", content=body, headers={"KYC-Signature": sign([secret], body)})

    def test_start_returns_hosted_url_and_double_click_reuses_it(self):
        first = self.start()
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["url"].startswith("https://kyc.example/verify/"))
        self.assertEqual(self.status()["kyc_status"], "IN_PROGRESS")
        self.assertEqual(self.start().json()["url"], first.json()["url"])  # "Continue KYC", no second session
        self.assertEqual(len(self.kyc.created), 1)

    def test_pending_profile_picks_up_the_result_without_a_webhook(self):
        self.start()
        self.kyc.decide(self.session(), "VERIFIED", 3)
        state = self.status()
        self.assertEqual((state["kyc_status"], state["kyc_name"]), ("VERIFIED", "KHEN PHAKDEY"))
        self.assertFalse(state["can_start"])
        self.assertEqual(self.start().status_code, 409)

    def test_review_then_final_decision(self):
        self.start()
        self.kyc.decide(self.session(), "MANUAL_REVIEW", 2)
        self.assertEqual(self.status()["kyc_status"], "IN_REVIEW")
        self.assertEqual(self.start().status_code, 409)  # no new attempt while a reviewer is deciding
        self.kyc.decide(self.session(), "REJECTED", 3)
        self.assertEqual(self.status()["kyc_status"], "REJECTED")

    def test_rejected_or_expired_can_try_again_with_a_new_session(self):
        self.start()
        first = self.session()
        self.kyc.decide(first, "REJECTED", 2)
        self.assertTrue(self.status()["can_start"])
        self.start()
        self.assertNotEqual(self.session(), first)
        self.assertEqual(self.status()["kyc_status"], "IN_PROGRESS")
        self.kyc.decide(first, "VERIFIED", 9)  # a late result for the old attempt must not touch the new one
        self.assertEqual(self.status()["kyc_status"], "IN_PROGRESS")

    def test_webhook_signature_duplicates_and_other_applications(self):
        self.start()
        session_id = self.session()
        self.kyc.decide(session_id, "VERIFIED", 2)
        self.assertEqual(self.webhook(session_id, secret="whsec_wrong").status_code, 401)
        self.assertEqual(self.webhook(session_id, application="someone-else").status_code, 400)
        event_id = str(uuid4())
        self.assertEqual(self.webhook(session_id, event_id).json(), {"received": True})
        self.assertEqual(self.webhook(session_id, event_id).json(), {"received": True, "duplicate": True})
        self.assertEqual(self.status()["kyc_status"], "VERIFIED")

    def test_webhook_asks_for_a_retry_when_kyc_is_unreachable(self):
        self.start()
        self.kyc.fail_result = True
        event_id = str(uuid4())
        self.assertEqual(self.webhook(self.session(), event_id).status_code, 503)
        self.kyc.fail_result = False
        self.kyc.decide(self.session(), "VERIFIED", 2)
        self.assertEqual(self.webhook(self.session(), event_id).json(), {"received": True})  # the retry is not a duplicate

    def test_older_result_never_overwrites_newer(self):
        self.start()
        session_id = self.session()
        with simulator.connect(str(Path(self.root.name) / "hr.sqlite")) as db:
            self.assertTrue(simulator.apply_result(db, session_id, self.kyc.decide(session_id, "VERIFIED", 5)))
            self.assertFalse(simulator.apply_result(db, session_id, {"session_id": session_id, "outcome": "MANUAL_REVIEW",
                                                                     "result_version": 4, "sandbox": True}))
        self.assertEqual(self.status()["kyc_status"], "VERIFIED")

    def test_sandbox_simulation_and_reset(self):
        self.start("EMP-002")
        response = self.client.post("/sandbox/EMP-002/simulate", data={"outcome": "MANUAL_REVIEW"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.status("EMP-002")["kyc_status"], "IN_REVIEW")
        self.client.post("/sandbox/EMP-002/reset")
        self.assertEqual(self.status("EMP-002")["kyc_status"], "NOT_STARTED")

    def test_pages_render_and_name_difference_is_flagged(self):
        self.start()
        self.kyc.decide(self.session(), "VERIFIED", 2, name="KHEN SPHAKDEY")
        page = self.client.get("/admin").text
        self.assertIn("differs from HR", page)
        self.assertIn("Start KYC", self.client.get("/profile/EMP-003").text)
        self.assertEqual(self.client.get("/profile/NOPE").status_code, 404)


if __name__ == "__main__":
    unittest.main()
