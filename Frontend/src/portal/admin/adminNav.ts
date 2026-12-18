import type { LucideIcon } from "lucide-react";
import {
  AppWindow, BellRing, Building2, Code2, CreditCard, LayoutDashboard, ScanFace, Settings, ShieldCheck,
} from "lucide-react";
import type { NavTone } from "../nav";
import type { ConsolePage } from "./consolePages";

/** Pages that exist today. The router maps each key to its component (router/config.tsx). */
export type AdminPage = "overview" | "partners" | "registrations" | "golive" | "sessions" | "review" | "inbox"
  | "identity-queue" | "identity-verified" | "identity-rejected" | "identity-resubmission" | "identity-history" | "identity-audit"
  | "face-recognition" | "face-enrollments" | "face-settings" | "face-logs" | "face-review" | "ocr-resources" | ConsolePage;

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
    { to: "/admin/partners/status", label: "Suspend / activate", page: "partner-status" },
    { to: "/admin/partners/kyb", label: "Business verification (KYB)", page: "kyb" },
    { to: "/admin/partners/plans", label: "Plans & subscriptions", page: "subscriptions" },
    { to: "/admin/partners/usage", label: "Usage & quotas", page: "partner-usage" },
  ] },
  { id: "apps", label: "Application Management", icon: AppWindow, tone: "indigo", items: [
    { to: "/admin/apps/environments", label: "Sandbox / production", page: "golive" },
    { to: "/admin/apps/list", label: "Applications", page: "app-list" },
    { to: "/admin/apps/review", label: "Approve / reject", page: "registrations" },
    { to: "/admin/apps/ownership", label: "Ownership", page: "ownership" },
    { to: "/admin/apps/credentials", label: "Credentials", page: "credentials" },
    { to: "/admin/apps/permissions", label: "Allowed API permissions", page: "app-permissions" },
  ] },
  { id: "kyc", label: "KYC Management", icon: ScanFace, tone: "green", items: [
    { to: "/admin/kyc/sessions", label: "Verification sessions", page: "sessions" },
    { to: "/admin/kyc/identity", label: "Identity verification queue", page: "identity-queue" },
    { to: "/admin/kyc/review", label: "Manual review queue", page: "review" },
    { to: "/admin/kyc/verified", label: "Verified customer registry", page: "identity-verified" },
    { to: "/admin/kyc/rejected", label: "Rejected applications", page: "identity-rejected" },
    { to: "/admin/kyc/resubmissions", label: "Resubmission requests", page: "identity-resubmission" },
    { to: "/admin/kyc/review-history", label: "Review history", page: "identity-history" },
    { to: "/admin/kyc/review-audit", label: "Review audit log", page: "identity-audit" },
    { to: "/admin/kyc/documents", label: "Document results", page: "kyc-documents" },
    { to: "/admin/kyc/face-match", label: "Face matching", page: "kyc-face" },
    { to: "/admin/kyc/liveness", label: "Liveness", page: "kyc-liveness" },
    { to: "/admin/kyc/ocr", label: "OCR results", page: "kyc-ocr" },
    { to: "/admin/kyc/ocr-resources", label: "OCR resources", page: "ocr-resources" },
    { to: "/admin/kyc/failures", label: "Failure reasons", page: "kyc-failures" },
    { to: "/admin/kyc/rules", label: "Rules & thresholds", page: "kyc-rules" },
    { to: "/admin/kyc/face-recognition", label: "Face recognition", page: "face-recognition" },
    { to: "/admin/kyc/face-recognition/enrollments", label: "Face enrollments", page: "face-enrollments" },
    { to: "/admin/kyc/face-recognition/review", label: "Face review queue", page: "face-review" },
    { to: "/admin/kyc/face-recognition/logs", label: "Face recognition logs", page: "face-logs" },
    { to: "/admin/kyc/face-recognition/settings", label: "Face recognition settings", page: "face-settings" },
  ] },
  { id: "developers", label: "API & Developers", icon: Code2, tone: "teal", items: [
    { to: "/admin/developers/keys", label: "API keys", page: "api-keys" },
    { to: "/admin/developers/scopes", label: "Permissions & scopes", page: "scopes" },
    { to: "/admin/developers/rate-limits", label: "Rate limits", page: "rate-limits" },
    { to: "/admin/developers/versions", label: "API versions", page: "api-versions" },
    { to: "/admin/developers/usage", label: "Usage monitoring", page: "api-usage" },
    { to: "/admin/developers/webhooks", label: "Webhooks", page: "webhooks" },
    { to: "/admin/developers/logs", label: "Logs & errors", page: "logs" },
  ] },
  { id: "billing", label: "Billing & Subscription", icon: CreditCard, tone: "orange", items: [
    { to: "/admin/billing/plans", label: "Subscription plans", page: "billing-plans" },
    { to: "/admin/billing/pricing", label: "Monthly / yearly pricing", page: "pricing" },
    { to: "/admin/billing/invoices", label: "Invoices", page: "invoices" },
    { to: "/admin/billing/payments", label: "Payment history", page: "payments" },
    { to: "/admin/billing/usage", label: "Usage-based billing", page: "billable-usage" },
    { to: "/admin/billing/outstanding", label: "Outstanding payments", page: "outstanding" },
    { to: "/admin/billing/sandbox", label: "Free sandbox limits", page: "sandbox-limits" },
  ] },
  { id: "security", label: "Security & Compliance", icon: ShieldCheck, tone: "pink", items: [
    { to: "/admin/security/audit", label: "Admin audit log", page: "admin-audit" },
    { to: "/admin/security/logins", label: "Login history", page: "logins" },
    { to: "/admin/security/failed-logins", label: "Failed logins", page: "failed-logins" },
    { to: "/admin/security/rbac", label: "Access control", page: "rbac" },
    { to: "/admin/security/ip-allowlist", label: "IP allowlists", page: "ip-allowlists" },
    { to: "/admin/security/rotation", label: "Credential rotation", page: "rotation" },
    { to: "/admin/security/retention", label: "Data retention", page: "retention" },
    { to: "/admin/security/incidents", label: "Security incidents", page: "incidents" },
  ] },
  { id: "system", label: "Notifications & System", icon: BellRing, tone: "yellow", items: [
    { to: "/admin/system/inbox", label: "Admin inbox", page: "inbox" },
    { to: "/admin/system/partner-notifications", label: "Partner notifications", page: "partner-notifications" },
    { to: "/admin/system/alerts", label: "System alerts", page: "alerts" },
    { to: "/admin/system/outages", label: "API outage alerts", page: "outages" },
    { to: "/admin/system/quota-warnings", label: "Quota warnings", page: "quota-warnings" },
    { to: "/admin/system/email-templates", label: "Email templates", page: "email-templates" },
    { to: "/admin/system/health", label: "System health", page: "health" },
    { to: "/admin/system/jobs", label: "Background jobs", page: "jobs" },
  ] },
  { id: "settings", label: "Platform Settings", icon: Settings, tone: "blue", items: [
    { to: "/admin/settings/admins", label: "Admin users & roles", page: "admins" },
    { to: "/admin/settings/kyc", label: "KYC configuration", page: "config-kyc" },
    { to: "/admin/settings/countries", label: "Supported countries", page: "config-countries" },
    { to: "/admin/settings/documents", label: "Supported documents", page: "config-documents" },
    { to: "/admin/settings/ocr", label: "OCR configuration", page: "config-ocr" },
    { to: "/admin/settings/face", label: "Face matching configuration", page: "config-face" },
    { to: "/admin/settings/api", label: "Global API configuration", page: "config-api" },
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
