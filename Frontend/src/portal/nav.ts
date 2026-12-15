import type { LucideIcon } from "lucide-react";
import {
  BookOpen, ClipboardCheck, CreditCard, FlaskConical, Gauge, KeyRound, LayoutDashboard, Rocket, ScrollText, Settings, Users, Webhook,
} from "lucide-react";

interface NavItem { to: string; label: string; icon: LucideIcon; permission?: string; activeOnly?: boolean }

export const NAV: { section: string; items: NavItem[] }[] = [
  { section: "Overview", items: [
    { to: "/partner", label: "Dashboard", icon: LayoutDashboard, permission: "dashboard:read" },
    { to: "/partner/application", label: "Application status", icon: ClipboardCheck },
  ] },
  { section: "Developers", items: [
    { to: "/partner/api-keys", label: "API keys", icon: KeyRound, permission: "keys:read", activeOnly: true },
    { to: "/partner/docs", label: "Documentation", icon: BookOpen },
    { to: "/partner/playground", label: "Testing playground", icon: FlaskConical, permission: "playground:run", activeOnly: true },
    { to: "/partner/webhooks", label: "Webhooks", icon: Webhook, permission: "webhooks:read", activeOnly: true },
    { to: "/partner/logs", label: "API logs", icon: ScrollText, permission: "logs:read", activeOnly: true },
    { to: "/partner/usage", label: "Usage & quotas", icon: Gauge, permission: "usage:read", activeOnly: true },
  ] },
  { section: "Account", items: [
    { to: "/partner/go-live", label: "Go live", icon: Rocket, permission: "golive:manage", activeOnly: true },
    { to: "/partner/billing", label: "Billing", icon: CreditCard, permission: "billing:read", activeOnly: true },
    { to: "/partner/team", label: "Team", icon: Users, permission: "team:read", activeOnly: true },
    { to: "/partner/settings", label: "Settings", icon: Settings },
  ] },
];



/** Portal pages that exist in this build; navigation entries without a page are hidden. */
export const AVAILABLE_ROUTES = new Set<string>([
  "/partner", "/partner/application", "/partner/settings", "/partner/api-keys", "/partner/docs", "/partner/playground",
  "/partner/webhooks", "/partner/logs", "/partner/usage",
]);
