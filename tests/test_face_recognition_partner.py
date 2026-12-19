"""Partner face recognition: sandbox registry, camera flow, scenarios, API, quotas, superadmin controls."""

from datetime import timedelta
from uuid import UUID
import json
import unittest

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.partner_models import PartnerApiLog, PartnerAuditLog, PartnerFaceIdentity, PartnerFaceSession, PartnerQuota, PartnerUsage
from kyc.partners import khmer_names
from kyc.partners.face_recognition import NOTICE_VERSION, SCENARIOS, RecognitionSettings, _decide
from kyc.partners.roles import permissions_for
from tests.helpers import call, multipart
from tests.partner_helpers import PortalCase
from tests.test_capture_store import keyring
from tests.test_liveness import FrameEngine, flat_photo, real_head
from tests.test_partner_go_live import SUBMISSION

BASE = "/api/partner/face-recognition"


class KhmerNameTests(unittest.TestCase):
    def test_normalization_removes_invisible_and_deprecated_characters(self):
        self.assertEqual(khmer_names.normalize_khmer("សុខ\u200b  ដារា "), "សុខ ដារា")
        self.assertEqual(khmer_names.normalize_khmer("\u17a3"), "\u17a2")
        self.assertEqual(khmer_names.name_key("សុខ ដារា"), khmer_names.name_key("ដារា  សុខ\u200b"))

    def test_transliterations_and_word_order_compare_but_never_prove_identity(self):
        self.assertEqual(khmer_names.compare("Dara Sok", ["សុខ ដារា", "Sok Dara"])["result"], "MATCH")
        self.assertEqual(khmer_names.compare("SOK DARAH", ["Sok Dara"])["result"], "MATCH")
        self.assertEqual(khmer_names.compare("Phanna Chea", ["Pana Chea"])["result"], "MATCH")
        possible = khmer_names.compare("Sok Darin", ["Sok Dara"])
        self.assertEqual(possible["result"], "POSSIBLE_MATCH")
        self.assertTrue(possible["review_required"])
        self.assertEqual(khmer_names.compare("Keo Vibol", ["Sok Dara"])["result"], "MISMATCH")
        self.assertEqual(khmer_names.compare("កែវ វិបុល", ["Sok Dara"])["result"], "NOT_COMPARABLE")
        self.assertEqual(khmer_names.compare(None, ["Sok Dara"])["result"], "NOT_PROVIDED")
        self.assertIn("not proof", khmer_names.compare("Sok Dara", ["Sok Dara"])["note"])


class WelcomeLineTests(unittest.TestCase):
    def test_warm_lines_follow_time_of_day_title_and_shop(self):
        from datetime import datetime
        from kyc.partners.speech import LOCAL_TIME, welcome_lines
        evening = datetime(2026, 12, 19, 19, 0, tzinfo=LOCAL_TIME)
        lines = welcome_lines(khmer="ចាន់ សុបញ្ញា\u200b", english="CHAN SOPANHA", sex="M", store="OPS Mart", at=evening)
        self.assertEqual(lines["text_km"], "សាយ័ណ្ហ សួស្តី លោក ចាន់ សុបញ្ញា ! សូម ស្វាគមន៍ មក កាន់ OPS Mart ។ សូម រីករាយ !")
        self.assertEqual(lines["text_en"], "Good evening, Mr. Chan Sopanha! Welcome to OPS Mart. Enjoy your visit!")
        morning = welcome_lines(khmer="សុខ ដារា", english=None, sex="F", store="OPS Mart",
                                at=datetime(2026, 12, 19, 8, 0, tzinfo=LOCAL_TIME))
        self.assertTrue(morning["text_km"].startswith("អរុណ សួស្តី អ្នកនាង សុខ ដារា !"))
        self.assertEqual(welcome_lines(khmer=None, english=None, sex=None, store="OPS Mart"),
                         {"text_km": "សូម ស្វាគមន៍ មក កាន់ OPS Mart ។", "text_en": "Welcome to OPS Mart."})
        # Unknown sex: no title rather than a wrong one.
        self.assertIn("ទិវា សួស្តី ចាន់ សុបញ្ញា !", welcome_lines(khmer="ចាន់ សុបញ្ញា", english=None, sex=None, store=None,
                                                             at=datetime(2026, 12, 19, 14, 0, tzinfo=LOCAL_TIME))["text_km"])

    def test_local_khmer_voice_reads_khmer_only_and_returns_wav(self):
        import io
        import json
        import tempfile
        import wave
        from pathlib import Path
        import numpy as np
        from kyc.partners.speech import KhmerVoice, spoken_khmer
        self.assertEqual(spoken_khmer("សូម ស្វាគមន៍ មក កាន់ OPS Mart ។ សូម រីករាយ !"), "សូម ស្វាគមន៍ មក កាន់ ។ សូម រីករាយ !")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "vocab.json").write_text(json.dumps({
                "blank_id": 3, "sample_rate": 24000, "char_to_id": {"ស": 30, "ូ": 31, "ម": 32, " ": 133, "!": 126},
                "voices": {"a__neutral": 0, "b__neutral": 1}, "default_voice": "a__neutral"}), encoding="utf-8")
            (Path(folder) / "zio-tts.onnx").write_bytes(b"")
            voice = KhmerVoice(Path(folder), "b__neutral")
            self.assertEqual(voice.ids("សូម x!"), [3, 30, 3, 31, 3, 32, 3, 133, 3, 126, 3])  # unknown characters dropped
            fed = []

            class Session:
                def run(self, _, feed):
                    fed.append(feed)
                    return [np.sin(np.linspace(0, 40, 2400, dtype=np.float32))[None, None, :] * 0.2]
            voice._session = Session()
            audio = voice.speak_parts([("សូម OPS !", True), ("ម ស", False)])
            self.assertEqual(voice.speak_parts([("សូម OPS !", True), ("ម ស", False)]), audio)
            self.assertEqual(len(fed), 3)  # the fixed piece was made once, the name piece each time
            self.assertEqual(list(voice._cache), ["សូម OPS !"])
            self.assertEqual(int(fed[0]["sid"][0]), 1)
            with wave.open(io.BytesIO(audio)) as read:
                self.assertEqual((read.getframerate(), read.getnchannels(), read.getsampwidth()), (24000, 1, 2))
                self.assertEqual(read.getnframes(), 2880 + 2400 + 5280 + 2400)  # lead silence, piece, pause, piece
            with self.assertRaises(ValueError):
                KhmerVoice(Path(folder), "missing")


class DecisionTests(unittest.TestCase):
    def test_nearest_neighbour_is_not_automatically_a_match(self):
        values = RecognitionSettings()
        a, b = UUID(int=1), UUID(int=2)
        self.assertEqual(_decide([], values)[0], "NO_MATCH")
        self.assertEqual(_decide([(a, 0.9), (b, 0.1)], values)[:2], ("MATCHED", a))
        self.assertEqual(_decide([(a, 0.9), (b, 0.88)], values)[:2], ("AMBIGUOUS", None))
        self.assertEqual(_decide([(a, 0.40)], values)[:2], ("MANUAL_REVIEW", None))
        self.assertEqual(_decide([(a, 0.40)], values.model_copy(update={"manual_review_on_uncertain": False}))[:2],
                         ("AMBIGUOUS", None))
        self.assertEqual(_decide([(a, 0.1)], values)[:2], ("NO_MATCH", None))

    def test_settings_validation_refuses_loosened_or_inconsistent_values(self):
        for bad in ({"review_threshold": 0.6, "match_threshold": 0.5}, {"active_provider": "cloud"},
                    {"approved_providers": ["unknown"]}, {"min_brightness": 200, "max_brightness": 100}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                RecognitionSettings(**bad)

    def test_roles(self):
        self.assertIn("face_recognition:identity", permissions_for("OWNER"))
        self.assertIn("face_recognition:run", permissions_for("DEVELOPER"))
        self.assertNotIn("face_recognition:identity", permissions_for("DEVELOPER"))
        self.assertNotIn("face_recognition:run", permissions_for("VIEWER"))


class FaceRecognitionPortalTests(PortalCase):
    extra_settings = {"biometric_encryption_keys": keyring("bio-test-v1")}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.engine_fake = FrameEngine()
        self.app.state.face_engine = self.engine_fake

    # --- helpers ---

    def frames(self, steps, identity=0, flat=False, faces=1):
        out = []
        for index, step in enumerate(steps):
            for jitter in (0, 0.5, 1):
                landmarks = real_head(step, jitter) if not flat or index == 0 else flat_photo(
                    *{"TURN_LEFT": (35, 0), "TURN_RIGHT": (-35, 0), "LOOK_UP": (0, -30), "LOOK_DOWN": (0, 30)}[step])
                out.append((index, self.engine_fake.frame(landmarks, faces, identity)))
        return out

    async def upload(self, browser, path, files, fields=None):
        raw, content_type = multipart(fields or {}, [(name, f"f{i}.png", "image/png", data) for i, (name, data) in enumerate(files)])
        sent = {"cookie": "; ".join(f"{k}={v}" for k, v in browser.cookies.items()), "X-Portal-Request": "1"}
        return await call(self.app, path, "POST", raw=raw, content_type=content_type, headers=sent)

    async def enroll(self, browser, identity_id, identity):
        data = self.engine_fake.frame(real_head("LOOK_STRAIGHT"), 1, identity)
        return await self.upload(browser, f"{BASE}/identities/{identity_id}/enroll", [("frames", data)],
                                 {"consent": "true", "notice_version": NOTICE_VERSION})

    async def recognize(self, browser, identity=0, flat=False, faces=1, body=None):
        code, session, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"} | (body or {}))
        self.assertEqual(code, 201, session)
        steps = [item["step"] for item in session["challenge_steps"]]
        self.assertEqual(steps[0], "LOOK_STRAIGHT")
        frames = self.frames(steps, identity, flat, faces)
        code, captured, _ = await self.upload(browser, f"{BASE}/sessions/{session['id']}/capture",
                                              [("frames", data) for _, data in frames],
                                              {"steps": ",".join(str(index) for index, _ in frames)})
        self.assertEqual(code, 200, captured)
        if captured["status"] == "COMPLETED":
            return captured
        code, result, _ = await browser.post(f"{BASE}/sessions/{session['id']}/verify?environment=SANDBOX")
        self.assertEqual(code, 200, result)
        return result

    async def seeded(self):
        browser, _ = await self.approved_partner()
        code, seeded, _ = await browser.post(f"{BASE}/identities/seed")
        self.assertEqual(code, 200, seeded)
        by_reference = {item["kyc_reference"]: item for item in seeded["items"]}
        return browser, by_reference

    # --- tests ---

    async def test_camera_flow_matches_an_enrolled_mock_identity_and_counts_usage(self):
        browser, people = await self.seeded()
        dara = people["SBX-KYC-0001"]
        code, enrolled, _ = await self.enroll(browser, dara["id"], 3)
        self.assertEqual(code, 200, enrolled)
        self.assertEqual(enrolled["enrollment_status"], "ENROLLED")
        self.assertEqual(enrolled["consent"]["notice_version"], NOTICE_VERSION)

        code, session, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        preview = self.engine_fake.frame(real_head("LOOK_STRAIGHT"), 1, 3)
        code, feedback, _ = await self.upload(browser, f"{BASE}/sessions/{session['id']}/preview?environment=SANDBOX",
                                              [("frame", preview)])
        self.assertEqual((code, feedback["state"]), (200, "FACE_DETECTED"), feedback)
        none = self.engine_fake.frame(real_head("LOOK_STRAIGHT"), 0, 3)
        code, feedback, _ = await self.upload(browser, f"{BASE}/sessions/{session['id']}/preview?environment=SANDBOX",
                                              [("frame", none)])
        self.assertEqual(feedback["state"], "NO_FACE")

        result = await self.recognize(browser, identity=3, body={"claimed_name": "Dara Sok"})
        self.assertEqual(result["result_status"], "MATCHED", result)
        self.assertEqual(result["identity"]["full_name_en"], "Sok Dara")
        self.assertEqual(result["identity"]["full_name_km"], "សុខ ដារា")
        self.assertEqual(result["kyc_status"], "VERIFIED")
        self.assertTrue(result["reference_id"].startswith("FR-"))
        self.assertRegex(result["announcement"]["text_en"], r"^Good (morning|afternoon|evening), Sok Dara! Welcome to .+\. Enjoy your visit!$")
        self.assertNotIn("sex", result["identity"])
        # Without a neural voice the greeting audio is not offered (the device speaks the same line).
        code, refused, _ = await browser.get(f"{BASE}/sessions/{result['id']}/greeting?environment=SANDBOX")
        self.assertEqual((code, refused.get("reason_code")), (404, "VOICE_NOT_CONFIGURED"), refused)
        spoken = []

        class FakeSpeech:
            media_type = "audio/wav"

            def speak_parts(self, parts):
                spoken.append(parts)
                return b"RIFFfake"
        self.app.state.speech = FakeSpeech()
        try:
            code, capabilities, _ = await browser.get(f"{BASE}/capabilities?environment=SANDBOX")
            self.assertTrue(capabilities["voice"]["neural"])
            code, audio, headers = await browser.get(f"{BASE}/sessions/{result['id']}/greeting?environment=SANDBOX")
            self.assertEqual((code, headers["content-type"], audio, headers["cache-control"]),
                             (200, "audio/wav", b"RIFFfake", "no-store"))
            greeting, name, rest = spoken[-1]
            self.assertTrue(greeting[1] and rest[1])  # fixed phrases are reused ...
            self.assertEqual(name, ("សុខ ដារា", False))  # ... the name is never kept
            self.assertTrue(rest[0].startswith("សូម ស្វាគមន៍ មក កាន់ "))
            # Not for a session that is still open (nothing decided: no lookups, no arbitrary text).
            code, open_session, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
            code, refused, _ = await browser.get(f"{BASE}/sessions/{open_session['id']}/greeting?environment=SANDBOX")
            self.assertEqual((code, refused.get("reason_code")), (404, "NO_GREETING"), refused)
            # Nor long after the result.
            with Session(self.engine) as db, db.begin():
                db.get(PartnerFaceSession, UUID(result["id"])).completed_at -= timedelta(minutes=5)
            code, refused, _ = await browser.get(f"{BASE}/sessions/{result['id']}/greeting?environment=SANDBOX")
            self.assertEqual((code, refused.get("reason_code")), (404, "NO_GREETING"), refused)
        finally:
            self.app.state.speech = None
        self.assertEqual(result["name_check"]["result"], "MATCH")
        self.assertIn("CHALLENGE_COMPLETED", result["liveness"]["reason_codes"])
        self.assertTrue(result["liveness"]["accepted_uncalibrated"])
        self.assertNotIn("scores", result["quality"])
        self.assertNotIn("match", result)  # scores stay server-side
        self.assertNotIn("diagnostics", result["liveness"])  # pose and thresholds stay server-side
        with Session(self.engine) as db:
            stored = db.get(PartnerFaceSession, UUID(result["id"])).liveness["diagnostics"]
        self.assertIn("baseline", stored)
        self.assertTrue(stored["steps"] and all("best_movement" in item for item in stored["steps"]))

        code, again, _ = await browser.post(f"{BASE}/sessions/{result['id']}/verify?environment=SANDBOX")
        self.assertEqual((code, again["result_status"]), (200, "MATCHED"))  # idempotent

        code, history, _ = await browser.get(f"{BASE}/history?environment=SANDBOX")
        self.assertEqual(code, 200, history)
        self.assertIn(result["reference_id"], [item["reference_id"] for item in history["items"]])
        self.assertNotIn("identity", history["items"][0])
        with Session(self.engine) as db:
            session_row = db.get(PartnerFaceSession, UUID(result["id"]))
            self.assertIsNone(session_row.probe_ciphertext)  # cleared once decided
            logs = db.scalars(sa.select(PartnerApiLog).where(PartnerApiLog.source == "PORTAL")).all()
            self.assertGreaterEqual(len(logs), 3)
            self.assertEqual({row.service for row in logs}, {"FACE_RECOGNITION"})
            usage = db.scalar(sa.select(sa.func.sum(PartnerUsage.requests)).where(PartnerUsage.metric == "service:FACE_RECOGNITION"))
            self.assertGreaterEqual(usage, 3)
        actions = await self.audit_actions(browser)
        for action in ("FACE_ENROLLMENT_CREATED", "FACE_RECOGNITION_STARTED", "FACE_RECOGNITION_COMPLETED"):
            self.assertIn(action, actions)

    async def test_unknown_face_revoked_enrollment_and_ambiguous_matches_identify_nobody(self):
        browser, people = await self.seeded()
        await self.enroll(browser, people["SBX-KYC-0001"]["id"], 3)
        result = await self.recognize(browser, identity=9)
        self.assertEqual(result["result_status"], "NO_MATCH", result)
        self.assertIsNone(result["identity"])

        await self.enroll(browser, people["SBX-KYC-0002"]["id"], 3)  # the same face enrolled twice
        result = await self.recognize(browser, identity=3)
        self.assertEqual(result["result_status"], "AMBIGUOUS", result)
        self.assertIsNone(result["identity"])
        self.assertIsNone(result["announcement"])

        code, revoked, _ = await browser.post(f"{BASE}/identities/{people['SBX-KYC-0002']['id']}/revoke", {"reason": "Consent withdrawn"})
        self.assertEqual((code, revoked["enrollment_status"], revoked["has_template"]), (200, "REVOKED", False))
        self.assertIsNotNone(revoked["consent"]["withdrawn_at"])
        result = await self.recognize(browser, identity=3)
        self.assertEqual(result["identity"]["kyc_reference"], "SBX-KYC-0001")

        code, deleted, _ = await browser.post(f"{BASE}/identities/{people['SBX-KYC-0001']['id']}/deletion-request")
        self.assertEqual(deleted["enrollment_status"], "DELETION_REQUESTED")
        result = await self.recognize(browser, identity=3)
        self.assertEqual(result["result_status"], "NO_MATCH")

    async def test_pending_kyc_cannot_enroll_and_consent_is_required(self):
        browser, people = await self.seeded()
        code, refused, _ = await self.enroll(browser, people["SBX-KYC-0003"]["id"], 4)
        self.assertEqual(code, 409, refused)
        data = self.engine_fake.frame(real_head("LOOK_STRAIGHT"), 1, 4)
        code, refused, _ = await self.upload(browser, f"{BASE}/identities/{people['SBX-KYC-0001']['id']}/enroll",
                                             [("frames", data)], {"consent": "false", "notice_version": NOTICE_VERSION})
        self.assertEqual(code, 422, refused)
        code, refused, _ = await browser.post(f"{BASE}/identities", {"kyc_reference": "X-1", "full_name_km": "សុខ",
                                                                     "synthetic_data_confirmed": False})
        self.assertEqual(code, 422, refused)

    async def test_liveness_and_quality_failures(self):
        browser, people = await self.seeded()
        await self.enroll(browser, people["SBX-KYC-0001"]["id"], 3)
        result = await self.recognize(browser, identity=3, flat=True)
        self.assertEqual(result["result_status"], "LIVENESS_FAILED", result)
        self.assertIsNone(result["identity"])
        result = await self.recognize(browser, identity=3, faces=0)
        self.assertEqual(result["result_status"], "POOR_QUALITY", result)
        self.assertIn("FACE_NOT_DETECTED", result["reason_codes"])

    async def test_sandbox_scenarios_through_the_partner_api_use_keys_logs_and_quota(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser, permissions=["recognition:write", "recognition:read"])
        headers = {"X-API-Key": secret, "X-Organization-ID": org}
        api = self.browser()
        code, capabilities, _ = await api.get("/v1/face-recognition/partner-capabilities", headers=headers)
        self.assertEqual(code, 200, capabilities)
        self.assertTrue(capabilities["available"])
        self.assertEqual(len(capabilities["scenarios"]), 10)
        for scenario, (_, expected, reasons) in SCENARIOS.items():
            code, session, _ = await api.post("/v1/face-recognition/sessions", {"scenario": scenario}, headers=headers)
            if expected is None:
                self.assertEqual((code, session["reason_code"]), (403, "FACE_RECOGNITION_PERMISSION_DENIED"), session)
                continue
            self.assertEqual(code, 201, session)
            code, result, _ = await api.post(f"/v1/face-recognition/sessions/{session['id']}/verify", headers=headers)
            with self.subTest(scenario=scenario):
                self.assertEqual((code, result["result_status"]), (200, expected), result)
                self.assertTrue(result["simulated"])
                self.assertIn(reasons[0], result["reason_codes"])
                self.assertEqual(result["identity"] is not None, expected == "MATCHED")
        code, history, _ = await api.get("/v1/face-recognition/history?result_status=MATCHED", headers=headers)
        self.assertEqual((code, history["total"]), (200, 1), history)
        code, one, _ = await api.get(f"/v1/face-recognition/sessions/{history['items'][0]['id']}", headers=headers)
        self.assertEqual(one["identity"]["full_name_en"], "Sok Dara")
        with Session(self.engine) as db:
            endpoints = set(db.scalars(sa.select(PartnerApiLog.endpoint).where(PartnerApiLog.source == "API")))
            self.assertIn("/v1/face-recognition/sessions/{session_id}/verify", endpoints)
            usage = db.scalar(sa.select(sa.func.sum(PartnerUsage.requests)).where(PartnerUsage.metric == "service:FACE_RECOGNITION"))
            self.assertGreaterEqual(usage, 18)

    async def test_real_camera_flow_through_the_partner_api(self):
        browser, people = await self.seeded()
        await self.enroll(browser, people["SBX-KYC-0001"]["id"], 3)
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser, permissions=["recognition:write", "recognition:read"])
        headers = {"X-API-Key": secret, "X-Organization-ID": org}
        api = self.browser()
        code, session, _ = await api.post("/v1/face-recognition/sessions", {"claimed_name": "SOK DARA"}, headers=headers)
        self.assertEqual(code, 201, session)
        frame = self.engine_fake.frame(real_head("LOOK_STRAIGHT"), 1, 3)
        raw, content_type = multipart({}, [("frame", "p.png", "image/png", frame)])
        code, preview, _ = await call(self.app, f"/v1/face-recognition/sessions/{session['id']}/preview", "POST", raw=raw,
                                      content_type=content_type, headers=headers)
        self.assertEqual((code, preview["state"]), (200, "FACE_DETECTED"), preview)
        self.assertIsNone(preview.get("movement"))
        # During a movement step the page asks whether a frame shows the movement before keeping it.
        moving = session["challenge_steps"][1]["step"]
        baseline = [("baseline", f"b{i}.png", "image/png", self.engine_fake.frame(real_head("LOOK_STRAIGHT"), 1, 3))
                    for i in range(2)]
        for pose_name, expected in (("LOOK_STRAIGHT", "KEEP_GOING"), (moving, "DONE")):
            raw, content_type = multipart({"step": "1"}, [("frame", "m.png", "image/png",
                                                           self.engine_fake.frame(real_head(pose_name), 1, 3)), *baseline])
            code, guided, _ = await call(self.app, f"/v1/face-recognition/sessions/{session['id']}/preview", "POST",
                                         raw=raw, content_type=content_type, headers=headers)
            self.assertEqual((code, guided["movement"]["step"], guided["movement"]["state"]), (200, moving, expected), guided)
        # Later frames send the measured baseline pose instead of the baseline frames: same answer, smaller upload.
        pose_text = json.dumps(guided["movement"]["baseline_pose"])
        raw, content_type = multipart({"step": "1", "baseline_pose": pose_text},
                                      [("frame", "m.png", "image/png", self.engine_fake.frame(real_head(moving), 1, 3))])
        code, again, _ = await call(self.app, f"/v1/face-recognition/sessions/{session['id']}/preview", "POST",
                                    raw=raw, content_type=content_type, headers=headers)
        self.assertEqual((code, again["movement"]["state"]), (200, "DONE"), again)
        raw, content_type = multipart({"step": "1", "baseline_pose": "[1, 2]"}, [("frame", "m.png", "image/png", frame)])
        code, bad, _ = await call(self.app, f"/v1/face-recognition/sessions/{session['id']}/preview", "POST",
                                  raw=raw, content_type=content_type, headers=headers)
        self.assertEqual((code, bad["reason_code"]), (422, "BASELINE_UNUSABLE"), bad)
        raw, content_type = multipart({"step": "0"}, [("frame", "m.png", "image/png", frame), *baseline])
        code, refused, _ = await call(self.app, f"/v1/face-recognition/sessions/{session['id']}/preview", "POST",
                                      raw=raw, content_type=content_type, headers=headers)
        self.assertEqual((code, refused["reason_code"]), (422, "FRAME_STEP_INVALID"), refused)
        frames = self.frames([item["step"] for item in session["challenge_steps"]], 3)
        raw, content_type = multipart({"steps": ",".join(str(index) for index, _ in frames)},
                                      [("frames", f"f{i}.png", "image/png", data) for i, (_, data) in enumerate(frames)])
        code, captured, _ = await call(self.app, f"/v1/face-recognition/sessions/{session['id']}/capture", "POST", raw=raw,
                                       content_type=content_type, headers=headers)
        self.assertEqual((code, captured["status"]), (200, "CAPTURED"), captured)
        code, result, _ = await api.post(f"/v1/face-recognition/sessions/{session['id']}/verify", headers=headers)
        self.assertEqual((code, result["result_status"]), (200, "MATCHED"), result)
        self.assertEqual(result["identity"]["full_name_en"], "Sok Dara")
        self.assertEqual(result["name_check"]["result"], "MATCH")
        self.assertEqual(result["source"], "API")
        code, missing, _ = await api.post("/v1/face-recognition/sessions/00000000-0000-0000-0000-000000000000/verify", headers=headers)
        self.assertEqual((code, missing["reason_code"]), (404, "SESSION_NOT_FOUND"), missing)

    async def test_docs_describe_the_face_recognition_contract(self):
        browser, _ = await self.approved_partner()
        code, docs, _ = await browser.get("/api/partner/documentation")
        self.assertEqual(code, 200, docs)
        endpoints = {(item["method"], item["path"]): item for item in docs["endpoints"] if "face-recognition" in item["path"]}
        self.assertEqual(len(endpoints), 7)
        capture = endpoints[("POST", "/v1/face-recognition/sessions/{session_id}/capture")]
        self.assertIn("0,0,0,1,1,1,2,2,2", capture["samples"]["curl"])
        verify = endpoints[("POST", "/v1/face-recognition/sessions/{session_id}/verify")]
        fields = {field["name"] for row in verify["responses"] if row["status"] == "200" for field in row["fields"]}
        self.assertTrue({"result_status", "reference_id", "identity", "reason_codes"} <= fields, fields)
        self.assertIn("409", {row["status"] for row in endpoints[("POST", "/v1/face-recognition/sessions")]["responses"]})

    async def test_service_must_be_enabled_and_keys_need_the_recognition_scope(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)  # default scopes: no recognition
        api = self.browser()
        code, refused, _ = await api.post("/v1/face-recognition/sessions", {}, headers={"X-API-Key": secret, "X-Organization-ID": org})
        self.assertEqual(code, 403, refused)
        with Session(self.engine) as db, db.begin():
            quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.environment == "SANDBOX"))
            quota.allowed_services = [item for item in quota.allowed_services if item != "FACE_RECOGNITION"]
        code, refused, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        self.assertEqual((code, refused["reason_code"]), (403, "SERVICE_NOT_ENABLED"), refused)

    async def test_production_stays_closed_until_enabled_and_the_biometric_gate_is_ready(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        code, created, _ = await self.browser().post(
            "/v1/kyc/sessions", {"user_id": "go-live-test", "country": "KH", "expected_document_type": "KH_NATIONAL_ID",
                                 "verification_level": "DOCUMENT_ONLY"}, headers={"X-API-Key": secret, "X-Organization-ID": org})
        from kyc.db.models import KYCSession
        from kyc.domain.enums import SessionStatus
        with Session(self.engine) as db, db.begin():
            db.execute(sa.update(KYCSession).where(KYCSession.id == UUID(created["session_id"])).values(status=SessionStatus.VERIFIED))
        code, submitted, _ = await browser.post("/api/partner/go-live", SUBMISSION)
        admin = await self.admin()
        code, approved, _ = await admin.post(f"/api/admin/go-live/{submitted['id']}/approve", {"note": "Use case checked."})
        self.assertEqual(code, 200, approved)
        with Session(self.engine) as db:
            production = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.environment == "PRODUCTION"))
            self.assertNotIn("FACE_RECOGNITION", production.allowed_services)  # opt-in per partner
        code, refused, _ = await browser.post(f"{BASE}/sessions", {"environment": "PRODUCTION", "scenario": "ENROLLED_MATCH"})
        self.assertEqual((code, refused["reason_code"]), (422, "SCENARIOS_SANDBOX_ONLY"), refused)
        with Session(self.engine) as db, db.begin():
            quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.environment == "PRODUCTION"))
            quota.allowed_services = [*quota.allowed_services, "FACE_RECOGNITION"]
        code, refused, _ = await browser.post(f"{BASE}/sessions", {"environment": "PRODUCTION"})
        self.assertEqual((code, refused["reason_code"]), (409, "PRODUCTION_RECOGNITION_NOT_ENABLED"), refused)
        code, current, _ = await admin.get("/api/admin/face-recognition/settings")
        code, saved, _ = await admin.put("/api/admin/face-recognition/settings",
                                         {"settings": current["settings"] | {"production_enabled": True}, "reason": "Pilot approval"})
        self.assertEqual(code, 200, saved)
        code, refused, _ = await browser.post(f"{BASE}/sessions", {"environment": "PRODUCTION"})
        self.assertEqual((code, refused["reason_code"]), (503, "PRODUCTION_RECOGNITION_NOT_READY"), refused)
        self.assertEqual(refused["result"], "TECHNICAL_ERROR")

    async def test_superadmin_overview_settings_logs_review_and_enrollment_management(self):
        browser, people = await self.seeded()
        await self.enroll(browser, people["SBX-KYC-0001"]["id"], 3)
        await self.recognize(browser, identity=3)
        code, scenario, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX", "scenario": "KYC_NOT_VERIFIED"})
        code, review, _ = await browser.post(f"{BASE}/sessions/{scenario['id']}/verify?environment=SANDBOX")
        self.assertEqual(review["review_status"], "PENDING")
        admin = await self.admin()

        code, overview, _ = await admin.get("/api/admin/face-recognition/overview?environment=SANDBOX")
        self.assertEqual(code, 200, overview)
        totals = overview["totals"]
        self.assertEqual((totals["matched"], totals["manual_review"], totals["review_queue"], totals["enrolled_sandbox"]), (1, 1, 1, 1))
        self.assertEqual(totals["success_rate"], 0.5)

        code, enrollments, _ = await admin.get("/api/admin/face-recognition/enrollments?search=sbx-kyc-0001")
        self.assertEqual((code, enrollments["total"]), (200, 1), enrollments)
        row = enrollments["items"][0]
        self.assertNotIn("full_name_km", row)  # superadmins see metadata, not names or templates
        self.assertNotIn("template_ciphertext", str(row))

        code, logs, _ = await admin.get("/api/admin/face-recognition/logs?environment=SANDBOX")
        self.assertEqual((code, logs["total"]), (200, 2), logs)
        self.assertEqual({item["provider"] for item in logs["items"]}, {"opencv-sface"})
        self.assertTrue(all(item["audit_reference"] for item in logs["items"]))

        code, queue, _ = await admin.get("/api/admin/face-recognition/review-queue")
        self.assertEqual(queue["total"], 1)
        code, decided, _ = await admin.post(f"/api/admin/face-recognition/sessions/{scenario['id']}/review",
                                            {"decision": "REJECTED", "note": "Simulated: KYC not verified."})
        self.assertEqual((code, decided["review_status"]), (200, "REJECTED"), decided)

        code, revoked, _ = await admin.post(f"/api/admin/face-recognition/enrollments/{row['id']}/revoke",
                                            {"environment": "SANDBOX", "partner_id": row["partner"]["id"], "reason": "Retention review"})
        self.assertEqual(code, 200, revoked)
        result = await self.recognize(browser, identity=3)
        self.assertEqual(result["result_status"], "NO_MATCH")

        code, _, _ = await browser.post(f"{BASE}/identities/{row['id']}/deletion-request")
        code, done, _ = await admin.post(f"/api/admin/face-recognition/enrollments/{row['id']}/complete-deletion",
                                         {"partner_id": row["partner"]["id"]})
        self.assertEqual(code, 200, done)
        with Session(self.engine) as db:
            tombstone = db.get(PartnerFaceIdentity, UUID(row["id"]))
            self.assertEqual((tombstone.enrollment_status, tombstone.full_name_km), ("DELETED", "[deleted]"))

        code, current, _ = await admin.get("/api/admin/face-recognition/settings")
        self.assertEqual(code, 200, current)
        code, refused, _ = await admin.put("/api/admin/face-recognition/settings",
                                           {"settings": current["settings"] | {"review_threshold": 0.9}, "reason": "Typo test"})
        self.assertEqual(code, 422, refused)
        code, saved, _ = await admin.put("/api/admin/face-recognition/settings",
                                         {"settings": current["settings"] | {"enabled": False}, "reason": "Maintenance window"})
        self.assertEqual((code, saved["version"]), (200, 1), saved)
        code, refused, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        self.assertEqual((code, refused["reason_code"]), (503, "FACE_RECOGNITION_DISABLED"), refused)
        with Session(self.engine) as db:
            actions = set(db.scalars(sa.select(PartnerAuditLog.action)))
        self.assertTrue({"FACE_RECOGNITION_SETTINGS_CHANGED", "FACE_RECOGNITION_REVIEWED", "FACE_ENROLLMENT_REVOKED_BY_ADMIN",
                         "FACE_DELETION_COMPLETED"} <= actions)

    async def test_portal_permissions(self):
        browser, _ = await self.register()
        code, refused, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        self.assertEqual(code, 403, refused)  # pending partner
        code, refused, _ = await self.browser().post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        self.assertEqual(code, 401, refused)


if __name__ == "__main__":
    unittest.main()


class FaceRecognitionFromKycTests(FaceRecognitionPortalTests):
    """A person who finished KYC agrees on the verification page; recognition then finds them from their selfie."""

    async def hosted_session(self, browser, offer=True):
        org = await self.environment_org(browser)
        workflow = {"country": "KH", "expected_document_type": "KH_NATIONAL_ID", "offer_face_recognition": offer}
        code, app, _ = await browser.post("/api/partner/applications?environment=SANDBOX", {
            "name": "Front desk", "workflows": {"checkin": workflow}, "return_urls": ["https://1.1.1.1/return"],
            "branding": {"display_name": "JobNex"}})
        self.assertEqual(code, 201, app)
        code, credential, _ = await browser.post(f"/api/partner/applications/{app['id']}/credentials?environment=SANDBOX",
                                                 {"name": "backend"})
        self.assertEqual(code, 201, credential)
        code, row, _ = await self.browser().post("/v1/verification-sessions", {
            "external_subject_id": "CAND-1", "workflow_id": "checkin", "return_url": "https://1.1.1.1/return"},
            headers={"X-API-Key": credential["secret"], "X-Organization-ID": org})
        self.assertIn(code, (200, 201), row)
        capture = {"X-Organization-ID": org, "Authorization": "Bearer " + row["capture_token"]}
        return UUID(org), UUID(row["session_id"]), capture

    def finish_kyc(self, org, session_id, status, identity=6):
        """Stand-in for a finished KYC: its status, the selfie template and the names read from the card."""
        from kyc.db.models import BiometricTemplate, DocumentField, IdentityDocument, KYCSession
        from kyc.domain.enums import SessionStatus
        from kyc.biometrics.embeddings import serialize_embedding
        from kyc.services.biometrics import _template_context
        from tests.test_liveness import unit
        from datetime import datetime, timedelta, timezone
        from uuid import uuid4
        with Session(self.engine) as db, db.begin():
            record = db.get(KYCSession, session_id)
            record.status = SessionStatus(status)
            embedding = unit(identity)
            template_id = uuid4()
            sealed, version = self.app.state.biometric_cipher.seal(
                serialize_embedding(embedding), _template_context(record, template_id, "LIVE_SELFIE", embedding))
            db.add(BiometricTemplate(id=template_id, organization_id=org, session_id=session_id, source="LIVE_SELFIE",
                                     model_name=embedding.model_name, model_version=embedding.model_version,
                                     model_sha256=embedding.model_sha256, template_ciphertext=sealed, key_version=version,
                                     delete_after=datetime.now(timezone.utc) + timedelta(days=30)))
            cipher = self.app.state.field_cipher
            document = db.scalar(sa.select(IdentityDocument).where(IdentityDocument.session_id == session_id))
            if document is None:
                document = IdentityDocument(organization_id=org, session_id=session_id, document_type=record.expected_document_type,
                                            issuing_country="KH", delete_after=datetime.now(timezone.utc) + timedelta(days=30))
                db.add(document)
                db.flush()
            if cipher is not None:
                for name, value in (("full_name", "KHEN PHAKDEY"), ("full_name_local", "ខេន ភក្តី"), ("sex", "M")):
                    context = f"field/{org}/{session_id}/{document.id}/{name}/normalized"
                    sealed_value, field_version = cipher.seal(value, context)
                    db.add(DocumentField(organization_id=org, session_id=session_id, document_id=document.id, field_name=name,
                                         normalized_value_ciphertext=sealed_value, key_version=field_version, confidence=0.99))

    def set_status(self, session_id, status):
        from kyc.db.models import KYCSession
        from kyc.domain.enums import SessionStatus
        with Session(self.engine) as db, db.begin():
            db.get(KYCSession, session_id).status = SessionStatus(status)

    async def test_person_agrees_after_kyc_and_is_recognized_once_verified(self):
        browser, _ = await self.approved_partner()
        org, session_id, capture = await self.hosted_session(browser)
        path = f"/v1/verification-sessions/{session_id}"
        code, context, _ = await self.browser().get(path + "/capture-context", headers=capture)
        self.assertEqual(code, 200, context)
        offer = context["face_recognition_offer"]
        self.assertEqual((offer["available"], offer["agreed"]), (True, False))
        # Not before the verification is complete.
        code, early, _ = await self.browser().post(path + "/face-recognition-consent",
                                                   {"agree": True, "notice_version": offer["notice_version"]}, headers=capture)
        self.assertEqual(code, 409, early)
        self.finish_kyc(org, session_id, "MANUAL_REVIEW")
        # A wrong notice is refused; "No thanks" creates nothing.
        code, bad, _ = await self.browser().post(path + "/face-recognition-consent", {"agree": True, "notice_version": "old"},
                                                 headers=capture)
        self.assertEqual(code, 422, bad)
        code, declined, _ = await self.browser().post(path + "/face-recognition-consent", {"agree": False}, headers=capture)
        self.assertEqual((code, declined), (200, {"agreed": False}))
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PartnerFaceIdentity)
                                       .where(PartnerFaceIdentity.kyc_session_id == session_id)), 0)
        code, agreed, _ = await self.browser().post(path + "/face-recognition-consent",
                                                    {"agree": True, "notice_version": offer["notice_version"]}, headers=capture)
        self.assertEqual((code, agreed), (200, {"agreed": True}), agreed)
        code, context, _ = await self.browser().get(path + "/capture-context", headers=capture)
        self.assertTrue(context["face_recognition_offer"]["agreed"])

        # Still in review: listed as pending, and not found.
        code, people, _ = await browser.get(f"{BASE}/identities")
        self.assertEqual(code, 200, people)
        person = next(item for item in people["items"] if item["from_kyc"])
        self.assertEqual((person["kyc_status"], person["enrollment_status"], person["synthetic"]), ("PENDING", "ENROLLED", False))
        self.assertTrue(person["has_template"])
        result = await self.recognize(browser, identity=6)
        self.assertEqual(result["result_status"], "NO_MATCH", result)

        # Verified by a reviewer: recognized from the KYC selfie, with the names read from the card.
        self.set_status(session_id, "VERIFIED")
        result = await self.recognize(browser, identity=6)
        self.assertEqual(result["result_status"], "MATCHED", result)
        self.assertEqual((result["identity"]["full_name_en"], result["identity"]["full_name_km"]), ("KHEN PHAKDEY", "ខេន ភក្តី"))
        # Welcomed with the polite title from the card's sex, like a shop MC.
        self.assertIn("លោក ខេន ភក្តី !", result["announcement"]["text_km"])
        self.assertIn("Mr. Khen Phakdey!", result["announcement"]["text_en"])
        self.assertFalse(result["identity"]["synthetic"])
        # Someone else's face is not.
        self.assertNotEqual((await self.recognize(browser, identity=7))["result_status"], "MATCHED")
        # Its details follow the KYC: the partner cannot edit or camera-enroll it.
        code, refused, _ = await browser.put(f"{BASE}/identities/{person['id']}", {
            "kyc_reference": "X-1", "full_name_km": "x", "synthetic_data_confirmed": True})
        self.assertEqual(code, 409, refused)
        # Rejected later: no longer found.
        self.set_status(session_id, "REJECTED")
        self.assertEqual((await self.recognize(browser, identity=6))["result_status"], "NO_MATCH")
        self.assertIn("FACE_ENROLLMENT_CREATED", await self.audit_actions(browser))

    async def test_not_offered_unless_the_workflow_asks(self):
        browser, _ = await self.approved_partner()
        org, session_id, capture = await self.hosted_session(browser, offer=False)
        path = f"/v1/verification-sessions/{session_id}"
        code, context, _ = await self.browser().get(path + "/capture-context", headers=capture)
        self.assertFalse(context["face_recognition_offer"]["available"])
        self.finish_kyc(org, session_id, "VERIFIED")
        code, refused, _ = await self.browser().post(path + "/face-recognition-consent",
                                                     {"agree": True, "notice_version": NOTICE_VERSION}, headers=capture)
        self.assertEqual(code, 409, refused)


class QuickCheckTests(FaceRecognitionPortalTests):
    async def test_quick_check_partner_is_recognized_without_head_movement(self):
        browser, people = await self.seeded()
        code, _, _ = await self.enroll(browser, people["SBX-KYC-0001"]["id"], 3)
        self.assertEqual(code, 200)
        other, _ = await self.approved_partner()
        code, me, _ = await browser.get("/api/partner/auth/me")
        partner_id = me["partner"]["id"]
        admin = await self.admin()
        code, current, _ = await admin.get("/api/admin/face-recognition/settings")
        self.assertIn(partner_id, [item["id"] for item in current["partners"]])
        code, saved, _ = await admin.put("/api/admin/face-recognition/settings", {
            "settings": current["settings"] | {"quick_check_partners": [partner_id]}, "reason": "Mart greeting pilot"})
        self.assertEqual(code, 200, saved)
        code, bad, _ = await admin.put("/api/admin/face-recognition/settings", {
            "settings": current["settings"] | {"quick_check_partners": ["not-an-id"]}, "reason": "Typo in partner id"})
        self.assertEqual(code, 422, bad)
        # This partner: one look, no movement, labelled as a quick check.
        code, session, _ = await browser.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        self.assertEqual([item["step"] for item in session["challenge_steps"]], ["LOOK_STRAIGHT"])
        result = await self.recognize(browser, identity=3)
        self.assertEqual((result["result_status"], result["check_mode"]), ("MATCHED", "QUICK"), result)
        self.assertEqual(result["liveness"]["result"], "NOT_REQUIRED")
        # Every other partner still has the head movement.
        code, session, _ = await other.post(f"{BASE}/sessions", {"environment": "SANDBOX"})
        self.assertGreater(len(session["challenge_steps"]), 1)
