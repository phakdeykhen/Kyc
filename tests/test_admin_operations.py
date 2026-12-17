"""Superadmin operations: price list, incidents, partner announcements, email templates, alerts and the outage monitor."""

from datetime import datetime, timedelta, timezone
import random
import string
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from kyc.db.partner_models import PartnerApiLog
from tests.partner_helpers import PortalCase

BASE = "/api/admin/console"


class AdminOperationsTests(PortalCase):
    async def test_price_list_monthly_and_yearly(self):
        # A currency of its own, so a database shared between runs holds no clashing price.
        currency = "X" + "".join(random.choice(string.ascii_uppercase) for _ in range(2))
        admin = await self.admin()
        code, month, _ = await admin.post(f"{BASE}/prices", {"plan": "MONTHLY", "interval": "MONTH", "amount_cents": 10_000,
                                                             "included_verifications": 1_000, "overage_cents": 15, "currency": currency})
        self.assertEqual(code, 201, month)
        code, year, _ = await admin.post(f"{BASE}/prices", {"plan": "MONTHLY", "interval": "YEAR", "amount_cents": 100_000,
                                                            "included_verifications": 12_000, "overage_cents": 15, "currency": currency})
        self.assertEqual(code, 201, year)
        code, clash, _ = await admin.post(f"{BASE}/prices", {"plan": "MONTHLY", "interval": "YEAR", "amount_cents": 1, "currency": currency})
        self.assertEqual(code, 409, clash)
        code, bad, _ = await admin.post(f"{BASE}/prices", {"plan": "MONTHLY", "interval": "WEEK", "amount_cents": 1})
        self.assertEqual(code, 422, bad)
        code, listed, _ = await admin.get(f"{BASE}/prices")
        yearly = next(item for item in listed["items"] if item["interval"] == "YEAR" and item["currency"] == currency)
        self.assertEqual((yearly["per_month_cents"], yearly["yearly_saving"]), (8333, round(1 - 100_000 / 120_000, 4)))
        code, changed, _ = await admin.put(f"{BASE}/prices/{year['id']}", {"plan": "MONTHLY", "interval": "YEAR",
                                                                          "amount_cents": 96_000, "active": False,
                                                                          "currency": currency})
        self.assertEqual(code, 200, changed)
        code, listed, _ = await admin.get(f"{BASE}/prices?interval=YEAR")
        self.assertEqual([(item["amount_cents"], item["status"]) for item in listed["items"] if item["currency"] == currency],
                         [(96_000, "INACTIVE")])
        code, audit, _ = await admin.get(f"{BASE}/audit")
        self.assertTrue({"PRICE_CREATED", "PRICE_UPDATED"} <= {item["action"] for item in audit["items"]})

    async def test_incident_lifecycle_needs_a_resolution_and_stays_internal(self):
        browser, body = await self.approved_partner()
        partner_id = (await browser.get("/api/partner/auth/me"))[1]["partner"]["id"]
        admin = await self.admin()
        code, opened, _ = await admin.post(f"{BASE}/incidents", {"title": "Credential stuffing", "severity": "HIGH",
                                                                 "description": "Many failed sign-ins from one network.",
                                                                 "partner_id": partner_id})
        self.assertEqual(code, 201, opened)
        code, alerts, _ = await admin.get(f"{BASE}/alerts")
        self.assertIn(f"incident:{opened['id']}", [item["id"] for item in alerts["items"]])
        code, refused, _ = await admin.put(f"{BASE}/incidents/{opened['id']}", {"status": "RESOLVED", "severity": "HIGH"})
        self.assertEqual(code, 422, refused)
        code, done, _ = await admin.put(f"{BASE}/incidents/{opened['id']}", {"status": "RESOLVED", "severity": "HIGH",
                                                                             "resolution": "Network blocked; passwords reset."})
        self.assertEqual(code, 200, done)
        code, listed, _ = await admin.get(f"{BASE}/incidents?view=RESOLVED")
        row = listed["items"][0]
        self.assertEqual((row["status"], row["partner"]["company_name"]), ("RESOLVED", body["company_name"]))
        self.assertIsNotNone(row["resolved_at"])
        code, open_now, _ = await admin.get(f"{BASE}/incidents")
        self.assertEqual(open_now["items"], [])
        self.assertNotIn("INCIDENT_OPENED", await self.audit_actions(browser))  # never in the partner's own log

    async def test_announcements_reach_the_right_partners_only(self):
        first, _ = await self.approved_partner()
        second, _ = await self.approved_partner()
        first_id = (await first.get("/api/partner/auth/me"))[1]["partner"]["id"]
        admin = await self.admin()
        code, broadcast, _ = await admin.post(f"{BASE}/announcements", {"kind": "MAINTENANCE", "severity": "WARNING",
                                                                         "title": "Maintenance on Sunday",
                                                                         "body": "The API is read-only 02:00–03:00 UTC.",
                                                                         "expires_in_days": 7})
        self.assertEqual(code, 201, broadcast)
        code, direct, _ = await admin.post(f"{BASE}/announcements", {"partner_id": first_id, "title": "Your invoice is ready",
                                                                      "body": "See Usage & billing.", "kind": "BILLING"})
        self.assertEqual(code, 201, direct)
        code, seen, _ = await first.get("/api/partner/announcements")
        self.assertEqual({item["title"] for item in seen["items"]}, {"Maintenance on Sunday", "Your invoice is ready"})
        code, seen, _ = await second.get("/api/partner/announcements")
        self.assertEqual([item["title"] for item in seen["items"]], ["Maintenance on Sunday"])
        self.assertIn("ANNOUNCEMENT_SENT", await self.audit_actions(first))
        code, _, _ = await admin.post(f"{BASE}/announcements/{broadcast['id']}/withdraw")
        self.assertEqual(code, 200)
        code, seen, _ = await second.get("/api/partner/announcements")
        self.assertEqual(seen["items"], [])
        code, listed, _ = await admin.get(f"{BASE}/announcements?view=ALL")
        self.assertEqual({item["state"] for item in listed["items"]}, {"ACTIVE", "WITHDRAWN"})
        code, _, _ = await self.browser().get("/api/partner/announcements")
        self.assertEqual(code, 401)
        code, _, _ = await first.post(f"{BASE}/announcements", {"title": "Spoof", "body": "Not allowed."})
        self.assertIn(code, (401, 403))

    async def test_email_templates_edit_preview_and_reset(self):
        admin = await self.admin()
        code, listed, _ = await admin.get(f"{BASE}/email-templates")
        self.assertEqual(code, 200, listed)
        approved = next(item for item in listed["items"] if item["key"] == "GO_LIVE_APPROVED")
        self.assertEqual(approved["status"], "DEFAULT")
        self.assertNotIn("{{", approved["preview_subject"])
        code, bad, _ = await admin.put(f"{BASE}/email-templates/GO_LIVE_APPROVED", {"subject": "Hi {{password}}", "body": "Body text"})
        self.assertEqual(code, 422, bad)
        code, bad, _ = await admin.put(f"{BASE}/email-templates/GO_LIVE_APPROVED", {"subject": "Two\nlines", "body": "Body text"})
        self.assertEqual(code, 422, bad)
        code, saved, _ = await admin.put(f"{BASE}/email-templates/GO_LIVE_APPROVED",
                                         {"subject": "Welcome live, {{company_name}}", "body": "Hi {{contact_name}}, you are live."})
        self.assertEqual(code, 200, saved)
        code, listed, _ = await admin.get(f"{BASE}/email-templates")
        approved = next(item for item in listed["items"] if item["key"] == "GO_LIVE_APPROVED")
        self.assertEqual((approved["status"], approved["preview_subject"]), ("CUSTOMIZED", "Welcome live, Angkor Pay"))
        code, _, _ = await admin.post(f"{BASE}/email-templates/GO_LIVE_APPROVED/reset")
        self.assertEqual(code, 200)
        code, listed, _ = await admin.get(f"{BASE}/email-templates")
        self.assertEqual(next(item for item in listed["items"] if item["key"] == "GO_LIVE_APPROVED")["status"], "DEFAULT")
        code, _, _ = await admin.put(f"{BASE}/email-templates/NOPE", {"subject": "Hello", "body": "Hello"})
        self.assertEqual(code, 404)

    async def test_outage_monitor_and_alerts_flag_server_errors(self):
        browser, _ = await self.approved_partner()
        partner_id = UUID((await browser.get("/api/partner/auth/me"))[1]["partner"]["id"])
        now = datetime.now(timezone.utc)
        # Hours other tests do not touch: 3 h ago 10 of 30 requests failed (an outage), 6 h ago all succeeded.
        # Plus a burst of failures now, so the last-hour alert fires even next to other tests' traffic.
        with Session(self.engine) as db, db.begin():
            for index in range(30):
                db.add(PartnerApiLog(partner_id=partner_id, environment="SANDBOX", request_id=uuid4(), method="POST",
                                     endpoint="/v1/kyc/sessions", status_code=500 if index < 10 else 201,
                                     response_time_ms=120, created_at=now - timedelta(hours=3)))
                db.add(PartnerApiLog(partner_id=partner_id, environment="SANDBOX", request_id=uuid4(), method="GET",
                                     endpoint="/v1/kyc/sessions", status_code=200, response_time_ms=80,
                                     created_at=now - timedelta(hours=6)))
            for _ in range(200):
                db.add(PartnerApiLog(partner_id=partner_id, environment="SANDBOX", request_id=uuid4(), method="POST",
                                     endpoint="/v1/kyc/sessions", status_code=503, response_time_ms=90,
                                     created_at=now - timedelta(minutes=2)))
        admin = await self.admin()
        code, outages, _ = await admin.get(f"{BASE}/outages?hours=24")
        self.assertEqual(code, 200, outages)
        # Postgres answers in its session time zone: compare instants, not text.
        by_hour = {datetime.fromisoformat(item["hour"]).astimezone(timezone.utc).replace(tzinfo=None): item["level"]
                   for item in outages["items"]}
        hour = lambda value: value.replace(minute=0, second=0, microsecond=0, tzinfo=None)  # noqa: E731
        self.assertEqual(by_hour[hour(now - timedelta(hours=3))], "OUTAGE")
        self.assertEqual(by_hour[hour(now - timedelta(hours=6))], "OK")
        code, problems, _ = await admin.get(f"{BASE}/outages?hours=24&view=PROBLEMS")
        self.assertNotIn("OK", [item["level"] for item in problems["items"]])
        code, alerts, _ = await admin.get(f"{BASE}/alerts")
        api = next(item for item in alerts["items"] if item["id"] == "api:errors")
        self.assertEqual(api["level"], "CRITICAL")
