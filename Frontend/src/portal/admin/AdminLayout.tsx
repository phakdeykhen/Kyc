import { useCallback, useEffect, useState } from "react";
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { Bell, Building2, ClipboardList, LogOut, ScanFace } from "lucide-react";
import { get, post } from "../api";
import { PortalFrame, ThemeToggle } from "../components/PortalLayout";
import { Spinner } from "../components/ui";
import { ADMIN_NAV } from "./adminNav";
import { KycBadge, KycMark } from "../components/KycMark";

export interface AdminMe { id: string; email: string; full_name: string; two_factor_enabled: boolean }

const ICONS: Record<string, React.ReactNode> = { applications: <ClipboardList size={18} strokeWidth={2.25} />, partners: <Building2 size={18} strokeWidth={2.25} />, sessions: <ScanFace size={18} strokeWidth={2.25} />, notifications: <Bell size={18} strokeWidth={2.25} /> };

/** Superadmin console shell. Uses its own session cookie; partner sessions never reach it. */
export default function AdminLayout() {
  const [me, setMe] = useState<AdminMe | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "signed-out">("loading");
  const [unread, setUnread] = useState(0);
  const location = useLocation();
  const navigate = useNavigate();

  const load = useCallback(async () => {
    try {
      setMe(await get<AdminMe>("/api/admin/auth/me"));
      setState("ready");
      const inbox = await get<{ unread: number }>("/api/admin/notifications", { unread: true, limit: 1 });
      setUnread(inbox.unread);
    } catch {
      setState("signed-out");
    }
  }, []);
  useEffect(() => { load(); }, [load, location.pathname]);

  if (state === "loading") return <PortalFrame><div className="p-auth"><Spinner /></div></PortalFrame>;
  if (state === "signed-out" || !me) return <Navigate to="/admin/login" replace />;

  return (
    <PortalFrame>
      <div className="p-shell">
        <aside className="p-sidebar" aria-label="Superadmin navigation">
          <div className="p-sidebar-head"><span className="p-brand-mark"><KycBadge height={32} title="KYC" /><KycMark size={34} title="KYC" /></span><span className="p-brand">Platform<small>Superadmin</small></span></div>
          <nav className="p-nav">
            <div className="p-nav-section">Partners</div>
            {ADMIN_NAV.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.to === "/admin"} className={({ isActive }) => `p-nav-link ${isActive ? "active" : ""}`}>
                <span className={`p-nav-icon tone-${item.tone}`}>{ICONS[item.icon]}</span><span className="p-nav-label">{item.label}</span>
                {item.icon === "notifications" && unread > 0 && <span className="p-badge warning" style={{ marginLeft: "auto" }}>{unread}</span>}
              </NavLink>
            ))}
          </nav>
        </aside>
        <div className="p-main">
          <header className="p-topbar">
            <strong>Platform administration</strong>
            <span className="spacer" />
            <ThemeToggle />
            <span className="p-small p-muted p-hide-mobile">{me.email}</span>
            <button className="p-btn ghost" onClick={async () => { try { await post("/api/admin/auth/logout"); } finally { navigate("/admin/login", { replace: true }); } }}><LogOut size={14} />Sign out</button>
          </header>
          <main className="p-content"><Outlet context={{ me, reloadInbox: load }} /></main>
        </div>
      </div>
    </PortalFrame>
  );
}
