import { useEffect, useState, type ReactNode } from "react";
import { NavLink, Navigate, Outlet, useLocation } from "react-router-dom";
import { ChevronsLeft, ChevronsRight, Moon, Sun } from "lucide-react";
import { AVAILABLE_ROUTES, NAV } from "../nav";
import { usePortal } from "../usePortal";
import { Spinner } from "./ui";
import PortalHeader from "./PortalHeader";
import { KycBadge, KycMark } from "./KycMark";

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
            <span className="p-brand-mark"><KycBadge height={32} title="KYC" /><KycMark size={34} title="KYC" /></span>
            <span className="p-brand">Partners<small>{me.partner.company_name}</small></span>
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
          <PortalHeader onMenu={() => setMobileOpen(!mobileOpen)} />
          <main className="p-content"><Outlet /></main>
        </div>
      </div>
    </PortalFrame>
  );
}

