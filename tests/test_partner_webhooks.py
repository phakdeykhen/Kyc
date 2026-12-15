"""Partner webhooks: per-environment endpoints over the signed outbox, tests, delivery log, retry and isolation."""

import json
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import WebhookEndpoint
from kyc.db.partner_models import PartnerAuditLog, PartnerWebhookDelivery, PartnerWebhookEvent
from kyc.webhooks.delivery import SendResult
from kyc.webhooks.signing import verify
from tests.partner_helpers import PortalCase

URL = "https://1.1.1.1/kyc/webhooks"  # a public IP literal: no DNS lookup in tests


class Sender:
    def __init__(self, *results):
        self.results, self.sent = list(results), []

    def send(self, url, body, headers):
        self.sent.append((url, body, headers))
        return self.results.pop(0) if self.results else SendResult(200, None)


class PartnerWebhookTests(PortalCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sender = Sender()
        self.app.state.webhook_dispatcher.sender = self.sender

    async def create(self, browser, **overrides):
        body = {"environment": "SANDBOX", "name": "Backend", "url": URL, "event_types": ["kyc.verified", "kyc.rejected"]} | overrides
        code, created, _ = await browser.post("/api/partner/webhooks", body)
        self.assertEqual(code, 201, created)
        return created

    async def test_create_list_update_delete_with_show_once_secret(self):
        browser, _ = await self.approved_partner()
        created = await self.create(browser)
        secret = created["signing_secret"]
        self.assertTrue(secret.startswith("whsec_"))
        code, listed, _ = await browser.get("/api/partner/webhooks?environment=SANDBOX")
        self.assertEqual([item["id"] for item in listed["items"]], [created["webhook"]["id"]])
        self.assertNotIn(secret, json.dumps(listed))
        with Session(self.engine) as db:
            org = await self.environment_org(browser)
            endpoint = db.scalar(sa.select(WebhookEndpoint).where(WebhookEndpoint.organization_id == UUID(org)))
            self.assertIsNotNone(endpoint)
            self.assertEqual(sorted(db.scalars(sa.select(PartnerWebhookEvent.event_type).where(
                PartnerWebhookEvent.partner_webhook_id == UUID(created["webhook"]["id"])))), ["kyc.rejected", "kyc.verified"])
        code, updated, _ = await browser.patch(f"/api/partner/webhooks/{created['webhook']['id']}",
                                               {"name": "Main", "event_types": ["kyc.expired"]})
        self.assertEqual((code, updated["name"], updated["event_types"]), (200, "Main", ["kyc.expired"]))
        code, deleted, _ = await browser.delete(f"/api/partner/webhooks/{created['webhook']['id']}")
        self.assertEqual((code, deleted["active"]), (200, False))
        code, listed, _ = await browser.get("/api/partner/webhooks?environment=SANDBOX")
        self.assertEqual(listed["items"], [])
        with Session(self.engine) as db:
            actions = {row.action for row in db.scalars(sa.select(PartnerAuditLog).where(
                PartnerAuditLog.environment == "SANDBOX", PartnerAuditLog.target_id == created["webhook"]["id"]))}
        self.assertTrue({"WEBHOOK_CREATED", "WEBHOOK_UPDATED", "WEBHOOK_DELETED"} <= actions)

    async def test_validation_and_production_rules(self):
        browser, _ = await self.approved_partner()
        for bad in ({"event_types": ["not.an.event"]}, {"url": "ftp://x"}, {"url": "https://127.0.0.1/hook"}, {"event_types": []}):
            code, _, _ = await browser.post("/api/partner/webhooks", {"environment": "SANDBOX", "name": "x", "url": URL,
                                                                      "event_types": ["kyc.verified"]} | bad)
            self.assertEqual(code, 422, bad)
        code, _, _ = await browser.post("/api/partner/webhooks", {"environment": "PRODUCTION", "name": "x", "url": URL,
                                                                  "event_types": ["kyc.verified"]})
        self.assertEqual(code, 409)  # production does not exist before Go Live

    async def test_signed_test_delivery_log_attempts_and_retry(self):
        browser, _ = await self.approved_partner()
        created = await self.create(browser)
        hook = created["webhook"]["id"]
        self.sender.results = [SendResult(500, "HTTP_500")]
        code, test, _ = await browser.post(f"/api/partner/webhooks/{hook}/test")
        self.assertEqual((code, test["kind"], test["event_type"]), (202, "TEST", "webhook.test"))
        org = UUID(await self.environment_org(browser))
        self.app.state.webhook_dispatcher.deliver_due(org)
        url, body, headers = self.sender.sent[0]
        self.assertEqual(url, URL)
        self.assertTrue(verify(created["signing_secret"], body, headers["KYC-Signature"]))
        code, log, _ = await browser.get(f"/api/partner/webhooks/{hook}/deliveries")
        self.assertEqual(code, 200, log)
        delivery = log["items"][0]
        self.assertEqual((delivery["kind"], delivery["attempts"], delivery["last_status_code"]), ("TEST", 1, 500))
        self.assertNotIn("payload", delivery)
        code, attempts, _ = await browser.get(f"/api/partner/webhooks/{hook}/deliveries/{delivery['id']}/attempts")
        self.assertEqual((code, attempts["items"][0]["status_code"]), (200, 500))
        code, _, _ = await browser.post(f"/api/partner/webhooks/{hook}/deliveries/{delivery['id']}/retry")
        self.assertEqual(code, 409)  # still queued for its automatic retry
        code, rotated, _ = await browser.post(f"/api/partner/webhooks/{hook}/rotate-secret", {"overlap_hours": 0})
        self.assertEqual(code, 201, rotated)
        self.assertNotEqual(rotated["signing_secret"], created["signing_secret"])
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(PartnerWebhookDelivery.kind).where(
                PartnerWebhookDelivery.partner_webhook_id == UUID(hook))), "TEST")

    async def test_other_partners_and_viewers(self):
        first, _ = await self.approved_partner()
        second, _ = await self.approved_partner()
        created = await self.create(first)
        hook = created["webhook"]["id"]
        for call in (second.patch(f"/api/partner/webhooks/{hook}", {"name": "x"}), second.delete(f"/api/partner/webhooks/{hook}"),
                     second.post(f"/api/partner/webhooks/{hook}/test"), second.get(f"/api/partner/webhooks/{hook}/deliveries")):
            code, _, _ = await call
            self.assertEqual(code, 404)
        code, listed, _ = await second.get("/api/partner/webhooks")
        self.assertEqual(listed["items"], [])
