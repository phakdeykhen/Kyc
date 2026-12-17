import { Link } from "react-router-dom";
import { Building2, ClipboardList, Hourglass, Rocket, ScanFace, UserCheck } from "lucide-react";
import { get } from "../api";
import { useAsync } from "../useAsync";
import type { Paged } from "../types";
import { ErrorAlert, Loading, PageHead, StatTile } from "../components/ui";
import { number } from "../format";

interface Counts {
  partners: number; active: number; pending: number; suspended: number;
  registrations: number; goLive: number;
  sessions: number; inProgress: number; manualReview: number;
}

const total = (page: Paged<unknown>) => page.total;

/** Platform-wide figures, read from the list endpoints (one row each, only the totals are used). */
async function loadCounts(signal: AbortSignal): Promise<Counts> {
  const one = { page_size: 1 };
  const [partners, active, pending, suspended, registrations, submitted, underReview, sessions] = await Promise.all([
    get<Paged<unknown>>("/api/admin/partners", one, signal),
    get<Paged<unknown>>("/api/admin/partners", { ...one, status: "ACTIVE" }, signal),
    get<Paged<unknown>>("/api/admin/partners", { ...one, status: "PENDING" }, signal),
    get<Paged<unknown>>("/api/admin/partners", { ...one, status: "SUSPENDED" }, signal),
    get<Paged<unknown>>("/api/admin/applications", { ...one, status: "PENDING" }, signal),
    get<Paged<unknown>>("/api/admin/go-live", { ...one, status: "SUBMITTED" }, signal),
    get<Paged<unknown>>("/api/admin/go-live", { ...one, status: "UNDER_REVIEW" }, signal),
    get<Paged<unknown> & { counts: { active: number; manual_review: number } }>("/api/admin/sessions", one, signal),
  ]);
  return {
    partners: total(partners), active: total(active), pending: total(pending), suspended: total(suspended),
    registrations: total(registrations), goLive: total(submitted) + total(underReview),
    sessions: total(sessions), inProgress: sessions.counts.active, manualReview: sessions.counts.manual_review,
  };
}

export default function AdminOverviewPage() {
  const { data, error, loading, reload } = useAsync(loadCounts, []);
  const todo = data ? [
    { count: data.registrations, label: "partner registrations to review", to: "/admin/partners/registrations" },
    { count: data.goLive, label: "production (go-live) requests to review", to: "/admin/apps/environments" },
    { count: data.manualReview, label: "verifications waiting for manual review", to: "/admin/kyc/review" },
  ].filter((row) => row.count > 0) : [];

  return (
    <>
      <PageHead title="Overview" description="Partners, verification volume and the work waiting for a superadmin." />
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (
        <>
          <div className="p-grid p-grid-4" style={{ marginBottom: 16 }}>
            <StatTile icon={<Building2 size={16} />} label="Partners" value={number(data.partners)} hint={`${number(data.active)} active · ${number(data.suspended)} suspended`} />
            <StatTile icon={<ClipboardList size={16} />} label="Pending registrations" value={number(data.registrations)} hint={<Link to="/admin/partners/registrations">Review</Link>} />
            <StatTile icon={<Rocket size={16} />} label="Go-live requests" value={number(data.goLive)} hint={<Link to="/admin/apps/environments">Review</Link>} />
            <StatTile icon={<ScanFace size={16} />} label="Verification sessions" value={number(data.sessions)} hint="All partners, sandbox and production" />
          </div>
          <div className="p-grid p-grid-2" style={{ marginBottom: 16 }}>
            <StatTile icon={<Hourglass size={16} />} label="Verifications in progress" value={number(data.inProgress)} />
            <StatTile icon={<UserCheck size={16} />} label="Waiting for manual review" value={number(data.manualReview)} hint={<Link to="/admin/kyc/review">Open queue</Link>} />
          </div>
          <div className="p-card">
            <h3 style={{ marginBottom: 8 }}>Needs attention</h3>
            {todo.length === 0 ? <p className="p-muted">Nothing is waiting for review.</p> : (
              <ul className="p-timeline">
                {todo.map((row) => (
                  <li key={row.to}><div style={{ flex: 1 }}><strong>{number(row.count)}</strong> {row.label}</div><Link className="p-btn small" to={row.to}>Open</Link></li>
                ))}
              </ul>
            )}
            <p className="p-small p-faint" style={{ marginTop: 12 }}>Revenue, API call volume and system health will appear here once billing and monitoring are added.</p>
          </div>
        </>
      )}
    </>
  );
}
