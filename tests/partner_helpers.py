"""Shared setup for partner portal tests: an app, a cookie-keeping client and a superadmin."""

import base64
import os
import unittest
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from kyc.db.models import Base, Organization
from kyc.db.partner_models import PlatformAdmin
from kyc.db.session import build_engine
from kyc.main import create_app
from kyc.partners.security import hash_password
from tests.helpers import call
from tests.test_api import configuration

FAST_SCRYPT = 2 ** 10
PASSWORD = "Correct-Horse-42!"
ADMIN_PASSWORD = "Admin-Battery-Staple-9"


def registration(**overrides) -> dict:
    suffix = uuid4().hex[:8]
    body = {"company_name": f"Example Fintech {suffix}", "registration_number": f"REG-{suffix}", "country": "KH",
            "business_type": "FINTECH", "website": "https://fintech.example", "company_email": f"ops-{suffix}@fintech.example",
            "contact_name": "Dara Example", "contact_phone": "+855 12 345 678", "business_address": "1 Example Street, Phnom Penh",
            "use_case": "Onboard wallet customers with document and face verification.", "estimated_monthly_volume": 5000,
            "requested_services": ["OCR", "MRZ", "FACE_MATCH", "LIVENESS"], "accept_terms": True,
            "owner_name": "Dara Example", "owner_email": f"owner-{suffix}@fintech.example", "password": PASSWORD}
    return body | overrides


class Browser:
    """Keeps the portal cookie like a browser and adds the CSRF header to mutations."""

    def __init__(self, app):
        self.app = app
        self.cookies: dict[str, str] = {}

    async def request(self, path, method="GET", body=None, headers=None, csrf=True, **extra):
        sent = dict(headers or {})
        if self.cookies:
            sent["cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        if csrf and method not in ("GET", "HEAD"):
            sent.setdefault("X-Portal-Request", "1")
        code, payload, response_headers = await call(self.app, path, method, body, sent, **extra)
        cookie = response_headers.get("set-cookie")
        if cookie:
            name, _, rest = cookie.partition("=")
            value = rest.split(";")[0].strip('"')
            if value and "Max-Age=0" not in cookie and "expires=Thu, 01 Jan 1970" not in cookie:
                self.cookies[name] = value
            else:
                self.cookies.pop(name, None)
        return code, payload, response_headers

    get = lambda self, path, **kw: self.request(path, "GET", **kw)  # noqa: E731
    post = lambda self, path, body=None, **kw: self.request(path, "POST", body if body is not None else {}, **kw)  # noqa: E731
    put = lambda self, path, body=None, **kw: self.request(path, "PUT", body if body is not None else {}, **kw)  # noqa: E731
    patch = lambda self, path, body=None, **kw: self.request(path, "PATCH", body if body is not None else {}, **kw)  # noqa: E731
    delete = lambda self, path, **kw: self.request(path, "DELETE", **kw)  # noqa: E731


class PortalCase(unittest.IsolatedAsyncioTestCase):
    extra_settings: dict = {}

    async def asyncSetUp(self):
        self.org = uuid4()
        key = base64.b64encode(os.urandom(32)).decode()
        self.settings = configuration(self.org, portal_password_scrypt_n=FAST_SCRYPT,
                                      pii_encryption_keys=f"v1:{key}", pii_hmac_key=base64.b64encode(os.urandom(32)).decode(),
                                      **self.extra_settings)
        live_app, live_owner = os.environ.get("PORTAL_TEST_APP_URL"), os.environ.get("PORTAL_TEST_OWNER_URL")
        if live_app and live_owner:
            # Live PostgreSQL: the app runs as the restricted role (RLS enforced) on a migrated
            # database; the test reads and seeds through the owner connection.
            import sqlalchemy as sa
            self.engine = sa.create_engine(live_owner)
            app_engine = sa.create_engine(live_app)
        else:
            self.engine = app_engine = build_engine(self.settings)
            Base.metadata.create_all(self.engine)
        from kyc.db.partner_models import PartnerPermission, PartnerRole
        from kyc.partners.roles import PERMISSIONS, ROLES
        with Session(self.engine) as db, db.begin():
            db.add(Organization(id=self.org, name="Directly provisioned tenant"))
            if not live_app:
                db.add_all([PartnerPermission(code=code, description=text) for code, text in PERMISSIONS.items()])
                db.add_all([PartnerRole(code=code, name=name, description=text, permissions=sorted(granted))
                            for code, (name, text, granted) in ROLES.items()])
            self.admin_email = f"admin-{uuid4().hex[:6]}@platform.example"
            db.add(PlatformAdmin(email=self.admin_email, full_name="Platform Admin",
                                 password_hash=hash_password(ADMIN_PASSWORD, FAST_SCRYPT)))
        self.app = create_app(self.settings, app_engine)
        self.app_engine = app_engine
        self.lifespan = self.app.router.lifespan_context(self.app)
        await self.lifespan.__aenter__()

    async def asyncTearDown(self):
        await self.lifespan.__aexit__(None, None, None)
        self.engine.dispose()
        self.app_engine.dispose()

    def browser(self) -> Browser:
        return Browser(self.app)

    async def admin(self) -> Browser:
        browser = self.browser()
        code, body, _ = await browser.post("/api/admin/auth/login", {"email": self.admin_email, "password": ADMIN_PASSWORD})
        self.assertEqual(code, 200, body)
        return browser

    async def register(self, **overrides) -> tuple[Browser, dict]:
        browser = self.browser()
        body = registration(**overrides)
        code, payload, _ = await browser.post("/api/partner/register", body)
        self.assertEqual(code, 201, payload)
        return browser, body

    async def approved_partner(self, **overrides) -> tuple[Browser, dict]:
        browser, body = await self.register(**overrides)
        admin = await self.admin()
        code, apps, _ = await admin.get("/api/admin/applications?status=PENDING")
        self.assertEqual(code, 200, apps)
        application = next(item for item in apps["items"] if item["partner"]["company_email"] == body["company_email"])
        code, decided, _ = await admin.post(f"/api/admin/applications/{application['id']}/approve", {"note": "Checked registry."})
        self.assertEqual(code, 200, decided)
        return browser, body

    async def environment_org(self, browser: Browser, environment: str = "SANDBOX") -> str:
        code, me, _ = await browser.get("/api/partner/auth/me")
        self.assertEqual(code, 200, me)
        return str(me["environments"][environment]["organization_id"])

    async def audit_actions(self, browser: Browser) -> list[str]:
        """This partner's audit actions (tests can share one live database)."""
        import sqlalchemy as sa
        from kyc.db.partner_models import PartnerAuditLog
        code, me, _ = await browser.get("/api/partner/auth/me")
        with Session(self.engine) as db:
            return list(db.scalars(sa.select(PartnerAuditLog.action).where(PartnerAuditLog.partner_id == UUID(me["partner"]["id"]))))

    async def sandbox_key(self, browser: Browser, **overrides) -> tuple[dict, str]:
        body = {"environment": "SANDBOX", "name": "Backend server"} | overrides
        code, created, _ = await browser.post("/api/partner/api-keys", body)
        self.assertEqual(code, 201, created)
        return created["key"], created["secret"]
