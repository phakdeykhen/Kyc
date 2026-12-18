"""Partner team roles and portal permissions.

This module is authoritative; migration 0015 seeds the same catalogue into `partner_roles`
and `partner_permissions` so it can be read from SQL reports. Every portal route checks a
permission server-side; the UI only mirrors it.
"""

PERMISSIONS = {
    "dashboard:read": "View the dashboard, environments and recent activity.",
    "keys:read": "List API keys (never their secrets).",
    "keys:manage": "Create, rotate and revoke sandbox API keys.",
    "keys:manage_live": "Create, rotate and revoke production API keys.",
    "webhooks:read": "View webhooks and delivery history.",
    "webhooks:manage": "Create, change, test and retry webhooks; rotate signing secrets.",
    "playground:run": "Create test applicants and run sandbox verifications.",
    "logs:read": "Search API request logs.",
    "usage:read": "View usage and quotas.",
    "golive:manage": "Submit the production access (Go Live) application.",
    "applications:read": "View applications, their workflows, callback URLs and credentials (never secrets).",
    "applications:manage": "Create and change applications, callback URLs, enabled workflows and credentials.",
    "verifications:read": "View verification sessions, their status, checks and failure reasons (identity data masked).",
    "verifications:report": "See identity data in verifications and download verification reports.",
    "customers:accept": "Approve, reject or hold customer acceptance (never changes OPS identity verification).",
    "billing:read": "View plan, invoices and payment history.",
    "billing:manage": "Change the billing plan.",
    "team:read": "View team members.",
    "team:manage": "Invite, change and remove team members.",
    "settings:manage": "Change company profile, security settings and IP allow-list.",
    "face_recognition:run": "Start face recognition sessions with the camera and read their results.",
    "face_recognition:identity": "See the matched person's name and permitted identity fields in production results.",
    "face_recognition:enroll": "Manage sandbox mock identities and their test face enrollments.",
}

_READ = {"dashboard:read", "keys:read", "webhooks:read", "logs:read", "usage:read", "team:read",
         "applications:read", "verifications:read"}
ROLES = {
    "OWNER": ("Partner Owner", "Full access, including production keys, billing and team.", frozenset(PERMISSIONS)),
    "ADMIN": ("Partner Admin", "Full access except changing the billing plan.", frozenset(PERMISSIONS) - {"billing:manage"}),
    "DEVELOPER": ("Developer", "Builds the integration in the sandbox: keys, webhooks, playground, logs.",
                  frozenset(_READ | {"keys:manage", "webhooks:manage", "playground:run", "applications:manage",
                                     "face_recognition:run", "face_recognition:enroll"})),
    "VIEWER": ("Viewer", "Read-only access to the dashboard, logs, usage and configuration.", frozenset(_READ)),
    "BILLING": ("Billing Manager", "Plans, invoices, payment history and usage.",
                frozenset({"dashboard:read", "usage:read", "billing:read", "billing:manage", "team:read"})),
}
ROLE_CODES = tuple(ROLES)


def permissions_for(role: str) -> frozenset[str]:
    return ROLES[role][2] if role in ROLES else frozenset()
