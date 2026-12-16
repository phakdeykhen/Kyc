import { useEffect, useRef, useState, type ReactNode } from "react";
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { ChevronsLeft, ChevronsRight, LogOut, Menu, Moon, Settings, Sun } from "lucide-react";
import { AVAILABLE_ROUTES, NAV } from "../nav";
import { usePortal } from "../usePortal";
import type { Environment } from "../types";
import { EnvBadge, Spinner } from "./ui";

export function PortalFrame({ children }: { children: ReactNode }) {
  const { theme } = usePortal();
  return <div className={`portal theme-${theme}`}>{children}</div>;
}

export function ThemeToggle() {
  const { theme, setTheme } = usePortal();
  return (
    <button className="p-btn ghost icon" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
      aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"} title="Toggle theme">
      {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
    </button>
  );
}

function EnvironmentSelector() {
  const { me, environment, setEnvironment } = usePortal();
  const liveReady = !!me?.environments.PRODUCTION;
  const options: { value: Environment; label: string; disabled: boolean }[] = [
    { value: "SANDBOX", label: "Sandbox", disabled: false },
    { value: "PRODUCTION", label: "Production", disabled: !liveReady },
  ];
  return (
    <div className="p-segment" role="radiogroup" aria-label="Environment">
      {options.map((option) => (
        <button key={option.value} role="radio" aria-checked={environment === option.value}
          className={environment === option.value ? "active" : ""} disabled={option.disabled}
          title={option.disabled ? "Production unlocks after your Go Live request is approved." : undefined}
          onClick={() => setEnvironment(option.value)}>
          <span className="dot" style={{ width: 7, height: 7, borderRadius: 9, background: option.value === "SANDBOX" ? "var(--p-sandbox)" : "var(--p-live)" }} />
          {option.label}
        </button>
      ))}
    </div>
  );
}

function UserMenu() {
  const { me, logout } = usePortal();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (event: MouseEvent) => { if (!ref.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  if (!me) return null;
  const initials = me.user.full_name.split(/\s+/).map((part) => part[0]).slice(0, 2).join("").toUpperCase();
  return (
    <div className="p-dropdown" ref={ref}>
      <button className="p-btn ghost" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="menu">
        <span className="p-logo" style={{ width: 26, height: 26, fontSize: 11 }}>{initials}</span>
        <span className="p-hide-mobile">{me.user.full_name}</span>
      </button>
      {open && (
        <div className="p-menu" role="menu">
          <div style={{ padding: "8px 10px" }}>
            <div style={{ fontWeight: 600 }}>{me.partner.company_name}</div>
            <div className="p-small p-muted">{me.user.email} · {me.user.role_name}</div>
          </div>
          <div className="p-divider" style={{ margin: "4px 0" }} />
          <button role="menuitem" onClick={() => { setOpen(false); navigate("/partner/settings"); }}><Settings size={14} />Settings</button>
          <button role="menuitem" onClick={async () => { await logout(); navigate("/partner/login", { replace: true }); }}><LogOut size={14} />Sign out</button>
        </div>
      )}
    </div>
  );
}

export default function PortalLayout() {
  const { me, loading, mfaPending, environment, can } = usePortal();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("kyc-portal-sidebar") === "collapsed");
  const [mobileOpen, setMobileOpen] = useState(false);
  useEffect(() => { setMobileOpen(false); }, [location.pathname]);

  if (loading) return <PortalFrame><div className="p-auth"><Spinner /></div></PortalFrame>;
  if (!me) return <Navigate to={mfaPending ? "/partner/login?step=mfa" : "/partner/login"} replace state={{ from: location.pathname }} />;
  const active = me.partner.status === "ACTIVE";
  const toggle = () => {
    localStorage.setItem("kyc-portal-sidebar", collapsed ? "expanded" : "collapsed");
    setCollapsed(!collapsed);
  };

  return (
    <PortalFrame>
      <div className="p-shell">
        <aside className={`p-sidebar ${collapsed ? "collapsed" : ""} ${mobileOpen ? "mobile-open" : ""}`} aria-label="Partner portal navigation">
          <div className="p-sidebar-head">
            <span className="p-logo">K</span>
            <span className="p-brand">KYC Partners<small>{me.partner.company_name}</small></span>
          </div>
          <nav className="p-nav">
            {NAV.map((group) => {
              const items = group.items.filter((item) => AVAILABLE_ROUTES.has(item.to) && (!item.permission || can(item.permission)) && (!item.activeOnly || active));
              if (!items.length) return null;
              return (
                <div key={group.section}>
                  <div className="p-nav-section">{group.section}</div>
                  {items.map((item) => (
                    <NavLink key={item.to} to={item.to} end={item.to === "/partner"} className={({ isActive }) => `p-nav-link ${isActive ? "active" : ""}`} title={collapsed ? item.label : undefined}>
                      <span className={`p-nav-icon tone-${item.tone}`}><item.icon size={18} strokeWidth={2.25} /></span><span className="p-nav-label">{item.label}</span>
                    </NavLink>
                  ))}
                </div>
              );
            })}
          </nav>
          <div className="p-sidebar-foot">
            <button className="p-btn ghost block p-hide-mobile" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
              {collapsed ? <ChevronsRight size={16} /> : <><ChevronsLeft size={16} /><span className="p-nav-label">Collapse</span></>}
            </button>
          </div>
        </aside>
        <div className="p-main">
          <div className={`p-env-strip ${environment === "PRODUCTION" ? "live" : ""}`} />
          <header className="p-topbar">
            <button className="p-btn ghost icon p-mobile-toggle" onClick={() => setMobileOpen(!mobileOpen)} aria-label="Open navigation"><Menu size={18} /></button>
            {active && <EnvironmentSelector />}
            <span className="p-hide-mobile"><EnvBadge environment={environment} /></span>
            {environment === "SANDBOX" && active && <span className="p-small p-muted p-hide-mobile">Test data only. Results are synthetic or simulated.</span>}
            <span className="spacer" />
            <ThemeToggle />
            <UserMenu />
          </header>
          <main className="p-content"><Outlet /></main>
        </div>
      </div>
    </PortalFrame>
  );
}

