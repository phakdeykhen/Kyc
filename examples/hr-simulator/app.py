"""HR system simulator: how an HR system plugs into Verix KYC, end to end.

A staff member opens their profile, presses Start KYC, completes the hosted KYC flow, and the
profile shows the result. Everything the real HR system needs is here, in one file:

  * POST /profile/{id}/kyc/start   create a KYC session on the server side (API key never reaches the browser)
  * GET  /api/profile/{id}/kyc     the profile's KYC status; also asks KYC for the result while one is pending
  * POST /webhooks/kyc             signed webhook: verify the raw body, drop duplicates, then fetch the result
  * GET  /admin                    who has finished, who is in review, who has not started

Run (credentials come from var/hr-sandbox-app.json or the KYC_* environment variables):
    PYTHONPATH=sdk/python .venv/bin/python -m uvicorn --app-dir examples/hr-simulator app:app --port 8790

The KYC server only returns people to the application's registered HTTPS return URL and cannot deliver
webhooks to a laptop, so the simulator opens KYC in a new tab and checks the result itself. The real HR
system should do both: take the webhook, and check the result when the person comes back.
"""
from __future__ import annotations

import html
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from kyc_sdk.client import KYCAPIError, KYCClient
from kyc_sdk.webhooks import WebhookVerificationError, verify_webhook

ROOT = Path(__file__).resolve().parents[2]

# HR-side KYC status, derived from the KYC outcome.
NOT_STARTED, IN_PROGRESS, IN_REVIEW, VERIFIED, REJECTED, EXPIRED, ERROR = (
    "NOT_STARTED", "IN_PROGRESS", "IN_REVIEW", "VERIFIED", "REJECTED", "EXPIRED", "ERROR")
FROM_OUTCOME = {"VERIFIED": VERIFIED, "MANUAL_REVIEW": IN_REVIEW, "REJECTED": REJECTED,
                "EXPIRED": EXPIRED, "TECHNICAL_ERROR": ERROR}
CAN_START = {NOT_STARTED, REJECTED, EXPIRED, ERROR}  # a new attempt is allowed only from these
PENDING = {IN_PROGRESS, IN_REVIEW}                    # the result can still change

SEED_STAFF = [("EMP-001", "Khen Phakdey", "IT"), ("EMP-002", "Nang Phany", "Finance"),
              ("EMP-003", "Khon Piseth", "Operations"), ("EMP-004", "Sieng Sophat", "Sales")]


def load_config() -> dict:
    path = Path(os.environ.get("HR_SIM_CONFIG", ROOT / "var" / "hr-sandbox-app.json"))
    config = json.loads(path.read_text()) if path.exists() else {}
    for key in ("KYC_BASE_URL", "KYC_API_KEY", "KYC_TENANT_ID", "KYC_APPLICATION_ID", "KYC_WORKFLOW_ID",
                "KYC_RETURN_URL", "KYC_WEBHOOK_SECRETS"):
        if os.environ.get(key):
            config[key] = os.environ[key]
    secrets = config.get("KYC_WEBHOOK_SECRETS", [])
    config["KYC_WEBHOOK_SECRETS"] = [s.strip() for s in (secrets.split(",") if isinstance(secrets, str) else secrets) if s.strip()]
    return config


class KYCGateway:
    """The three KYC calls an HR system makes. Replace with a fake in tests."""

    def __init__(self, config: dict):
        self.config = config
        self.client = KYCClient(config["KYC_BASE_URL"], api_key=config["KYC_API_KEY"],
                                organization_id=config["KYC_TENANT_ID"])

    def create(self, employee_id: str, attempt: int, locale: str = "en") -> dict:
        # Stable key per attempt: a double click or a retry after a timeout returns the same session.
        return self.client._request("POST", "/v1/verification-sessions", {
            "external_subject_id": employee_id, "reference": f"hr-profile-{employee_id}-{attempt}",
            "workflow_id": self.config["KYC_WORKFLOW_ID"], "return_url": self.config["KYC_RETURN_URL"],
            "locale": locale}, headers={"Idempotency-Key": f"hr-{employee_id}-attempt-{attempt}"})

    def status(self, session_id: str) -> dict:
        return self.client._request("GET", f"/v1/verification-sessions/{UUID(session_id)}")

    def result(self, session_id: str) -> dict:
        return self.client._request("GET", f"/v1/verification-sessions/{UUID(session_id)}/result")

    def simulate(self, session_id: str, outcome: str) -> dict:
        return self.client._request("POST", f"/v1/verification-sessions/{UUID(session_id)}/sandbox-result",
                                    {"outcome": outcome})


# ----------------------------------------------------------------------------------------------- storage

@contextmanager
def connect(path: str):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS staff (
            employee_id TEXT PRIMARY KEY, name TEXT NOT NULL, department TEXT,
            kyc_status TEXT NOT NULL DEFAULT 'NOT_STARTED', kyc_session_id TEXT UNIQUE, kyc_url TEXT,
            kyc_url_expires_at TEXT, kyc_attempt INTEGER NOT NULL DEFAULT 0, kyc_result_version INTEGER NOT NULL DEFAULT 0,
            kyc_sandbox INTEGER, kyc_name TEXT, kyc_updated_at TEXT);
        CREATE TABLE IF NOT EXISTS processed_events (event_id TEXT PRIMARY KEY, received_at TEXT);
    """)
    try:
        yield db
    finally:
        db.close()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seed(db) -> None:
    with db:
        db.executemany("INSERT OR IGNORE INTO staff (employee_id, name, department) VALUES (?, ?, ?)", SEED_STAFF)


def staff(db, employee_id: str):
    row = db.execute("SELECT * FROM staff WHERE employee_id = ?", (employee_id,)).fetchone()
    if row is None:
        raise HTTPException(404, detail="No such staff member.")
    return row


def apply_result(db, session_id: str, result: dict) -> bool:
    """Save a KYC result on the profile that owns the session. Older or repeated results never overwrite newer ones."""
    outcome, version = result.get("outcome"), result.get("result_version")
    if str(result.get("session_id")) != session_id or type(version) is not int or outcome not in FROM_OUTCOME:
        return False
    name = (result.get("identity") or {}).get("full_name")
    with db:
        changed = db.execute("""UPDATE staff SET kyc_status = ?, kyc_result_version = ?, kyc_sandbox = ?, kyc_name = ?,
                                       kyc_updated_at = ?
                                WHERE kyc_session_id = ? AND kyc_result_version < ?""",
                             (FROM_OUTCOME[outcome], version, int(bool(result.get("sandbox"))), name, now(),
                              session_id, version)).rowcount
    return bool(changed)


# ----------------------------------------------------------------------------------------------- app

def create_app(gateway: KYCGateway | None = None, config: dict | None = None, database: str | None = None) -> FastAPI:
    config = config if config is not None else load_config()
    database = database or os.environ.get("HR_SIM_DATABASE", str(ROOT / "var" / "hr-simulator.sqlite"))
    app = FastAPI(title="HR system simulator")
    app.state.gateway = gateway
    with connect(database) as db:
        seed(db)

    def kyc() -> KYCGateway:
        if app.state.gateway is None:
            app.state.gateway = KYCGateway(config)
        return app.state.gateway

    async def refresh(employee_id: str) -> None:
        """While a result is pending, ask KYC. This is the safety net for a missed or delayed webhook."""
        with connect(database) as db:
            row = staff(db, employee_id)
        if row["kyc_status"] not in PENDING or not row["kyc_session_id"]:
            return
        try:
            result = await run_in_threadpool(kyc().result, row["kyc_session_id"])
        except KYCAPIError:
            return
        with connect(database) as db:
            apply_result(db, row["kyc_session_id"], result)

    def view(row) -> dict:
        return {"employee_id": row["employee_id"], "name": row["name"], "department": row["department"],
                "kyc_status": row["kyc_status"], "kyc_name": row["kyc_name"], "kyc_updated_at": row["kyc_updated_at"],
                "sandbox": None if row["kyc_sandbox"] is None else bool(row["kyc_sandbox"]),
                "can_start": row["kyc_status"] in CAN_START,
                "can_continue": row["kyc_status"] == IN_PROGRESS and bool(row["kyc_url"])
                and (row["kyc_url_expires_at"] or "") > now()}

    @app.get("/", response_class=HTMLResponse)
    def home():
        with connect(database) as db:
            rows = db.execute("SELECT * FROM staff ORDER BY employee_id").fetchall()
        links = "".join(f'<a class="row" href="/profile/{html.escape(r["employee_id"])}"><span><b>{html.escape(r["name"])}</b>'
                        f'<small>{html.escape(r["employee_id"])} · {html.escape(r["department"] or "")}</small></span>'
                        f'{badge(r["kyc_status"])}</a>' for r in rows)
        return page("Sign in", f"""<h1>HR system simulator</h1>
            <p class="muted">Pick a staff member to act as them. In the real HR system they are already signed in.</p>
            <div class="list">{links}</div><p><a href="/admin">HR admin: KYC overview →</a></p>""")

    @app.get("/profile/{employee_id}", response_class=HTMLResponse)
    async def profile(employee_id: str):
        await refresh(employee_id)
        with connect(database) as db:
            row = view(staff(db, employee_id))
        return page(row["name"], profile_html(row, sandbox_tools=bool(config.get("sandbox_tools", True))))

    @app.get("/api/profile/{employee_id}/kyc")
    async def profile_status(employee_id: str):
        await refresh(employee_id)
        with connect(database) as db:
            return view(staff(db, employee_id))

    @app.post("/profile/{employee_id}/kyc/start")
    async def start(employee_id: str, locale: str = Form("en")):
        with connect(database) as db:
            row = staff(db, employee_id)
        current = view(row)
        if current["can_continue"]:
            return JSONResponse({"url": row["kyc_url"]})
        if not current["can_start"]:
            raise HTTPException(409, detail="KYC is already being checked for this profile.")
        attempt = row["kyc_attempt"] + 1
        try:
            created = await run_in_threadpool(kyc().create, employee_id, attempt, locale if locale in ("en", "km") else "en")
        except KYCAPIError as error:
            raise HTTPException(502, detail=f"KYC could not start a session ({error.status}).") from None
        with connect(database) as db, db:
            db.execute("""UPDATE staff SET kyc_status = ?, kyc_session_id = ?, kyc_url = ?, kyc_url_expires_at = ?,
                                 kyc_attempt = ?, kyc_result_version = 0, kyc_sandbox = ?, kyc_name = NULL, kyc_updated_at = ?
                          WHERE employee_id = ?""",
                       (IN_PROGRESS, str(created["session_id"]), created["hosted_verification_url"],
                        str(created.get("capture_expires_at") or created["expires_at"]), attempt,
                        int(bool(created.get("sandbox"))), now(), employee_id))
        # Only the short-lived hosted URL goes to the browser.
        return JSONResponse({"url": created["hosted_verification_url"]})

    @app.post("/webhooks/kyc")
    async def webhook(request: Request):
        body = await request.body()
        if len(body) > 64 * 1024:
            raise HTTPException(413)
        event = None
        for secret in config["KYC_WEBHOOK_SECRETS"]:  # several during a secret rotation
            try:
                event = verify_webhook(body, request.headers.get("KYC-Signature", ""), secret)
                break
            except (WebhookVerificationError, ValueError):
                continue
        if not isinstance(event, dict):
            raise HTTPException(401, detail="Invalid webhook signature or timestamp.")
        try:
            data = event["data"]
            event_id, session_id = str(UUID(event["id"])), str(UUID(data["session_id"]))
            ours = (event["organization_id"] == config["KYC_TENANT_ID"]
                    and data["application_id"] == config["KYC_APPLICATION_ID"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, detail="Unexpected webhook event.") from None
        if not ours:
            raise HTTPException(400, detail="Event is for another application.")
        with connect(database) as db:
            if db.execute("SELECT 1 FROM processed_events WHERE event_id = ?", (event_id,)).fetchone():
                return {"received": True, "duplicate": True}
        try:
            # The webhook only says "something changed": the authoritative result comes from the API.
            result = await run_in_threadpool(kyc().result, session_id)
        except Exception:
            raise HTTPException(503, detail="Retry delivery later.") from None  # nothing recorded, so KYC retries
        with connect(database) as db:
            apply_result(db, session_id, result)
            with db:
                db.execute("INSERT OR IGNORE INTO processed_events VALUES (?, ?)", (event_id, now()))
        return {"received": True}

    @app.get("/admin", response_class=HTMLResponse)
    async def admin():
        with connect(database) as db:
            pending = [r["employee_id"] for r in db.execute("SELECT employee_id FROM staff WHERE kyc_status IN (?, ?)", tuple(PENDING))]
        for employee_id in pending:
            await refresh(employee_id)
        with connect(database) as db:
            rows = [view(r) for r in db.execute("SELECT * FROM staff ORDER BY employee_id")]
        counts = {status: sum(r["kyc_status"] == status for r in rows) for status in
                  (VERIFIED, IN_REVIEW, IN_PROGRESS, NOT_STARTED, REJECTED, EXPIRED, ERROR)}
        stats = "".join(f'<div class="stat"><b>{n}</b><small>{LABEL[s]}</small></div>' for s, n in counts.items() if n or s in (VERIFIED, NOT_STARTED))
        body = "".join(f'<tr><td><a href="/profile/{html.escape(r["employee_id"])}">{html.escape(r["name"])}</a><small>{html.escape(r["employee_id"])}</small></td>'
                       f'<td>{badge(r["kyc_status"])}</td><td>{name_check(r)}</td><td><small>{html.escape(r["kyc_updated_at"] or "–")}</small></td></tr>'
                       for r in rows)
        return page("KYC overview", f"""<p><a href="/">← Staff</a></p><h1>KYC overview</h1>
            <div class="stats">{stats}</div>
            <table><thead><tr><th>Staff</th><th>KYC</th><th>Name on ID</th><th>Updated</th></tr></thead><tbody>{body}</tbody></table>
            <p class="muted">"In review" cases are decided by a reviewer in the Verix console (Review queue).</p>""")

    @app.post("/sandbox/{employee_id}/simulate")
    async def simulate(employee_id: str, outcome: str = Form(...)):
        if outcome not in FROM_OUTCOME:
            raise HTTPException(422, detail="Unknown outcome.")
        with connect(database) as db:
            row = staff(db, employee_id)
        if row["kyc_status"] != IN_PROGRESS or not row["kyc_sandbox"]:
            raise HTTPException(409, detail="Start KYC first; only sandbox sessions can be simulated.")
        try:
            result = await run_in_threadpool(kyc().simulate, row["kyc_session_id"], outcome)
        except KYCAPIError as error:
            raise HTTPException(502, detail=f"KYC refused the simulation ({error.status}).") from None
        with connect(database) as db:
            apply_result(db, row["kyc_session_id"], result)
        return RedirectResponse(f"/profile/{employee_id}", status_code=303)

    @app.post("/sandbox/{employee_id}/reset")
    def reset(employee_id: str):
        with connect(database) as db, db:
            staff(db, employee_id)
            db.execute("""UPDATE staff SET kyc_status = 'NOT_STARTED', kyc_session_id = NULL, kyc_url = NULL,
                          kyc_url_expires_at = NULL, kyc_result_version = 0, kyc_sandbox = NULL, kyc_name = NULL,
                          kyc_updated_at = NULL WHERE employee_id = ?""", (employee_id,))
        return RedirectResponse(f"/profile/{employee_id}", status_code=303)

    return app


# ----------------------------------------------------------------------------------------------- pages

LABEL = {NOT_STARTED: "Not started", IN_PROGRESS: "In progress", IN_REVIEW: "In review", VERIFIED: "Verified",
         REJECTED: "Not verified", EXPIRED: "Expired", ERROR: "Error"}
TONE = {VERIFIED: "ok", IN_REVIEW: "warn", IN_PROGRESS: "info", REJECTED: "bad", EXPIRED: "bad", ERROR: "bad"}
MESSAGE = {
    NOT_STARTED: ("Verify your identity", "Have your Cambodian national ID card ready. It takes about 2 minutes: "
                  "a photo of both sides of the card, a selfie and a short live face check."),
    IN_PROGRESS: ("KYC in progress", "Finish the steps in the KYC tab. This page updates by itself when you are done."),
    IN_REVIEW: ("Being checked", "A reviewer is checking your details. You don't need to do anything."),
    VERIFIED: ("Identity verified", "Your identity has been verified."),
    REJECTED: ("We could not verify you", "Please try again with a clear photo of your own ID card, in good light."),
    EXPIRED: ("Your KYC link expired", "Start again; it takes about 2 minutes."),
    ERROR: ("Something went wrong", "Please start again."),
}


def badge(status: str) -> str:
    return f'<span class="badge {TONE.get(status, "")}">{LABEL[status]}</span>'


def name_check(row: dict) -> str:
    if not row["kyc_name"]:
        return '<small class="muted">–</small>'
    same = row["kyc_name"].replace(" ", "").upper() == row["name"].replace(" ", "").upper()
    warn = "" if same else ' <span class="badge warn">differs from HR</span>'
    return f'{html.escape(row["kyc_name"])}{warn}'


def profile_html(row: dict, sandbox_tools: bool) -> str:
    status = row["kyc_status"]
    title, text = MESSAGE[status]
    employee = html.escape(row["employee_id"])
    if row["can_continue"]:
        action = '<button class="primary" id="start">Continue KYC</button>'
    elif row["can_start"]:
        action = f'<button class="primary" id="start">{"Try again" if status != NOT_STARTED else "Start KYC"}</button>'
    else:
        action = ""
    tools = ""
    if sandbox_tools and status == IN_PROGRESS and row["sandbox"]:
        buttons = "".join(f'<button name="outcome" value="{o}">{LABEL[FROM_OUTCOME[o]]}</button>'
                          for o in ("VERIFIED", "MANUAL_REVIEW", "REJECTED", "EXPIRED"))
        tools = f'<form class="sandbox" method="post" action="/sandbox/{employee}/simulate"><small>Sandbox: finish without a camera</small>{buttons}</form>'
    if sandbox_tools and status != NOT_STARTED:
        tools += f'<form class="sandbox" method="post" action="/sandbox/{employee}/reset"><button>Reset this profile</button></form>'
    verified = f'<p class="muted">Name on ID: {name_check(row)}</p>' if row["kyc_name"] else ""
    return f"""<p><a href="/">← Staff</a></p>
      <div class="card"><div class="avatar">{html.escape(row["name"][:1])}</div>
        <div><h1>{html.escape(row["name"])}</h1><p class="muted">{employee} · {html.escape(row["department"] or "")}</p></div></div>
      <div class="card kyc" id="kyc" data-status="{status}">
        <div class="head"><h2>Identity (KYC)</h2>{badge(status)}</div>
        <p><b>{title}</b><br><span class="muted">{text}</span></p>{verified}
        {action}<p class="error" id="error" hidden></p>{tools}
      </div>
      <script>
      const employee = {json.dumps(row["employee_id"])};
      const start = document.getElementById('start');
      if (start) start.onclick = async () => {{
        start.disabled = true; start.textContent = 'Opening KYC…';
        // Open the tab first (inside the click) so phone browsers don't block it, then point it at KYC.
        const tab = window.open('', '_blank');
        const response = await fetch(`/profile/${{employee}}/kyc/start`, {{method: 'POST', body: new URLSearchParams({{locale: 'en'}})}});
        const body = await response.json().catch(() => ({{}}));
        if (!response.ok) {{
          if (tab) tab.close();
          const error = document.getElementById('error'); error.hidden = false;
          error.textContent = body.detail || 'Could not start KYC. Please try again.';
          start.disabled = false; start.textContent = 'Start KYC'; return;
        }}
        if (tab) tab.location = body.url; else window.location = body.url;
        location.reload();
      }};
      // While the result is pending, check every 4 seconds; reload when it changes.
      const shown = document.getElementById('kyc').dataset.status;
      if (shown === 'IN_PROGRESS' || shown === 'IN_REVIEW') setInterval(async () => {{
        const response = await fetch(`/api/profile/${{employee}}/kyc`);
        if (response.ok && (await response.json()).kyc_status !== shown) location.reload();
      }}, 4000);
      </script>"""


def page(title: str, body: str) -> str:
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · HR simulator</title><style>
*{{box-sizing:border-box}} body{{margin:0;font:15px/1.5 system-ui,-apple-system,sans-serif;background:#f4f5f7;color:#1c1f24}}
main{{max-width:720px;margin:0 auto;padding:24px 16px 64px}} h1{{font-size:22px;margin:0}} h2{{font-size:16px;margin:0}}
a{{color:#2856d8;text-decoration:none}} small{{display:block;color:#6b7280;font-size:12px}} .muted{{color:#6b7280}}
.top{{background:#1c1f24;color:#fff;padding:12px 16px;font-weight:600}} .top span{{opacity:.6;font-weight:400}}
.card{{background:#fff;border:1px solid #e3e6ea;border-radius:12px;padding:20px;margin-top:16px;display:flex;gap:16px;align-items:center}}
.card.kyc{{display:block}} .head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}}
.avatar{{width:48px;height:48px;border-radius:50%;background:#2856d8;color:#fff;display:grid;place-items:center;font-size:20px;font-weight:600}}
.badge{{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600;background:#eef0f3;color:#4b5563}}
.badge.ok{{background:#dcf5e3;color:#116329}} .badge.warn{{background:#fff2cc;color:#7a5200}} .badge.bad{{background:#fde2e1;color:#a4161a}} .badge.info{{background:#e0e9ff;color:#2856d8}}
button{{font:inherit;border:1px solid #d0d5dc;background:#fff;border-radius:8px;padding:8px 14px;cursor:pointer}}
button.primary{{background:#2856d8;border-color:#2856d8;color:#fff;padding:12px 20px;font-weight:600;width:100%;margin-top:8px}}
button:disabled{{opacity:.6}} .error{{color:#a4161a}}
.sandbox{{margin-top:16px;padding-top:12px;border-top:1px dashed #d0d5dc;display:flex;flex-wrap:wrap;gap:8px;align-items:center}} .sandbox small{{width:100%}}
.list{{margin-top:16px;display:grid;gap:8px}} .row{{display:flex;justify-content:space-between;align-items:center;background:#fff;border:1px solid #e3e6ea;border-radius:10px;padding:12px 16px;color:inherit}}
.stats{{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}} .stat{{background:#fff;border:1px solid #e3e6ea;border-radius:10px;padding:10px 16px;min-width:110px}} .stat b{{font-size:22px}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3e6ea;border-radius:10px;overflow:hidden}}
th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid #eef0f3;vertical-align:top}} th{{font-size:12px;color:#6b7280;font-weight:600}}
</style></head><body><div class="top">HR system <span>· simulator</span></div><main>{body}</main></body></html>"""


if __name__ != "hr_simulator":  # the tests load this file as "hr_simulator" and build their own app
    app = create_app()
