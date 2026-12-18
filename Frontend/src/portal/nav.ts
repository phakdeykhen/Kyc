import type { LucideIcon } from "lucide-react";
import {
  AppWindow, BookOpen, ScanFace, ClipboardCheck, CreditCard, FlaskConical, Gauge, KeyRound, LayoutDashboard, Rocket, ScrollText, Settings, ShieldCheck, Users, Webhook,
} from "lucide-react";

/** Colour of the round icon chip, Google Account style. Styles live in portal.css (.tone-*). */
export type NavTone = "blue" | "indigo" | "purple" | "green" | "teal" | "orange" | "pink" | "yellow";

interface NavItem { to: string; label: string; icon: LucideIcon; tone: NavTone; permission?: string; activeOnly?: boolean }

export const NAV: { section: string; items: NavItem[] }[] = [
  { section: "Overview", items: [
    { to: "/partner", label: "Dashboard", icon: LayoutDashboard, tone: "blue", permission: "dashboard:read" },
    { to: "/partner/application", label: "Application status", icon: ClipboardCheck, tone: "green" },
  ] },
  { section: "Verification", items: [
    { to: "/partner/applications", label: "Applications", icon: AppWindow, tone: "indigo", permission: "applications:read", activeOnly: true },
    { to: "/partner/verifications", label: "Verifications", icon: ShieldCheck, tone: "green", permission: "verifications:read", activeOnly: true },
    { to: "/partner/face-recognition", label: "Face recognition", icon: ScanFace, tone: "teal", permission: "face_recognition:run", activeOnly: true },
  ] },
  { section: "Developers", items: [
    { to: "/partner/api-keys", label: "API keys", icon: KeyRound, tone: "yellow", permission: "keys:read", activeOnly: true },
    { to: "/partner/docs", label: "Documentation", icon: BookOpen, tone: "indigo" },
    { to: "/partner/playground", label: "Testing playground", icon: FlaskConical, tone: "purple", permission: "playground:run", activeOnly: true },
    { to: "/partner/webhooks", label: "Webhooks", icon: Webhook, tone: "teal", permission: "webhooks:read", activeOnly: true },
    { to: "/partner/logs", label: "API logs", icon: ScrollText, tone: "blue", permission: "logs:read", activeOnly: true },
    { to: "/partner/usage", label: "Usage & quotas", icon: Gauge, tone: "orange", permission: "usage:read", activeOnly: true },
  ] },
  { section: "Account", items: [
    { to: "/partner/go-live", label: "Go live", icon: Rocket, tone: "pink", permission: "golive:manage", activeOnly: true },
    { to: "/partner/billing", label: "Billing", icon: CreditCard, tone: "purple", permission: "billing:read", activeOnly: true },
    { to: "/partner/team", label: "Team", icon: Users, tone: "pink", permission: "team:read", activeOnly: true },
    { to: "/partner/settings", label: "Settings", icon: Settings, tone: "teal" },
  ] },
];



/** Portal pages that exist in this build; navigation entries without a page are hidden. */
export const AVAILABLE_ROUTES = new Set<string>([
  "/partner", "/partner/application", "/partner/settings", "/partner/api-keys", "/partner/docs", "/partner/playground",
  "/partner/webhooks", "/partner/logs", "/partner/usage", "/partner/go-live",
  "/partner/applications", "/partner/verifications", "/partner/face-recognition",
]);
