import type { LucideIcon } from "lucide-react";
import {
  AppWindow, BellRing, Building2, Code2, CreditCard, LayoutDashboard, ScanFace, Settings, ShieldCheck,
} from "lucide-react";
import type { NavTone } from "../nav";

/** Pages that exist today. The router maps each key to its component (router/config.tsx). */
export type AdminPage = "overview" | "partners" | "registrations" | "golive" | "sessions" | "review" | "inbox";

export interface AdminNavItem {
  to: string;
  label: string;
  /** Set when the page is built; otherwise the item opens the "planned" page. */
  page?: AdminPage;
  /** Shown on the planned page: what the item will cover, or where part of it already lives. */
  note?: string;
  /** Where the closest existing feature is, for a planned item. */
  see?: { to: string; label: string };
}

export interface AdminNavGroup { id: string; label: string; icon: LucideIcon; tone: NavTone; items: AdminNavItem[] }

const PARTNER_DETAIL = { to: "/admin/partners", label: "Open a partner" };

export const ADMIN_NAV: AdminNavGroup[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard, tone: "blue", items: [
    { to: "/admin", label: "Overview", page: "overview" },
  ] },
  { id: "partners", label: "Partner Management", icon: Building2, tone: "purple", items: [
    { to: "/admin/partners", label: "Partners", page: "partners" },
    { to: "/admin/partners/registrations", label: "Registrations", page: "registrations" },
    { to: "/admin/partners/status", label: "Suspend / activate", note: "A bulk view of suspended partners and the reasons recorded.", see: { ...PARTNER_DETAIL, label: "Suspend or reactivate from a partner's page" } },
    { to: "/admin/partners/kyb", label: "Business verification (KYB)", note: "Company registration documents, beneficial owners and KYB checks for each partner." },
    { to: "/admin/partners/plans", label: "Plans & subscriptions", note: "Assign and change each partner's plan." },
    { to: "/admin/partners/usage", label: "Usage & quotas", note: "Usage across every partner on one page, with partners close to their quota first.", see: { ...PARTNER_DETAIL, label: "Edit quotas from a partner's page" } },
  ] },
  { id: "apps", label: "Application Management", icon: AppWindow, tone: "indigo", items: [
    { to: "/admin/apps/environments", label: "Sandbox / production", page: "golive" },
    { to: "/admin/apps/list", label: "Applications", note: "Every partner application (integration) on the platform." },
    { to: "/admin/apps/review", label: "Approve / reject", note: "Review queue for new partner applications." },
    { to: "/admin/apps/ownership", label: "Ownership", note: "Which partner and team member owns each application; transfer ownership." },
    { to: "/admin/apps/credentials", label: "Credentials", note: "Client credentials per application and environment; revoke or rotate." },
    { to: "/admin/apps/permissions", label: "Allowed API permissions", note: "Which API scopes each application may call." },
  ] },
  { id: "kyc", label: "KYC Management", icon: ScanFace, tone: "green", items: [
    { to: "/admin/kyc/sessions", label: "Verification sessions", page: "sessions" },
    { to: "/admin/kyc/review", label: "Manual review queue", page: "review" },
    { to: "/admin/kyc/documents", label: "Document results", note: "Aggregate document verification outcomes. Per-session document data stays inside the partner's tenant." },
    { to: "/admin/kyc/face-match", label: "Face matching", note: "Face match score distribution and pass rate across partners." },
    { to: "/admin/kyc/liveness", label: "Liveness", note: "Liveness pass rate and spoof attempts across partners." },
    { to: "/admin/kyc/ocr", label: "OCR results", note: "OCR field confidence and failure rates by document type." },
    { to: "/admin/kyc/failures", label: "Failure reasons", note: "Why verifications fail, ranked by volume." },
    { to: "/admin/kyc/rules", label: "Rules & thresholds", note: "Platform-wide decision rules and score thresholds." },
  ] },
  { id: "developers", label: "API & Developers", icon: Code2, tone: "teal", items: [
    { to: "/admin/developers/keys", label: "API keys", note: "Every partner API key: environment, last use, status." },
    { to: "/admin/developers/scopes", label: "Permissions & scopes", note: "The scopes the API offers and which keys hold them." },
    { to: "/admin/developers/rate-limits", label: "Rate limits", note: "Default and per-partner rate limits." },
    { to: "/admin/developers/versions", label: "API versions", note: "Published API versions, deprecation dates, and which partners still call each one." },
    { to: "/admin/developers/usage", label: "Usage monitoring", note: "Request volume, latency and error rate across the platform." },
    { to: "/admin/developers/webhooks", label: "Webhooks", note: "Partner webhook endpoints and delivery failures." },
    { to: "/admin/developers/logs", label: "Logs & errors", note: "API request logs and errors across every partner." },
  ] },
  { id: "billing", label: "Billing & Subscription", icon: CreditCard, tone: "orange", items: [
    { to: "/admin/billing/plans", label: "Subscription plans", note: "Define plans, included verifications and features." },
    { to: "/admin/billing/pricing", label: "Monthly / yearly pricing", note: "Prices per plan and billing period." },
    { to: "/admin/billing/invoices", label: "Invoices", note: "Invoices issued to partners." },
    { to: "/admin/billing/payments", label: "Payment history", note: "Payments received, refunds and failed charges." },
    { to: "/admin/billing/usage", label: "Usage-based billing", note: "Billable verifications per partner and period." },
    { to: "/admin/billing/outstanding", label: "Outstanding payments", note: "Overdue invoices and the partners who owe them." },
    { to: "/admin/billing/sandbox", label: "Free sandbox limits", note: "Default free sandbox allowance for new partners." },
  ] },
  { id: "security", label: "Security & Compliance", icon: ShieldCheck, tone: "pink", items: [
    { to: "/admin/security/audit", label: "Admin audit log", note: "Every superadmin action across the platform.", see: { ...PARTNER_DETAIL, label: "Each partner's page shows its own audit trail" } },
    { to: "/admin/security/logins", label: "Login history", note: "Superadmin and partner sign-ins." },
    { to: "/admin/security/failed-logins", label: "Failed logins", note: "Failed sign-in attempts and locked accounts." },
    { to: "/admin/security/rbac", label: "Access control", note: "Roles and permissions (RBAC) for superadmins and partner teams." },
    { to: "/admin/security/ip-allowlist", label: "IP allowlists", note: "Allowed IP ranges for the console and for partner API keys." },
    { to: "/admin/security/rotation", label: "Credential rotation", note: "Keys and secrets due for rotation." },
    { to: "/admin/security/retention", label: "Data retention", note: "How long verification data is kept before it is erased." },
    { to: "/admin/security/incidents", label: "Security incidents", note: "Recorded security incidents and their follow-up." },
  ] },
  { id: "system", label: "Notifications & System", icon: BellRing, tone: "yellow", items: [
    { to: "/admin/system/inbox", label: "Admin inbox", page: "inbox" },
    { to: "/admin/system/partner-notifications", label: "Partner notifications", note: "Send announcements to one partner or all of them." },
    { to: "/admin/system/alerts", label: "System alerts", note: "Platform alerts and who was notified." },
    { to: "/admin/system/outages", label: "API outage alerts", note: "Outage notices sent to partners." },
    { to: "/admin/system/quota-warnings", label: "Quota warnings", note: "Partners warned about approaching their quota." },
    { to: "/admin/system/email-templates", label: "Email templates", note: "Edit the emails the platform sends." },
    { to: "/admin/system/health", label: "System health", note: "Status of the API, database, OCR and face services." },
    { to: "/admin/system/jobs", label: "Background jobs", note: "Queued, running and failed background jobs." },
  ] },
  { id: "settings", label: "Platform Settings", icon: Settings, tone: "blue", items: [
    { to: "/admin/settings/admins", label: "Admin users & roles", note: "Invite superadmins and set their roles." },
    { to: "/admin/settings/kyc", label: "KYC configuration", note: "Default verification levels and steps." },
    { to: "/admin/settings/countries", label: "Supported countries", note: "Countries partners can verify people from." },
    { to: "/admin/settings/documents", label: "Supported documents", note: "Document types accepted per country." },
    { to: "/admin/settings/ocr", label: "OCR configuration", note: "OCR models and confidence settings." },
    { to: "/admin/settings/face", label: "Face matching configuration", note: "Face match model and thresholds." },
    { to: "/admin/settings/api", label: "Global API configuration", note: "Platform-wide API defaults." },
  ] },
];

/** Paths that pages used before the menu was grouped; the router redirects them. */
export const ADMIN_REDIRECTS: Record<string, string> = {
  "/admin/go-live": "/admin/apps/environments",
  "/admin/sessions": "/admin/kyc/sessions",
  "/admin/notifications": "/admin/system/inbox",
};

export const ADMIN_ITEMS = ADMIN_NAV.flatMap((group) => group.items.map((item) => ({ ...item, group })));

/** The group a path belongs to: its own item, or the longest item path it starts with (partner detail pages). */
export function adminGroupFor(pathname: string): AdminNavGroup | undefined {
  const exact = ADMIN_ITEMS.find((item) => item.to === pathname);
  if (exact) return exact.group;
  return ADMIN_ITEMS.filter((item) => item.to !== "/admin" && pathname.startsWith(`${item.to}/`))
    .sort((a, b) => b.to.length - a.to.length)[0]?.group;
}
