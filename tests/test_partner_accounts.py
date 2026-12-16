"""Partner portal phases 1-2: registration, sign-in, 2FA, superadmin review, environments, dashboard."""

import time
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import Organization
from kyc.db.partner_models import (Partner, PartnerApplication, PartnerAuditLog, PartnerEnvironment, PartnerQuota,
                                   PartnerUser, PlatformNotification, PortalSession)
from kyc.partners.security import totp_code, verify_totp
from tests.partner_helpers import PASSWORD, PortalCase, registration


class RegistrationTests(PortalCase):
    async def test_registration_creates_pending_application_owner_and_notification(self):
        browser, body = await self.register()
        code, me, _ = await browser.get("/api/partner/auth/me")
        self.assertEqual(code, 200, me)
        self.assertEqual(me["user"]["role"], "OWNER")
        self.assertEqual(me["partner"]["status"], "PENDING")
        self.assertEqual(me["environments"], {})
        code, application, _ = await browser.get("/api/partner/application")
        self.assertEqual((code, application["status"]), (200, "PENDING"))
        self.assertEqual(application["requested_services"], ["FACE_MATCH", "LIVENESS", "MRZ", "OCR"])
        with Session(self.engine) as db:
            user = db.scalar(sa.select(PartnerUser).where(PartnerUser.email == body["owner_email"]))
            self.assertTrue(user.password_hash.startswith("scrypt$"))
            self.assertNotIn(PASSWORD, user.password_hash)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PlatformNotification)), 1)
            # The session cookie is stored only as a hash.
            stored = db.scalars(sa.select(PortalSession.token_sha256)).all()
            self.assertNotIn(browser.cookies["kyc_portal"], stored)

    async def test_pending_partner_cannot_use_environment_features(self):
        browser, _ = await self.register()
        code, body, _ = await browser.get("/api/partner/dashboard")
        self.assertEqual(code, 200)
        self.assertFalse(body["environment_ready"])
        code, envs, _ = await browser.get("/api/partner/environments")
        self.assertEqual([item["status"] for item in envs["environments"]], ["PENDING_APPROVAL", "LOCKED"])

    async def test_validation_and_duplicates(self):
        for overrides, expected in [({"accept_terms": False}, 422), ({"country": "ZZ"}, 422),
                                    ({"requested_services": []}, 422), ({"password": "short"}, 422),
                                    ({"password": "dara-example-password-1A"}, 422), ({"website": "javascript:alert(1)"}, 422),
                                    ({"company_email": "not-an-email"}, 422), ({"unexpected": 1}, 422)]:
            code, body, _ = await self.browser().post("/api/partner/register", registration(**overrides))
            self.assertEqual(code, expected, (overrides, body))
        first = registration()
        code, _, _ = await self.browser().post("/api/partner/register", first)
        self.assertEqual(code, 201)
        code, body, _ = await self.browser().post("/api/partner/register", registration(owner_email=first["owner_email"]))
        self.assertEqual(code, 409, body)
        code, body, _ = await self.browser().post("/api/partner/register", registration(
            registration_number=first["registration_number"]))
        self.assertEqual(code, 409, body)

    async def test_csrf_header_and_foreign_origin_are_required(self):
        code, _, _ = await self.browser().post("/api/partner/register", registration(), csrf=False)
        self.assertEqual(code, 403)
        code, _, _ = await self.browser().post("/api/partner/register", registration(),
                                               headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)


class SignInTests(PortalCase):
    async def test_login_logout_and_wrong_password(self):
        _, body = await self.register()
        browser = self.browser()
        code, result, headers = await browser.post("/api/partner/auth/login", {"email": body["owner_email"], "password": PASSWORD})
        self.assertEqual(code, 200, result)
        self.assertIn("HttpOnly", headers["set-cookie"])
        self.assertIn("SameSite=strict", headers["set-cookie"])
        self.assertIn("Path=/api", headers["set-cookie"])
        code, _, _ = await browser.get("/api/partner/auth/me")
        self.assertEqual(code, 200)
        code, _, _ = await browser.post("/api/partner/auth/logout")
        self.assertEqual(code, 200)
        code, _, _ = await browser.get("/api/partner/auth/me")
        self.assertEqual(code, 401)
        code, result, _ = await self.browser().post("/api/partner/auth/login", {"email": body["owner_email"], "password": "Wrong-password-1"})
        self.assertEqual((code, result["detail"]), (401, "Email or password is incorrect."))
        code, result2, _ = await self.browser().post("/api/partner/auth/login", {"email": "nobody@example.com", "password": "Wrong-password-1"})
        self.assertEqual((code, result2["detail"]), (401, result["detail"]))

    async def test_lockout_after_repeated_failures(self):
        _, body = await self.register()
        for _ in range(5):
            code, _, _ = await self.browser().post("/api/partner/auth/login", {"email": body["owner_email"], "password": "Wrong-password-1"})
            self.assertEqual(code, 401)
        code, _, _ = await self.browser().post("/api/partner/auth/login", {"email": body["owner_email"], "password": PASSWORD})
        self.assertEqual(code, 423)

    async def test_forged_or_admin_cookie_is_refused(self):
        browser = self.browser()
        browser.cookies["kyc_portal"] = "pps_" + "x" * 43
        code, _, _ = await browser.get("/api/partner/auth/me")
        self.assertEqual(code, 401)
        admin = await self.admin()
        # The superadmin cookie is not a partner session, and a partner cookie is not an admin session.
        code, _, _ = await self.browser().get("/api/partner/auth/me", headers={"cookie": f"kyc_portal={admin.cookies['kyc_admin']}"})
        self.assertEqual(code, 401)
        partner, _ = await self.register()
        code, _, _ = await self.browser().get("/api/admin/auth/me", headers={"cookie": f"kyc_admin={partner.cookies['kyc_portal']}"})
        self.assertEqual(code, 401)

    async def test_two_factor_setup_login_and_replay(self):
        browser, body = await self.register()
        code, setup, _ = await browser.post("/api/partner/settings/2fa/setup")
        self.assertEqual(code, 200, setup)
        secret = setup["secret"]
        step = int(time.time() // 30)
        code, _, _ = await browser.post("/api/partner/settings/2fa/enable", {"code": "000000" if totp_code(secret, step) != "000000" else "111111"})
        self.assertEqual(code, 422)
        code, result, _ = await browser.post("/api/partner/settings/2fa/enable", {"code": totp_code(secret, step)})
        self.assertEqual(code, 200, result)
        with Session(self.engine) as db:
            user = db.scalar(sa.select(PartnerUser).where(PartnerUser.email == body["owner_email"]))
            self.assertNotIn(secret.encode(), user.totp_secret_ciphertext)
        fresh = self.browser()
        code, result, _ = await fresh.post("/api/partner/auth/login", {"email": body["owner_email"], "password": PASSWORD})
        self.assertEqual((code, result["mfa_required"]), (200, True))
        code, _, _ = await fresh.get("/api/partner/dashboard")
        self.assertEqual(code, 401)
        # The step used to enable 2FA cannot be replayed.
        code, _, _ = await fresh.post("/api/partner/auth/mfa", {"code": totp_code(secret, step)})
        self.assertEqual(code, 401)
        code, _, _ = await fresh.post("/api/partner/auth/mfa", {"code": totp_code(secret, step + 1)})
        self.assertEqual(code, 200)
        code, _, _ = await fresh.get("/api/partner/dashboard")
        self.assertEqual(code, 200)

    async def test_password_change_ends_other_sessions(self):
        browser, body = await self.register()
        other = self.browser()
        await other.post("/api/partner/auth/login", {"email": body["owner_email"], "password": PASSWORD})
        code, result, _ = await browser.post("/api/partner/settings/password",
                                             {"current_password": PASSWORD, "new_password": "Another-Strong-Pass-7"})
        self.assertEqual((code, result["other_sessions_ended"]), (200, 1), result)
        self.assertEqual((await other.get("/api/partner/auth/me"))[0], 401)
        self.assertEqual((await browser.get("/api/partner/auth/me"))[0], 200)


def test_totp_vectors():
    # RFC 6238 SHA-1 vector: secret "12345678901234567890", T=59s → 94287082 (8 digits) → 287082 (6 digits).
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp_code(secret, 1) == "287082"
    assert verify_totp(secret, "287082", None, now=59) == 1
    assert verify_totp(secret, "287082", 1, now=59) is None


class TotpVectorTests(PortalCase):
    def test_rfc6238(self):
        test_totp_vectors()


class SuperadminReviewTests(PortalCase):
    async def test_approval_provisions_isolated_sandbox(self):
        browser, body = await self.approved_partner()
        code, me, _ = await browser.get("/api/partner/auth/me")
        self.assertEqual(me["partner"]["status"], "ACTIVE")
        self.assertEqual(list(me["environments"]), ["SANDBOX"])
        with Session(self.engine) as db:
            partner = db.scalar(sa.select(Partner).where(Partner.company_email == body["company_email"]))
            env = db.scalar(sa.select(PartnerEnvironment).where(PartnerEnvironment.partner_id == partner.id))
            organization = db.get(Organization, env.organization_id)
            self.assertEqual((organization.partner_id, organization.environment), (partner.id, "SANDBOX"))
            quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == partner.id))
            self.assertEqual((quota.environment, quota.monthly_quota), ("SANDBOX", self.settings.sandbox_monthly_quota))
            actions = set(db.scalars(sa.select(PartnerAuditLog.action).where(PartnerAuditLog.partner_id == partner.id)))
            self.assertTrue({"PARTNER_REGISTERED", "APPLICATION_APPROVED", "ENVIRONMENT_PROVISIONED"} <= actions)
        code, envs, _ = await browser.get("/api/partner/environments")
        self.assertEqual([(item["environment"], item["available"]) for item in envs["environments"]],
                         [("SANDBOX", True), ("PRODUCTION", False)])
        code, dashboard, _ = await browser.get("/api/partner/dashboard?environment=SANDBOX")
        self.assertEqual(code, 200, dashboard)
        self.assertEqual(dashboard["stats"]["remaining_monthly_quota"], self.settings.sandbox_monthly_quota)
        self.assertEqual(len(dashboard["charts"]["daily"]), 30)
        self.assertEqual(len(dashboard["charts"]["weekly"]), 12)
        self.assertEqual(len(dashboard["charts"]["monthly"]), 12)

    async def test_rejection_and_double_decision(self):
        browser, body = await self.register()
        admin = await self.admin()
        _, apps, _ = await admin.get("/api/admin/applications")
        app_id = apps["items"][0]["id"]
        code, result, _ = await admin.post(f"/api/admin/applications/{app_id}/reject", {"note": "Registry mismatch."})
        self.assertEqual((code, result["status"]), (200, "REJECTED"))
        code, _, _ = await admin.post(f"/api/admin/applications/{app_id}/approve", {"note": "Changed mind"})
        self.assertEqual(code, 409)
        _, application, _ = await browser.get("/api/partner/application")
        self.assertEqual((application["status"], application["decision_note"]), ("REJECTED", "Registry mismatch."))

    async def test_partner_cannot_reach_admin_routes_and_anonymous_cannot_either(self):
        browser, _ = await self.register()
        for path in ("/api/admin/applications", "/api/admin/partners", "/api/admin/notifications"):
            self.assertEqual((await browser.get(path))[0], 401)
            self.assertEqual((await self.browser().get(path))[0], 401)

    async def test_suspension_locks_out_sessions_and_tenants(self):
        browser, body = await self.approved_partner()
        admin = await self.admin()
        _, partners, _ = await admin.get("/api/admin/partners?status=ACTIVE")
        partner_id = partners["items"][0]["id"]
        code, _, _ = await admin.post(f"/api/admin/partners/{partner_id}/suspend", {"note": "Compliance hold"})
        self.assertEqual(code, 200)
        self.assertEqual((await browser.get("/api/partner/dashboard"))[0], 401)
        with Session(self.engine) as db:
            for env in db.scalars(sa.select(PartnerEnvironment).where(PartnerEnvironment.partner_id == UUID(partner_id))):
                self.assertFalse(db.get(Organization, env.organization_id).active)
        code, _, _ = await admin.post(f"/api/admin/partners/{partner_id}/reactivate", {"note": "Cleared"})
        self.assertEqual(code, 200)

    async def test_notifications_and_partner_detail(self):
        await self.register()
        admin = await self.admin()
        code, inbox, _ = await admin.get("/api/admin/notifications?unread=true")
        self.assertEqual((code, inbox["unread"]), (200, 1))
        code, _, _ = await admin.post(f"/api/admin/notifications/{inbox['items'][0]['id']}/read")
        self.assertEqual(code, 200)
        _, inbox, _ = await admin.get("/api/admin/notifications?unread=true")
        self.assertEqual(inbox["unread"], 0)
        _, partners, _ = await admin.get("/api/admin/partners?search=fintech")
        code, detail, _ = await admin.get(f"/api/admin/partners/{partners['items'][0]['id']}")
        self.assertEqual(code, 200)
        self.assertEqual(detail["members"][0]["role"], "OWNER")
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PartnerApplication)), 1)


class TenantIsolationTests(PortalCase):
    async def test_partners_only_see_their_own_data(self):
        alice, _ = await self.approved_partner()
        bob, bob_body = await self.approved_partner()
        _, alice_me, _ = await alice.get("/api/partner/auth/me")
        _, bob_me, _ = await bob.get("/api/partner/auth/me")
        self.assertNotEqual(alice_me["partner"]["id"], bob_me["partner"]["id"])
        _, profile, _ = await alice.get("/api/partner/profile")
        self.assertNotEqual(profile["company_email"], bob_body["company_email"])
        code, _, _ = await alice.request("/api/partner/profile", "PATCH", {"contact_name": "Alice Changed"})
        self.assertEqual(code, 200)
        _, bob_profile, _ = await bob.get("/api/partner/profile")
        self.assertNotEqual(bob_profile["contact_name"], "Alice Changed")


def _multipart(name: str, filename: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = "kyc-test-boundary"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


class CompanyLogoTests(PortalCase):
    async def test_logo_is_re_encoded_served_to_its_partner_only_and_removable(self):
        from io import BytesIO
        from PIL import Image
        alice, _ = await self.approved_partner()
        bob, _ = await self.approved_partner()
        source = BytesIO()
        Image.new("RGB", (900, 600), (20, 120, 220)).save(source, format="JPEG")
        raw, content_type = _multipart("file", "logo.jpg", source.getvalue(), "image/jpeg")
        code, profile, _ = await alice.request("/api/partner/profile/logo", "PUT", raw=raw, content_type=content_type)
        self.assertEqual(code, 200, profile)
        self.assertTrue(profile["logo_url"].startswith("/api/partner/profile/logo?v="))
        code, png, headers = await alice.get(profile["logo_url"])
        self.assertEqual((code, headers["content-type"]), (200, "image/png"))
        with Image.open(BytesIO(png)) as image:
            self.assertEqual((image.format, max(image.size)), ("PNG", 256))
        _, me, _ = await alice.get("/api/partner/auth/me")
        self.assertEqual(me["partner"]["logo_url"], profile["logo_url"])
        code, _, _ = await bob.get("/api/partner/profile/logo")
        self.assertEqual(code, 404, "Another partner's logo is never served")
        code, profile, _ = await alice.delete("/api/partner/profile/logo")
        self.assertEqual((code, profile["logo_url"]), (200, None))

    async def test_non_images_and_svg_are_refused(self):
        alice, _ = await self.approved_partner()
        for filename, data, kind in (("logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml"),
                                     ("logo.png", b"not really a png", "image/png")):
            raw, content_type = _multipart("file", filename, data, kind)
            code, _, _ = await alice.request("/api/partner/profile/logo", "PUT", raw=raw, content_type=content_type)
            self.assertEqual(code, 422, filename)
        code, _, _ = await alice.request("/api/partner/profile/logo", "PUT", raw=b"", content_type="multipart/form-data; boundary=x",
                                         csrf=False)
        self.assertIn(code, (401, 403), "Uploads need the portal CSRF header")
