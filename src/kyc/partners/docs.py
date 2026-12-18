"""Developer documentation built from the running application's own OpenAPI schema.

Only routes that exist in this deployment and that a partner key can call are listed:
the scope each route accepts is read from its dependencies, never written by hand, so the
documentation cannot drift from the code. Samples are generated from the same schema.
"""

import json
import re

from fastapi import FastAPI
from fastapi.routing import APIRoute

from kyc.partners.keys import PARTNER_SCOPES
from kyc.tenancy.keys import CLIENT_SCOPE
from kyc.webhooks.dispatcher import BACKOFF_SECONDS
from kyc.webhooks.events import EVENT_TYPES, TEST_EVENT
from kyc.webhooks.signing import DEFAULT_TOLERANCE_SECONDS, SIGNATURE_HEADER

# Partner-facing API areas. Platform administration, reviewer and application-integration routes stay out.
DOCUMENTED_PREFIXES = ("/v1/kyc/", "/v1/document-types", "/v1/countries", "/v1/webhooks", "/v1/face-recognition/sessions",
                       "/v1/face-recognition/history", "/v1/face-recognition/partner-capabilities")
GROUPS = (("Face recognition", r"^/v1/face-recognition/"),
          ("Sessions", r"^/v1/kyc/(sessions|\{session_id\})$|/client-token$|/consent$"),
          ("Documents", r"/documents"), ("Selfie and face match", r"/selfie$"), ("Liveness", r"/liveness"),
          ("NFC chip", r"/nfc"), ("Decision and results", r"/verify$|/result$|/government-verification$"),
          ("Data rights", r"/erase$"), ("Reference data", r"document-types|countries"), ("Webhooks", r"^/v1/webhooks"))
LANGUAGES = ("curl", "javascript", "node", "python", "php")


def route_scopes(route: APIRoute) -> set[str]:
    """Scopes accepted by the route's `require(...)` dependency (empty when any credential works)."""
    found: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dependency = stack.pop()
        closure = getattr(dependency.call, "__closure__", None) or ()
        names = getattr(getattr(dependency.call, "__code__", None), "co_freevars", ())
        for name, cell in zip(names, closure):
            if name == "accepted":
                found |= set(cell.cell_contents)
        stack.extend(dependency.dependencies)
    return found


def _group(path: str) -> str:
    for name, pattern in GROUPS:
        if re.search(pattern, path):
            return name
    return "Other"


def _resolve(spec: dict, schema: dict | None) -> dict:
    while schema and "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    return schema or {}


def _is_file(schema: dict) -> bool:
    return schema.get("format") == "binary" or "contentMediaType" in schema


def example_for(spec: dict, schema: dict | None, name: str = "", depth: int = 0):
    """A small, valid-looking example value; only required properties for objects."""
    schema = _resolve(spec, schema)
    if depth > 4:
        return None
    if "example" in schema:
        return schema["example"]
    if schema.get("examples"):
        return schema["examples"][0]
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    for combined in ("anyOf", "oneOf", "allOf"):
        if combined in schema:
            options = [item for item in schema[combined] if _resolve(spec, item).get("type") != "null"]
            return example_for(spec, options[0] if options else None, name, depth + 1)
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        required = schema.get("required", [])
        return {key: example_for(spec, value, key, depth + 1) for key, value in schema.get("properties", {}).items()
                if key in required}
    if kind == "array":
        return [example_for(spec, schema.get("items"), name, depth + 1)]
    if kind == "integer":
        return schema.get("minimum", 1)
    if kind == "number":
        return 0.5
    if kind == "boolean":
        return True
    if _is_file(schema):
        return "@file"
    if name == "country":
        return "KH"
    if name.endswith("url"):
        return "https://example.com/kyc/webhooks"
    if name == "user_id":
        return "customer-123"
    return "string"


def _parameters(spec: dict, operation: dict) -> list[dict]:
    return [{"name": item["name"], "in": item["in"], "required": item.get("required", False),
             "description": item.get("description", ""), "schema": _resolve(spec, item.get("schema"))}
            for item in operation.get("parameters", [])]


def _fields(spec: dict, schema: dict) -> list[dict]:
    schema = _resolve(spec, schema)
    required = set(schema.get("required", []))
    rows = []
    for name, value in schema.get("properties", {}).items():
        resolved = _resolve(spec, value)
        kind = resolved.get("type") or ("enum" if "enum" in resolved else "object" if "properties" in resolved else
                                        " | ".join(_resolve(spec, item).get("type", "object") for item in
                                                   resolved.get("anyOf", [])) or "value")
        rows.append({"name": name, "type": "file" if _is_file(resolved) else kind,
                     "required": name in required, "description": resolved.get("description", ""),
                     "enum": resolved.get("enum")})
    return rows


def _body(spec: dict, operation: dict) -> dict | None:
    content = operation.get("requestBody", {}).get("content", {})
    for media_type in ("application/json", "multipart/form-data", "application/x-www-form-urlencoded"):
        if media_type in content:
            schema = content[media_type].get("schema")
            example = example_for(spec, schema)
            if media_type == "multipart/form-data":  # optional uploads still belong in the sample
                for name, value in _resolve(spec, schema).get("properties", {}).items():
                    sample = example_for(spec, value, name)
                    if name not in example and (sample == "@file" or sample == ["@file"]):
                        example[name] = sample
            return {"content_type": media_type, "fields": _fields(spec, schema), "example": example}
    return None


def _responses(spec: dict, operation: dict) -> list[dict]:
    rows = []
    for code, value in sorted(operation.get("responses", {}).items()):
        schema = value.get("content", {}).get("application/json", {}).get("schema")
        rows.append({"status": code, "description": value.get("description", ""),
                     "fields": _fields(spec, schema) if schema and code.startswith("2") else []})
    return rows


def samples(method: str, path: str, body: dict | None, base_url: str, client_token: bool = False) -> dict[str, str]:
    """Copy-ready requests in every supported language, with placeholders for credentials and IDs."""
    url = base_url + path
    names = re.findall(r"\{(\w+)\}", path)
    camel = {name: re.sub(r"_(\w)", lambda match: match[1].upper(), name) for name in names}
    curl_url = re.sub(r"\{(\w+)\}", lambda match: "$" + match[1].upper(), url)
    js_url = re.sub(r"\{(\w+)\}", lambda match: "${" + camel[match[1]] + "}", url)
    js_vars = "".join(f"const {camel[name]} = '<{name}>';\n" for name in names)
    json_body = body and body["content_type"] == "application/json"
    multipart = body and body["content_type"] == "multipart/form-data"
    payload = body["example"] if json_body else {}
    form = {key: value for key, value in (body["example"] or {}).items()} if multipart else {}
    pretty = json.dumps(payload, indent=2)
    files = [key for key, value in form.items() if value == "@file"]
    files += [f"{key}[]" for key, value in form.items() if value == ["@file"]]
    fields = {key: value for key, value in form.items() if value not in ("@file", ["@file"])}
    upper = method.upper()

    curl = [f"curl -X {upper} \"{curl_url}\"", "  -H \"X-API-Key: $KYC_API_KEY\"", "  -H \"X-Organization-ID: $KYC_ORGANIZATION_ID\""]
    if json_body:
        curl += ["  -H 'Content-Type: application/json'", f"  -d '{json.dumps(payload)}'"]
    for key in files:
        curl.append(f"  -F '{key.rstrip('[]')}=@./{_file_name(key)}'")
    for key, value in fields.items():
        curl.append(f"  -F '{key}={value}'")

    form_lines = (["const form = new FormData();"] + [f"form.append('{key.rstrip('[]')}', {_var(key)});" for key in files]
                  + [f"form.append('{key}', {json.dumps(value)});" for key, value in fields.items()]) if multipart else []
    js_body = ""
    if json_body:
        js_body = f"  body: JSON.stringify({pretty.replace(chr(10), chr(10) + '  ')}),\n"
    elif multipart:
        js_body = "  body: form,\n"
    content_header = "    'Content-Type': 'application/json',\n" if json_body else ""

    def fetch_call(auth_headers: str) -> str:
        return (f"const response = await fetch(`{js_url}`, {{\n  method: '{upper}',\n  headers: {{\n{auth_headers}"
                f"{content_header}  }},\n{js_body}}});\n"
                "if (!response.ok) throw new Error(`KYC API ${response.status}: ${await response.text()}`);\n"
                "const data = await response.json();")

    server_headers = "    'X-API-Key': KYC_API_KEY,\n    'X-Organization-ID': KYC_ORGANIZATION_ID,\n"
    if client_token:
        # Browser capture: a short-lived session client token from your backend, never an API key.
        javascript = ("// Browser: capture with the session client token your backend minted\n"
                      "// (POST /v1/kyc/{session_id}/client-token). Never put an API key in front-end code.\n"
                      + js_vars + "const clientToken = '<kst_ token from your backend>';\n"
                      "const organizationId = '<X-Organization-ID>';\n"
                      + "".join(f"const {key}File = document.querySelector('input[name=\"{key}\"]').files[0];\n" for key in files)
                      + "\n".join(form_lines) + ("\n" if form_lines else "")
                      + fetch_call("    Authorization: `Bearer ${clientToken}`,\n    'X-Organization-ID': organizationId,\n"))
    else:
        javascript = ("// Server-side JavaScript (Deno, Bun, edge functions). Never put an API key in front-end code.\n"
                      "const KYC_API_KEY = Deno.env.get('KYC_API_KEY');\nconst KYC_ORGANIZATION_ID = Deno.env.get('KYC_ORGANIZATION_ID');\n"
                      + js_vars + "\n".join(form_lines) + ("\n" if form_lines else "") + fetch_call(server_headers))
    node = (("import { readFile } from 'node:fs/promises';\n\n" if files else "")
            + "// Node.js 18+ (built-in fetch). Keep secrets in environment variables.\n"
            "const KYC_API_KEY = process.env.KYC_API_KEY;\nconst KYC_ORGANIZATION_ID = process.env.KYC_ORGANIZATION_ID;\n"
            + js_vars
            + "".join(f"const {_var(key)} = new Blob([await readFile('./{_file_name(key)}')]);\n" for key in files)
            + "\n".join(form_lines) + ("\n" if form_lines else "") + fetch_call(server_headers))

    py_lines = ["import os", "import requests", ""] + [f"{name} = \"<{name}>\"" for name in names] + [f"response = requests.{method.lower()}(", f"    f\"{url}\",",
                "    headers={\"X-API-Key\": os.environ[\"KYC_API_KEY\"],",
                "             \"X-Organization-ID\": os.environ[\"KYC_ORGANIZATION_ID\"]},"]
    if json_body:
        py_lines.append(f"    json={json.dumps(payload)},")
    if multipart:
        if fields:
            py_lines.append(f"    data={json.dumps(fields)},")
        if files:
            py_lines.append("    files={" + ", ".join(f"\"{key.rstrip('[]')}\": open(\"{_file_name(key)}\", \"rb\")" for key in files) + "},")
    py_lines += ["    timeout=30,", ")", "response.raise_for_status()", "data = response.json()"]

    php_call = "withHeaders([\n        'X-API-Key' => config('services.kyc.key'),\n        'X-Organization-ID' => config('services.kyc.organization'),\n    ])"
    for key in files:
        php_call += (f"\n    ->attach('{key.rstrip('[]')}', file_get_contents(storage_path('app/{_file_name(key)}')), "
                     f"'{_file_name(key)}')")
    php_payload = ""
    if json_body:
        php_payload = ", " + _php_array(payload)
    elif fields:
        php_payload = ", " + _php_array(fields)
    php_url = re.sub(r"\{(\w+)\}", r"{$\1}", url)
    php = ("<?php\n// Laravel HTTP client. Store the key in .env (KYC_API_KEY) and config/services.php.\n"
           "use Illuminate\\Support\\Facades\\Http;\n\n" + "".join(f"${name} = '<{name}>';\n" for name in names) +
           f"$response = Http::{php_call}\n    ->{('asMultipart()->' if multipart else '')}{method.lower()}(\"{php_url}\"{php_payload});\n\n"
           "$response->throw();\n$data = $response->json();")
    return {"curl": " \\\n".join(curl), "javascript": javascript, "node": node, "python": "\n".join(py_lines), "php": php}


def _file_name(key: str) -> str:
    base = key.rstrip("[]")
    if base in ("sod", "dg1", "dg2", "dg15"):
        return f"{base}.bin"
    return f"{base}-1.jpg" if key.endswith("[]") else f"{base}.jpg"


def _var(key: str) -> str:
    return re.sub(r"_(\w)", lambda match: match[1].upper(), key.rstrip("[]")) + "File"


def _php_array(value) -> str:
    if isinstance(value, dict):
        return "[" + ", ".join(f"'{key}' => {_php_array(item)}" for key, item in value.items()) + "]"
    if isinstance(value, list):
        return "[" + ", ".join(_php_array(item) for item in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value)


def api_routes(routes, prefix: str = ""):
    """Every APIRoute with its full path, including routes reached through included routers."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        elif hasattr(route, "original_router"):  # FastAPI >= 0.140 keeps included routers lazily
            context = getattr(route, "include_context", None)
            yield from api_routes(route.original_router.routes, prefix + getattr(context, "prefix", ""))


def endpoints(app: FastAPI, base_url: str) -> list[dict]:
    spec = app.openapi()
    routes = {(path, method): route for path, route in api_routes(app.routes) for method in route.methods}
    result = []
    for path, operations in spec["paths"].items():
        if not path.startswith(DOCUMENTED_PREFIXES):
            continue
        for method, operation in operations.items():
            route = routes.get((path, method.upper()))
            if route is None:
                continue
            accepted = route_scopes(route)
            partner_scopes = sorted(accepted & set(PARTNER_SCOPES))
            if set(PARTNER_SCOPES) <= accepted:
                partner_scopes = ["any"]
            if accepted and not partner_scopes:
                continue  # not callable with any partner key
            body = _body(spec, operation)
            result.append({
                "id": f"{method}-{path}".replace("/", "-").replace("{", "").replace("}", "").strip("-"),
                "group": _group(path), "method": method.upper(), "path": path,
                "summary": operation.get("summary", ""), "description": operation.get("description", ""),
                "scopes": partner_scopes or ["any"], "client_token": CLIENT_SCOPE in accepted,
                "parameters": _parameters(spec, operation), "request_body": body,
                "responses": _responses(spec, operation), "samples": samples(method, path, body, base_url, CLIENT_SCOPE in accepted)})
    order = {name: index for index, (name, _) in enumerate(GROUPS)}
    result.sort(key=lambda item: order.get(item["group"], 99))
    return result


ERRORS = [
    {"status": 400, "meaning": "Bad request", "detail": "A header is missing or malformed, e.g. X-Organization-ID is not a UUID."},
    {"status": 401, "meaning": "Not authenticated", "detail": "The API key is missing, unknown, revoked, expired, or belongs to the other environment (kyc_test_ keys only work in the sandbox, kyc_live_ keys only in production)."},
    {"status": 403, "meaning": "Not allowed", "detail": "The key lacks the scope the endpoint needs, the request came from a network outside the key's IP allow-list, the verification service (e.g. NFC) is not enabled for this environment, or the account is suspended."},
    {"status": 404, "meaning": "Not found", "detail": "The resource does not exist in this environment. IDs from one environment never resolve in another."},
    {"status": 409, "meaning": "Conflict", "detail": "The session is not in a state that allows this step, or an Idempotency-Key was reused with a different request."},
    {"status": 411, "meaning": "Length required", "detail": "Send a Content-Length header with every POST, PUT and PATCH."},
    {"status": 413, "meaning": "Too large", "detail": "The upload is over the size limit (reason_code FILE_TOO_LARGE)."},
    {"status": 422, "meaning": "Validation failed", "detail": "detail is a list of {loc, msg, type}; submitted values are never echoed back."},
    {"status": 429, "meaning": "Rate or quota limit", "detail": "The per-minute rate limit or the daily quota was reached: wait for the seconds in Retry-After (the daily quota resets at 00:00 UTC). When the monthly quota is used up, calls are refused until the next month or until the quota is raised."},
    {"status": 503, "meaning": "Temporarily unavailable", "detail": "Retry with backoff. Body: {detail, reason_code, result: TECHNICAL_ERROR, retry_allowed: true}."},
]


def guides(settings) -> list[dict]:
    return [
        {"id": "quick-start", "title": "Quick start", "body": [
            "Create a sandbox key on the API keys page. The full secret is shown once; store it in your secret manager.",
            "Send it in X-API-Key together with X-Organization-ID, the ID of the environment shown on the API keys page.",
            "Create a session with POST /v1/kyc/sessions, upload the document and selfie, then call /verify.",
            "Subscribe to webhooks instead of polling, and read the final decision with GET /v1/kyc/{session_id}/result."]},
        {"id": "authentication", "title": "Authentication", "body": [
            "Every request carries X-API-Key and X-Organization-ID. Call the API only from your servers.",
            "For capture from a phone or browser, mint a short-lived session client token with POST /v1/kyc/{session_id}/client-token and send it as Authorization: Bearer kst_…; it only works for that one session's capture endpoints.",
            "Sandbox keys start with kyc_test_ and live keys with kyc_live_. A key never works in the other environment."]},
        {"id": "environments", "title": "Sandbox and production", "body": [
            "The sandbox and production are separate tenants with separate keys, data, webhooks and quotas. Nothing is shared or copied between them.",
            "Use synthetic or explicitly authorised test data in the sandbox. NFC in the sandbox playground is simulated and labelled as such.",
            "Production keys can be created only after your Go Live request is approved."]},
        {"id": "idempotency", "title": "Idempotency and retries", "body": [
            "Send an Idempotency-Key (8–128 characters) when creating a session. A retry with the same key and body returns the original session with Idempotent-Replayed: true.",
            "Retry 429 and 503 responses with exponential backoff. Do not retry 4xx validation errors unchanged."]},
        {"id": "rate-limits", "title": "Rate limits and quotas", "body": [
            f"Each key has its own per-minute limit, capped by your environment's limit (sandbox {settings.sandbox_requests_per_minute}/min, production {settings.production_requests_per_minute}/min by default).",
            f"Monthly and daily quotas apply per environment (sandbox defaults {settings.sandbox_monthly_quota}/month and {settings.sandbox_daily_limit}/day).",
            "When a limit is reached the API answers 429 (with Retry-After for the per-minute and daily limits). Refused calls do not count toward your quota.",
            "Usage, remaining quota and the services enabled for each environment are on the Usage & quotas page."]},
        {"id": "face-recognition", "title": "Face recognition", "body": [
            "Create a sandbox key with the recognition:write and recognition:read permissions (they are not in the default set). Call these endpoints from your server: your app sends camera frames to your backend, which forwards them with your key.",
            "1. POST /v1/face-recognition/sessions returns the session id, a reference (FR-…) and challenge_steps, e.g. LOOK_STRAIGHT, TURN_LEFT, LOOK_UP. The session expires after 5 minutes.",
            "2. Optional: POST single frames to /sessions/{id}/preview about twice a second and show the instructions until state is FACE_DETECTED. These calls are not stored and not counted.",
            "3. Show each challenge instruction and take about 3 frames while the person follows it. POST them all to /sessions/{id}/capture as repeated multipart frames fields, plus steps with one step index per frame in the same order (e.g. 0,0,0,1,1,1,2,2,2). Send raw, unmirrored frames (mirror only your preview). If quality or liveness fails, the response is already final (POOR_QUALITY or LIVENESS_FAILED).",
            "4. If status is CAPTURED, POST /sessions/{id}/verify to search. Calling it again returns the same result.",
            "Call /verify to search authorized, consented identities. Results: MATCHED, NO_MATCH, AMBIGUOUS, LIVENESS_FAILED, POOR_QUALITY, MANUAL_REVIEW or TECHNICAL_ERROR. Nobody is identified when confidence is insufficient.",
            "Identity fields (Khmer and English name, KYC reference and status) are returned only for MATCHED. In production they also need results:identity on the key. Names are compared with an optional claimed_name separately from the face match; name similarity is never proof of identity.",
            "In the sandbox, scenario returns labelled simulated outcomes (ENROLLED_MATCH, NOT_ENROLLED, NOT_FOUND, POOR_QUALITY, LIVENESS_FAILURE, MULTIPLE_MATCHES, REVOKED_ENROLLMENT, KYC_NOT_VERIFIED, API_TIMEOUT, INSUFFICIENT_PERMISSIONS). The sandbox only ever searches your mock identities; it can never reach production biometric records.",
            "Only people who completed KYC (VERIFIED) and then separately agreed to face enrollment can be found. Finishing KYC alone does not make anyone searchable.",
            "Face recognition is a separate service in your quota (FACE_RECOGNITION); each create, capture and verify call counts. Production stays closed until it is approved for your account: until then production calls return 409 PRODUCTION_RECOGNITION_NOT_ENABLED."]},
        {"id": "two-level-review", "title": "Identity verification and customer acceptance", "body": [
            "Every result carries two separate statuses. identity_verification_status is decided by OPS: PENDING, PROCESSING, VERIFIED, MANUAL_REVIEW, RESUBMISSION_REQUIRED, REJECTED or EXPIRED. Uncertain automated checks go to OPS manual review; you cannot change this status.",
            "partner_acceptance_status is your own business decision about the customer: NOT_REVIEWED, APPROVED, REJECTED or ON_HOLD. Record it in the portal (Verifications → Acceptance) with the customers:accept permission. Approving needs a VERIFIED identity; ON_HOLD with ADDITIONAL_INFORMATION_REQUESTED asks the customer for more information.",
            "Results also return verification_reference_id, verification_completed_at and review_reason: the OPS reviewer's reason code. Reviewer notes stay inside OPS and are never sent to you.",
            "Subscribe to kyc.identity_verification.updated to hear every identity status change. Application webhooks receive it when they list it in event_types."]},
        {"id": "uploads", "title": "Uploads", "body": [
            f"Document images up to {settings.max_capture_bytes // 1_000_000} MB, selfies up to {settings.max_selfie_bytes // 1_000_000} MB, JPEG or PNG, sent as multipart/form-data with a Content-Length.",
            "Passports use side DATA_PAGE; ID cards use FRONT and BACK."]},
    ]


def webhook_guide() -> dict:
    return {"signature_header": SIGNATURE_HEADER, "tolerance_seconds": DEFAULT_TOLERANCE_SECONDS,
            "headers": ["KYC-Event-ID", "KYC-Event-Type", "KYC-Delivery-ID", "KYC-Delivery-Attempt", SIGNATURE_HEADER],
            "format": f"{SIGNATURE_HEADER}: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, \"<t>.<raw body>\")>",
            "retry_schedule_seconds": list(BACKOFF_SECONDS),
            "events": [{"type": name, "description": text} for name, text in EVENT_TYPES.items()]
                      + [{"type": TEST_EVENT, "description": "Sent by the Test button; carries no applicant data."}],
            "rules": ["Verify the signature over the raw request body before parsing it.",
                      f"Reject timestamps more than {DEFAULT_TOLERANCE_SECONDS} seconds old (replay protection).",
                      "Deduplicate on KYC-Event-ID: delivery is at-least-once.",
                      "Answer 2xx within 10 seconds and do the work asynchronously.",
                      "During a secret rotation the header carries one v1 signature per valid secret; accept any match."],
            "verify_samples": {
                "node": ("import crypto from 'node:crypto';\n\n"
                         "export function verifyKycSignature(rawBody, header, secret, toleranceSeconds = 300) {\n"
                         "  const parts = Object.groupBy(header.split(',').map(p => p.trim().split('=')), ([k]) => k);\n"
                         "  const t = Number(parts.t?.[0]?.[1]);\n"
                         "  if (!t || Math.abs(Date.now() / 1000 - t) > toleranceSeconds) return false;\n"
                         "  const expected = crypto.createHmac('sha256', secret).update(`${t}.${rawBody}`).digest('hex');\n"
                         "  return (parts.v1 ?? []).some(([, sig]) => sig.length === expected.length &&\n"
                         "    crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expected)));\n}"),
                "python": ("import hashlib, hmac, time\n\n"
                           "def verify_kyc_signature(raw_body: bytes, header: str, secret: str, tolerance: int = 300) -> bool:\n"
                           "    items = [part.strip().split(\"=\", 1) for part in header.split(\",\")]\n"
                           "    t = next((int(v) for k, v in items if k == \"t\" and v.isdigit()), None)\n"
                           "    if t is None or abs(time.time() - t) > tolerance:\n        return False\n"
                           "    expected = hmac.new(secret.encode(), f\"{t}.\".encode() + raw_body, hashlib.sha256).hexdigest()\n"
                           "    return any(hmac.compare_digest(expected, v) for k, v in items if k == \"v1\")"),
                "php": ("<?php\nfunction verifyKycSignature(string $rawBody, string $header, string $secret, int $tolerance = 300): bool\n{\n"
                        "    $t = null; $signatures = [];\n"
                        "    foreach (explode(',', $header) as $part) {\n"
                        "        [$k, $v] = array_pad(explode('=', trim($part), 2), 2, '');\n"
                        "        if ($k === 't' && ctype_digit($v)) { $t = (int) $v; }\n"
                        "        if ($k === 'v1') { $signatures[] = $v; }\n    }\n"
                        "    if ($t === null || abs(time() - $t) > $tolerance) { return false; }\n"
                        "    $expected = hash_hmac('sha256', $t . '.' . $rawBody, $secret);\n"
                        "    foreach ($signatures as $signature) { if (hash_equals($expected, $signature)) { return true; } }\n"
                        "    return false;\n}\n// Laravel: verifyKycSignature($request->getContent(), $request->header('KYC-Signature'), config('services.kyc.webhook_secret'));")}}


def documentation(app: FastAPI, settings) -> dict:
    base_url = settings.integration_public_base_url.rstrip("/")
    items = getattr(app.state, "partner_documentation", None)
    if items is None:  # the route table is fixed once the app is built
        items = app.state.partner_documentation = endpoints(app, base_url)
    return {"base_url": base_url, "api_version": "v1", "languages": list(LANGUAGES),
            "authentication": {"headers": [{"name": "X-API-Key", "description": "Your kyc_test_ or kyc_live_ secret."},
                                           {"name": "X-Organization-ID", "description": "The environment ID from the API keys page."}]},
            "groups": [name for name, _ in GROUPS if any(item["group"] == name for item in items)],
            "endpoints": items, "guides": guides(settings), "errors": ERRORS, "webhooks": webhook_guide(),
            "scopes": [{"scope": scope} for scope in PARTNER_SCOPES]}
