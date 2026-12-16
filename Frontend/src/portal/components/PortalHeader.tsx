import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { BookOpen, Building2, Clock, LogOut, Menu, Moon, Pencil, Search, Settings, Sun, X } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { AVAILABLE_ROUTES, NAV } from "../nav";
import { portalFetch } from "../api";
import { usePortal } from "../usePortal";
import type { Environment, Partner } from "../types";

/** Closes a popover on outside click and Escape. */
function useDismiss(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => { if (!ref.current?.contains(event.target as Node)) close(); };
    const onKey = (event: globalThis.KeyboardEvent) => { if (event.key === "Escape") close(); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open, close]);
  return ref;
}

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).map((part) => part[0]).slice(0, 2).join("").toUpperCase() || "?";
}

/** The company logo, or the company's initials on a coloured disc. */
export function CompanyAvatar({ partner, size = 32, square = false }: { partner: Pick<Partner, "company_name" | "logo_url">; size?: number; square?: boolean }) {
  const style = { width: size, height: size, fontSize: Math.round(size * 0.38), borderRadius: square ? Math.round(size * 0.28) : "50%" };
  return partner.logo_url
    ? <img className="p-avatar img" src={partner.logo_url} alt={`${partner.company_name} logo`} style={style} />
    : <span className="p-avatar" style={style} aria-hidden>{initials(partner.company_name)}</span>;
}

function EnvironmentSelector() {
  const { me, environment, setEnvironment } = usePortal();
  const liveReady = !!me?.environments.PRODUCTION;
  const options: { value: Environment; label: string; disabled: boolean }[] = [
    { value: "SANDBOX", label: "Sandbox", disabled: false },
    { value: "PRODUCTION", label: "Production", disabled: !liveReady },
  ];
  return (
    <div className="p-env-switch" role="radiogroup" aria-label="Environment">
      {options.map((option) => (
        <button key={option.value} role="radio" aria-checked={environment === option.value}
          className={`${environment === option.value ? "active" : ""} ${option.value === "PRODUCTION" ? "live" : "sandbox"}`} disabled={option.disabled}
          title={option.disabled ? "Production unlocks after your Go Live request is approved." : undefined}
          onClick={() => setEnvironment(option.value)}>
          <span className="dot" />{option.label}
        </button>
      ))}
    </div>
  );
}

interface SearchItem { label: string; to: string; group: string; icon: LucideIcon; keywords?: string }

const SETTINGS_ITEMS: SearchItem[] = [
  { label: "Company profile", to: "/partner/settings/profile", group: "Account", icon: Building2, keywords: "company name address website phone contact" },
  { label: "Company logo", to: "/partner/settings/logo", group: "Account", icon: Building2, keywords: "logo image brand" },
  { label: "Change password", to: "/partner/settings/password", group: "Account", icon: Settings, keywords: "password security" },
  { label: "Two-factor authentication", to: "/partner/settings/two-factor", group: "Account", icon: Settings, keywords: "2fa mfa totp authenticator" },
  { label: "API & account security", to: "/partner/settings/security", group: "Account", icon: Settings, keywords: "ip allowlist session" },
  { label: "Notification preferences", to: "/partner/settings/notifications", group: "Account", icon: Settings, keywords: "email alerts" },
];
const RECENT_KEY = "kyc-portal-recent-search";
const GROUPS = ["Overview", "Developers", "Account"];

function readRecent(): SearchItem["to"][] {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]").filter((value: unknown) => typeof value === "string").slice(0, 6); } catch { return []; }
}

/** Gmail-style search over portal pages and settings: filter chips, recent items, keyboard navigation. */
function PortalSearch() {
  const { can, me } = usePortal();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0);
  const [recent, setRecent] = useState(readRecent);
  const input = useRef<HTMLInputElement>(null);
  const ref = useDismiss(open, () => setOpen(false));
  const active = me?.partner.status === "ACTIVE";

  const items = useMemo<SearchItem[]>(() => [
    ...NAV.flatMap((section) => section.items
      .filter((item) => AVAILABLE_ROUTES.has(item.to) && (!item.permission || can(item.permission)) && (!item.activeOnly || active))
      .map((item) => ({ label: item.label, to: item.to, group: section.section, icon: item.icon }))),
    ...SETTINGS_ITEMS,
  ], [can, active]);

  const results = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle && !group) return recent.map((to) => items.find((item) => item.to === to)).filter((item): item is SearchItem => !!item);
    return items.filter((item) => (!group || item.group === group)
      && (!needle || `${item.label} ${item.keywords ?? ""}`.toLowerCase().includes(needle)));
  }, [query, group, items, recent]);
  const showingRecent = !query.trim() && !group;

  useEffect(() => { setCursor(0); }, [query, group]);
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) && !target.isContentEditable) {
        event.preventDefault(); input.current?.focus(); setOpen(true);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const go = (item: SearchItem) => {
    const next = [item.to, ...recent.filter((to) => to !== item.to)].slice(0, 6);
    localStorage.setItem(RECENT_KEY, JSON.stringify(next));
    setRecent(next); setOpen(false); setQuery(""); setGroup(null); input.current?.blur();
    navigate(item.to);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") { event.preventDefault(); setCursor((cursor + 1) % Math.max(results.length, 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setCursor((cursor - 1 + results.length) % Math.max(results.length, 1)); }
    else if (event.key === "Enter" && results[cursor]) { event.preventDefault(); go(results[cursor]); }
  };

  return (
    <div className={`p-search ${open ? "open" : ""}`} ref={ref}>
      <div className="p-search-bar">
        <Search size={18} className="p-search-icon" />
        <input ref={input} value={query} placeholder="Search pages and settings" aria-label="Search the portal"
          role="combobox" aria-expanded={open} aria-controls="p-search-results"
          aria-activedescendant={open && results[cursor] ? `p-search-${cursor}` : undefined}
          onFocus={() => setOpen(true)} onChange={(event) => { setQuery(event.target.value); setOpen(true); }} onKeyDown={onKeyDown} />
        {query ? <button className="p-icon-btn small" aria-label="Clear search" onClick={() => { setQuery(""); input.current?.focus(); }}><X size={16} /></button>
          : <kbd className="p-search-kbd p-hide-mobile">/</kbd>}
      </div>
      {open && (
        <div className="p-search-panel">
          <div className="p-search-chips" role="group" aria-label="Filter by section">
            {GROUPS.map((name) => (
              <button key={name} className={`p-chip ${group === name ? "active" : ""}`} aria-pressed={group === name}
                onClick={() => setGroup(group === name ? null : name)}>{name}</button>
            ))}
          </div>
          <ul className="p-search-results" id="p-search-results" role="listbox">
            {results.map((item, index) => {
              const Icon = showingRecent ? Clock : item.icon;
              return (
                <li key={item.to} id={`p-search-${index}`} role="option" aria-selected={index === cursor}
                  className={index === cursor ? "active" : ""} onMouseEnter={() => setCursor(index)} onMouseDown={(event) => { event.preventDefault(); go(item); }}>
                  <Icon size={18} /><span>{item.label}</span>{!showingRecent && <small>{item.group}</small>}
                </li>
              );
            })}
            {!results.length && <li className="empty">{showingRecent ? "Pages you open from search appear here." : "No matching pages."}</li>}
          </ul>
        </div>
      )}
    </div>
  );
}

/** Google-account style panel: company identity, logo edit, profile shortcut, sign out. */
function AccountPanel() {
  const { me, logout, can, refresh, theme, setTheme } = usePortal();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const ref = useDismiss(open, () => setOpen(false));
  if (!me) return null;
  const editable = can("settings:manage");
  const go = (to: string) => { setOpen(false); navigate(to); };

  const uploadLogo = async (picked: File | undefined) => {
    if (!picked) return;
    setBusy(true); setError("");
    try {
      const form = new FormData();
      form.append("file", picked);
      await portalFetch("/api/partner/profile/logo", { method: "PUT", form });
      await refresh();
    } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); if (file.current) file.current.value = ""; }
  };

  return (
    <div className="p-account" ref={ref}>
      <button className="p-account-trigger" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="dialog"
        aria-label={`Account: ${me.user.full_name}, ${me.partner.company_name}`}>
        <CompanyAvatar partner={me.partner} size={34} />
      </button>
      {open && (
        <div className="p-account-panel" role="dialog" aria-label="Account">
          <div className="p-account-top">
            <span className="p-account-org">{me.partner.company_email}</span>
            <button className="p-icon-btn" aria-label="Close" onClick={() => setOpen(false)}><X size={18} /></button>
          </div>
          <div className="p-account-card">
            <div className="p-account-hero">
              <div className="p-account-photo">
                <CompanyAvatar partner={me.partner} size={76} />
                {editable && (
                  <button className="p-account-edit" aria-label="Change company logo" title="Change company logo" disabled={busy}
                    onClick={() => file.current?.click()}><Pencil size={13} /></button>
                )}
                <input ref={file} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={(event) => uploadLogo(event.target.files?.[0])} />
              </div>
              <div className="p-account-hello">Hi, {me.user.full_name.split(/\s+/)[0]}!</div>
              <div className="p-account-email">{me.user.email}</div>
              <span className="p-account-role">{me.user.role_name}</span>
              {error && <div className="p-account-error" role="alert">{error}</div>}
              <button className="p-account-manage" onClick={() => go("/partner/settings/profile")}>Manage company profile</button>
            </div>
            <button className="p-account-row" onClick={() => go("/partner/settings/profile")}>
              <CompanyAvatar partner={me.partner} size={32} />
              <span><strong>{me.partner.company_name}</strong><small>{me.partner.website || me.partner.company_email}</small></span>
            </button>
            <button className="p-account-row" onClick={() => go("/partner/settings")}>
              <span className="p-account-row-icon"><Settings size={18} /></span><span><strong>Settings</strong></span>
            </button>
            <button className="p-account-row" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
              <span className="p-account-row-icon">{theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}</span>
              <span><strong>{theme === "dark" ? "Light theme" : "Dark theme"}</strong></span>
            </button>
            <button className="p-account-row" onClick={async () => { await logout(); navigate("/partner/login", { replace: true }); }}>
              <span className="p-account-row-icon"><LogOut size={18} /></span><span><strong>Sign out</strong></span>
            </button>
          </div>
          <div className="p-account-foot">
            <button onClick={() => go("/partner/docs")}><BookOpen size={13} />Documentation</button>
          </div>
        </div>
      )}
    </div>
  );
}

export default function PortalHeader({ onMenu }: { onMenu: () => void }) {
  const { me, environment, theme, setTheme } = usePortal();
  const active = me?.partner.status === "ACTIVE";
  return (
    <header className="p-topbar">
      <button className="p-icon-btn p-mobile-toggle" onClick={onMenu} aria-label="Open navigation"><Menu size={20} /></button>
      {active && <EnvironmentSelector />}
      <PortalSearch />
      <div className="p-topbar-end">
      {active && environment === "SANDBOX" && <span className="p-test-chip p-hide-mobile" title="Results are synthetic or simulated.">Test data</span>}
      <button className="p-icon-btn p-hide-mobile" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
        aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"} title="Toggle theme">
        {theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}
      </button>
      <AccountPanel />
      </div>
    </header>
  );
}
