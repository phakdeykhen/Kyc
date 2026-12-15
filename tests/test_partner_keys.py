"""Partner API keys: environment prefixes, show-once secrets, rotation, revocation, scopes and isolation."""

import json
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import ApiKey, Organization
from kyc.db.partner_models import Partner, PartnerApiKey, PartnerAuditLog, PartnerUser, PartnerUserRole
from kyc.partners import service
from tests.partner_helpers import PortalCase


class PartnerKeyTests(PortalCase):
    async def test_sandbox_key_is_prefixed_shown_once_and_hashed(self):
        browser, _ = await self.approved_partner()
        key, secret = await self.sandbox_key(browser, permissions=["sessions:write", "sessions:read"])
        self.assertTrue(secret.startswith("kyc_test_"))
        self.assertEqual(key["key_prefix"], secret[:14])
        self.assertEqual(key["status"], "ACTIVE")
        code, listed, _ = await browser.get("/api/partner/api-keys?environment=SANDBOX")
        self.assertEqual(code, 200, listed)
        self.assertEqual([item["id"] for item in listed["items"]], [key["id"]])
        self.assertNotIn(secret, json.dumps(listed))
        self.assertNotIn("secret", listed["items"][0])
        with Session(self.engine) as db:
            row = db.scalar(sa.select(ApiKey).where(ApiKey.key_prefix == key["key_prefix"]))
            self.assertNotEqual(row.key_sha256, secret)
            self.assertNotIn(secret, json.dumps([str(value) for value in db.execute(sa.select(ApiKey)).first()]))
            audits = db.scalars(sa.select(PartnerAuditLog)).all()
            self.assertIn("API_KEY_CREATED", {row.action for row in audits})
            self.assertNotIn(secret, json.dumps([row.event_metadata for row in audits], default=str))

    async def test_sandbox_key_authenticates_only_in_its_environment(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser)
        api = self.browser()
        code, payload, _ = await api.get("/v1/document-types", headers={"X-API-Key": secret, "X-Organization-ID": org})
        self.assertEqual(code, 200, payload)
        # The key is unknown to any other organization.
        code, _, _ = await api.get("/v1/document-types", headers={"X-API-Key": secret, "X-Organization-ID": str(self.org)})
        self.assertEqual(code, 401)
        # A live-prefixed key cannot authenticate inside a sandbox organization.
        with Session(self.engine) as db, db.begin():
            from kyc.services import tenancy
            _, live_secret = tenancy.create_key(db, UUID(org), "forged", ["sessions:read"], "test", UUID(int=1),
                                                prefix="kyc_live_")
        code, refused, _ = await api.get("/v1/document-types", headers={"X-API-Key": live_secret, "X-Organization-ID": org})
        self.assertEqual(code, 401, refused)

    async def test_production_keys_wait_for_go_live(self):
        browser, _ = await self.approved_partner()
        code, refused, _ = await browser.post("/api/partner/api-keys", {"environment": "PRODUCTION", "name": "Live"})
        self.assertEqual(code, 409, refused)
        code, listed, _ = await browser.get("/api/partner/api-keys?environment=PRODUCTION")
        self.assertEqual((code, listed["items"]), (200, []))

    async def test_pending_partner_cannot_create_keys(self):
        browser, _ = await self.register()
        code, _, _ = await browser.post("/api/partner/api-keys", {"environment": "SANDBOX", "name": "Too early"})
        self.assertIn(code, (403, 409))

    async def test_validation(self):
        browser, _ = await self.approved_partner()
        for body in ({"permissions": ["keys:manage"]}, {"permissions": []}, {"rate_limit_per_minute": 100_000},
                     {"allowed_cidrs": ["not-a-network"]}, {"expires_in_days": 0}, {"name": "   "}):
            code, payload, _ = await browser.post("/api/partner/api-keys", {"environment": "SANDBOX", "name": "k"} | body)
            self.assertEqual(code, 422, (body, payload))
        code, scopes, _ = await browser.get("/api/partner/api-keys/scopes")
        self.assertEqual(code, 200)
        self.assertNotIn("keys:manage", {item["scope"] for item in scopes["scopes"]})

    async def test_ip_restriction_is_enforced(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        _, secret = await self.sandbox_key(browser, allowed_cidrs=["203.0.113.0/24"])
        code, _, _ = await self.browser().get("/v1/document-types", headers={"X-API-Key": secret, "X-Organization-ID": org})
        self.assertEqual(code, 403)
        _, local = await self.sandbox_key(browser, allowed_cidrs=["127.0.0.1/32"])
        code, _, _ = await self.browser().get("/v1/document-types", headers={"X-API-Key": local, "X-Organization-ID": org})
        self.assertEqual(code, 200)

    async def test_company_allow_list_bounds_new_keys(self):
        browser, _ = await self.approved_partner()
        code, payload, _ = await browser.put("/api/partner/settings/security",
                                             {"require_two_factor": False, "ip_allowlist": ["10.0.0.0/8"], "session_hours": 12})
        self.assertEqual(code, 200, payload)
        code, _, _ = await browser.post("/api/partner/api-keys", {"environment": "SANDBOX", "name": "k",
                                                                  "allowed_cidrs": ["203.0.113.0/24"]})
        self.assertEqual(code, 422)
        key, _ = await self.sandbox_key(browser)
        self.assertEqual(key["allowed_cidrs"], ["10.0.0.0/8"])

    async def test_rotate_with_and_without_grace(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        key, old_secret = await self.sandbox_key(browser, permissions=["sessions:read"])
        code, rotated, _ = await browser.post(f"/api/partner/api-keys/{key['id']}/rotate", {"grace_hours": 24})
        self.assertEqual(code, 201, rotated)
        self.assertTrue(rotated["secret"].startswith("kyc_test_"))
        self.assertEqual(rotated["key"]["rotated_from_id"], key["id"])
        self.assertEqual(rotated["key"]["permissions"], ["sessions:read"])
        self.assertIsNotNone(rotated["previous"]["expires_at"])
        headers = {"X-Organization-ID": org}
        for secret in (old_secret, rotated["secret"]):
            code, _, _ = await self.browser().get("/v1/document-types", headers=headers | {"X-API-Key": secret})
            self.assertEqual(code, 200)
        code, again, _ = await browser.post(f"/api/partner/api-keys/{rotated['key']['id']}/rotate", {"grace_hours": 0})
        self.assertEqual(code, 201, again)
        code, _, _ = await self.browser().get("/v1/document-types", headers=headers | {"X-API-Key": rotated["secret"]})
        self.assertEqual(code, 401)
        with Session(self.engine) as db:
            actions = [row.action for row in db.scalars(sa.select(PartnerAuditLog))]
        self.assertEqual(actions.count("API_KEY_ROTATED"), 2)

    async def test_revoke_stops_the_key_and_is_idempotent(self):
        browser, _ = await self.approved_partner()
        org = await self.environment_org(browser)
        key, secret = await self.sandbox_key(browser)
        for _ in range(2):
            code, revoked, _ = await browser.delete(f"/api/partner/api-keys/{key['id']}")
            self.assertEqual((code, revoked["key"]["status"]), (200, "REVOKED"))
        code, _, _ = await self.browser().get("/v1/document-types", headers={"X-API-Key": secret, "X-Organization-ID": org})
        self.assertEqual(code, 401)
        code, _, _ = await browser.post(f"/api/partner/api-keys/{key['id']}/rotate", {})
        self.assertEqual(code, 409)
        with Session(self.engine) as db:
            self.assertEqual(sum(row.action == "API_KEY_REVOKED" for row in db.scalars(sa.select(PartnerAuditLog))), 1)

    async def test_other_partners_keys_are_invisible(self):
        first, _ = await self.approved_partner()
        second, _ = await self.approved_partner()
        key, _ = await self.sandbox_key(first)
        code, listed, _ = await second.get("/api/partner/api-keys?environment=SANDBOX")
        self.assertEqual((code, listed["items"]), (200, []))
        for call in (second.delete(f"/api/partner/api-keys/{key['id']}"),
                     second.post(f"/api/partner/api-keys/{key['id']}/rotate", {})):
            code, _, _ = await call
            self.assertEqual(code, 404)

    async def test_roles_limit_key_management(self):
        browser, body = await self.approved_partner()
        with Session(self.engine) as db, db.begin():
            owner = db.scalar(sa.select(PartnerUser).where(PartnerUser.email == body["owner_email"]))
            role = db.scalar(sa.select(PartnerUserRole).where(PartnerUserRole.user_id == owner.id))
            role.role_code = "VIEWER"
        code, _, _ = await browser.get("/api/partner/api-keys?environment=SANDBOX")
        self.assertEqual(code, 200)
        code, _, _ = await browser.post("/api/partner/api-keys", {"environment": "SANDBOX", "name": "k"})
        self.assertEqual(code, 403)

    async def test_live_key_rules_after_production_is_provisioned(self):
        browser, body = await self.approved_partner()
        with Session(self.engine) as db, db.begin():
            from kyc.partners.context import set_platform
            set_platform(db)
            partner = db.scalar(sa.select(Partner).where(Partner.company_email == body["company_email"]))
            service.provision_environment(db, partner, "PRODUCTION", self.settings, ["OCR"], "PLATFORM_ADMIN", "test", None)
            partner.production_status = "APPROVED"
        org = await self.environment_org(browser, "PRODUCTION")
        code, created, _ = await browser.post("/api/partner/api-keys", {"environment": "PRODUCTION", "name": "Live"})
        self.assertEqual(code, 201, created)
        self.assertTrue(created["secret"].startswith("kyc_live_"))
        api = self.browser()
        code, _, _ = await api.get("/v1/document-types", headers={"X-API-Key": created["secret"], "X-Organization-ID": org})
        self.assertEqual(code, 200)
        _, test_secret = await self.sandbox_key(browser)
        code, _, _ = await api.get("/v1/document-types", headers={"X-API-Key": test_secret, "X-Organization-ID": org})
        self.assertEqual(code, 401)
        with Session(self.engine) as db:
            self.assertEqual(db.get(Organization, UUID(org)).environment, "PRODUCTION")
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(PartnerApiKey)), 2)


class PartnerDocumentationTests(PortalCase):
    async def test_documentation_lists_only_real_partner_endpoints_with_samples(self):
        browser, _ = await self.register()
        code, docs, _ = await browser.get("/api/partner/documentation")
        self.assertEqual(code, 200, docs)
        paths = {(item["method"], item["path"]) for item in docs["endpoints"]}
        self.assertIn(("POST", "/v1/kyc/sessions"), paths)
        self.assertIn(("POST", "/v1/kyc/{session_id}/verify"), paths)
        # Platform administration and reviewer routes are not partner endpoints.
        self.assertFalse(any(path.startswith(("/v1/api-keys", "/v1/review", "/v1/organization", "/api/")) for _, path in paths))
        spec_paths = self.app.openapi()["paths"]
        for method, path in paths:
            self.assertIn(method.lower(), spec_paths[path])
        create = next(item for item in docs["endpoints"] if item["path"] == "/v1/kyc/sessions")
        self.assertEqual(create["scopes"], ["sessions:write"])
        self.assertEqual(set(create["samples"]), {"curl", "javascript", "node", "python", "php"})
        self.assertIn("X-API-Key", create["samples"]["curl"])
        upload = next(item for item in docs["endpoints"] if item["path"] == "/v1/kyc/{session_id}/documents/front")
        self.assertIn("Bearer", upload["samples"]["javascript"])
        self.assertNotIn("X-API-Key", upload["samples"]["javascript"])
        self.assertEqual(docs["webhooks"]["signature_header"], "KYC-Signature")
        code, _, _ = await self.browser().get("/api/partner/documentation")
        self.assertEqual(code, 401)
