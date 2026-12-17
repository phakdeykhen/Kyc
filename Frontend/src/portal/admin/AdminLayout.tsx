import { useCallback, useEffect, useState } from "react";
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { ChevronDown, LogOut } from "lucide-react";
import { get, post } from "../api";
import { PortalFrame, ThemeToggle } from "../components/PortalLayout";
import { Spinner } from "../components/ui";
import { ADMIN_NAV, adminGroupFor, type AdminNavGroup } from "./adminNav";
import { KycBadge, KycMark } from "../components/KycMark";

export interface AdminMe { id: string; email: string; full_name: string; two_factor_enabled: boolean }

/** One sidebar group: a single page is a plain link, several pages fold under a header. */
function NavGroup({ group, open, onToggle, unread }: { group: AdminNavGroup; open: boolean; onToggle: () => void; unread: number }) {
  const Icon = group.icon;
  const icon = <span className={`p-nav-icon tone-${group.tone}`}><Icon size={18} strokeWidth={2.25} /></span>;
  const badge = (show: boolean) => show && unread > 0 && <span className="p-badge warning" style={{ marginLeft: "auto" }}>{unread}</span>;
  if (group.items.length === 1) {
    const item = group.items[0];
    return <NavLink to={item.to} end className={({ isActive }) => `p-nav-link ${isActive ? "active" : ""}`}>{icon}<span className="p-nav-label">{item.label}</span></NavLink>;
  }
  const hasInbox = group.items.some((item) => item.page === "inbox");
  return (
    <div className={`p-nav-group ${open ? "open" : ""}`}>
      <button type="button" className="p-nav-link p-nav-group-head" aria-expanded={open} onClick={onToggle}>
        {icon}<span className="p-nav-label">{group.label}</span>{!open && badge(hasInbox)}<ChevronDown size={16} className="p-nav-chevron" />
      </button>
      {open && (
        <div className="p-nav-sub">
          {group.items.map((item) => (
            <NavLink key={item.to} to={item.to} end className={({ isActive }) => `p-nav-sublink ${isActive ? "active" : ""} ${item.page ? "" : "planned"}`}>
              <span className="p-nav-label">{item.label}</span>
              {item.page ? badge(item.page === "inbox") : <span className="p-nav-soon">Soon</span>}
            </NavLink>
          ))}
        </div>
      )}
    </div>
  );
}

/** Superadmin console shell. Uses its own session cookie; partner sessions never reach it. */
export default function AdminLayout() {
  const [me, setMe] = useState<AdminMe | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "signed-out">("loading");
  const [unread, setUnread] = useState(0);
  const location = useLocation();
  const navigate = useNavigate();
  const activeGroup = adminGroupFor(location.pathname)?.id;
  const [openGroups, setOpenGroups] = useState<Set<string>>(() => new Set(activeGroup ? [activeGroup] : []));
  useEffect(() => { if (activeGroup) setOpenGroups((current) => current.has(activeGroup) ? current : new Set(current).add(activeGroup)); }, [activeGroup]);
  const toggle = (id: string) => setOpenGroups((current) => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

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
            {ADMIN_NAV.map((group) => <NavGroup key={group.id} group={group} open={openGroups.has(group.id)} onToggle={() => toggle(group.id)} unread={unread} />)}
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
