import { useState } from "react";
import { Link } from "react-router-dom";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Activity, AlertTriangle, CheckCircle2, Clock, FlaskConical, Gauge, KeyRound, Send, Settings2, XCircle } from "lucide-react";
import { get } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import type { ActivityItem, Dashboard } from "../types";
import { Alert, Empty, ErrorAlert, Loading, PageHead, StatTile } from "../components/ui";
import { number, percent, relative } from "../format";

const PALETTE = ["var(--p-accent)", "var(--p-success)", "var(--p-warning)", "#b06cff", "#38bdf8", "var(--p-danger)"];
const tooltip = { contentStyle: { background: "var(--p-surface)", border: "1px solid var(--p-border)", borderRadius: 8, color: "var(--p-text)", fontSize: 12 } };
const axis = { stroke: "var(--p-faint)", fontSize: 11, tickLine: false, axisLine: false };

function activityIcon(item: ActivityItem) {
  if (item.type === "api_error") return <XCircle size={14} color="var(--p-danger)" />;
  if (item.type === "api_request") return <Send size={14} />;
  if (item.action.startsWith("API_KEY")) return <KeyRound size={14} />;
  if (item.action.startsWith("WEBHOOK")) return <Activity size={14} />;
  if (item.action.startsWith("TEST_")) return <FlaskConical size={14} />;
  return <Settings2 size={14} />;
}

export default function DashboardPage() {
  const { me, environment } = usePortal();
  const [range, setRange] = useState<"daily" | "weekly" | "monthly">("daily");
  const { data, error, loading, reload } = useAsync((signal) => get<Dashboard>("/api/partner/dashboard", { environment }, signal), [environment]);

  if (me && me.partner.status !== "ACTIVE") {
    return (
      <>
        <PageHead title={`Welcome, ${me.user.full_name.split(" ")[0]}`} description="Your partner application is being reviewed." />
        <Alert tone={me.partner.status === "REJECTED" ? "danger" : "warning"} title={`Application ${me.partner.status.toLowerCase()}`}>
          The sandbox, API keys and testing tools unlock once a platform administrator approves your company. <Link to="/partner/application">View application status</Link>
        </Alert>
      </>
    );
  }

  const stats = data?.stats;
  const quotaUsed = stats && stats.monthly_quota ? Math.min(stats.monthly_used / stats.monthly_quota, 1) : 0;
  const chart = data ? (range === "daily" ? data.charts.daily.map((row) => ({ label: row.date.slice(5), requests: row.requests, errors: row.errors }))
    : range === "weekly" ? data.charts.weekly.map((row) => ({ label: row.week_start.slice(5), requests: row.requests, errors: 0 }))
      : data.charts.monthly.map((row) => ({ label: row.month, requests: row.requests, errors: 0 }))) : [];
  const quiet = data && data.stats.total_requests === 0 && data.stats.test_verifications === 0;

  return (
    <>
      <PageHead title="Dashboard" description={`Last ${data?.period_days ?? 30} days in ${environment === "SANDBOX" ? "the sandbox" : "production"}.`}
        actions={<Link className="p-btn" to="/partner/docs">Read the docs</Link>} />
      <Notices />
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <div className="p-card"><Loading rows={5} /></div> : data && stats && (
        <div className="p-stack">
          {!data.environment_ready && <Alert tone="warning" title="Environment not available">This environment has not been provisioned for your company yet.</Alert>}
          {quiet && data.environment_ready && (
            <Alert tone="info" title="No traffic yet">
              Create a {environment === "SANDBOX" ? "sandbox" : "live"} API key and make your first request, or run a test in the playground. Usage appears here within seconds.
            </Alert>
          )}
          <div className="p-grid p-grid-4">
            <StatTile label="Total API requests" icon={<Send size={13} />} value={number(stats.total_requests)} />
            <StatTile label="Successful requests" icon={<CheckCircle2 size={13} />} value={number(stats.successful_requests)} hint={`Success rate ${percent(stats.success_rate)}`} />
            <StatTile label="Failed requests" icon={<XCircle size={13} />} value={number(stats.failed_requests)} />
            <StatTile label="Pending requests" icon={<Clock size={13} />} value={number(stats.pending_requests)} hint="Verification sessions in progress" />
            <StatTile label="Test verifications" icon={<FlaskConical size={13} />} value={number(stats.test_verifications)} hint={environment === "PRODUCTION" ? "Sandbox only" : undefined} />
            <StatTile label="Successful verifications" icon={<CheckCircle2 size={13} />} value={number(stats.successful_verifications)} />
            <StatTile label="API success rate" icon={<Activity size={13} />} value={percent(stats.success_rate)} />
            <div className="p-card p-stat">
              <div className="p-stat-label"><Gauge size={13} />Remaining monthly quota</div>
              <div className="p-stat-value">{number(stats.remaining_monthly_quota)}</div>
              <div className={`p-progress ${quotaUsed > 0.9 ? "danger" : quotaUsed > 0.75 ? "warn" : ""}`} style={{ marginTop: 8 }}><span style={{ width: `${quotaUsed * 100}%` }} /></div>
              <div className="p-stat-hint">{number(stats.monthly_used)} of {number(stats.monthly_quota)} used</div>
            </div>
          </div>

          <div className="p-card">
            <div className="p-card-head">
              <h2>API requests</h2>
              <div className="p-segment" role="tablist" aria-label="Range">
                {(["daily", "weekly", "monthly"] as const).map((value) => (
                  <button key={value} role="tab" aria-selected={range === value} className={range === value ? "active" : ""} onClick={() => setRange(value)}>{value[0].toUpperCase() + value.slice(1)}</button>
                ))}
              </div>
            </div>
            <div style={{ height: 260, padding: "16px 12px 8px 0" }}>
              <ResponsiveContainer>
                <AreaChart data={chart}>
                  <defs><linearGradient id="reqFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="var(--p-accent)" stopOpacity={0.35} /><stop offset="100%" stopColor="var(--p-accent)" stopOpacity={0} /></linearGradient></defs>
                  <CartesianGrid stroke="var(--p-border)" vertical={false} />
                  <XAxis dataKey="label" {...axis} minTickGap={16} />
                  <YAxis {...axis} allowDecimals={false} width={44} />
                  <Tooltip {...tooltip} />
                  <Area type="monotone" dataKey="requests" name="Requests" stroke="var(--p-accent)" fill="url(#reqFill)" strokeWidth={2} />
                  {range === "daily" && <Area type="monotone" dataKey="errors" name="Errors" stroke="var(--p-danger)" fill="transparent" strokeWidth={1.5} />}
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="p-grid p-grid-2">
            <div className="p-card">
              <div className="p-card-head"><h2>Verification types</h2></div>
              {data.charts.verification_types.length === 0 ? <Empty title="No verifications yet">Verification requests are grouped here by type.</Empty> : (
                <div style={{ height: 240, display: "flex", alignItems: "center" }}>
                  <ResponsiveContainer width="55%">
                    <PieChart><Pie data={data.charts.verification_types} dataKey="requests" nameKey="type" innerRadius={55} outerRadius={85} paddingAngle={2}>
                      {data.charts.verification_types.map((_, index) => <Cell key={index} fill={PALETTE[index % PALETTE.length]} />)}
                    </Pie><Tooltip {...tooltip} /></PieChart>
                  </ResponsiveContainer>
                  <ul style={{ listStyle: "none", padding: 0, margin: 0, flex: 1 }}>
                    {data.charts.verification_types.map((row, index) => (
                      <li key={row.type} className="p-between" style={{ padding: "4px 16px 4px 0" }}>
                        <span className="p-row"><span style={{ width: 8, height: 8, borderRadius: 2, background: PALETTE[index % PALETTE.length] }} />{row.type.replace("_", " ")}</span>
                        <strong>{number(row.requests)}</strong>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
            <div className="p-card">
              <div className="p-card-head"><h2>API errors</h2><Link to="/partner/logs?status=error" className="p-small">View logs</Link></div>
              {data.charts.errors.length === 0 ? <Empty title="No errors" icon={<CheckCircle2 size={32} />}>No failed requests in this period.</Empty> : (
                <div style={{ height: 240, padding: "12px 12px 8px 0" }}>
                  <ResponsiveContainer>
                    <BarChart data={data.charts.errors.map((row) => ({ label: `${row.status_code} ${row.error_code}`, count: row.count }))} layout="vertical">
                      <CartesianGrid stroke="var(--p-border)" horizontal={false} />
                      <XAxis type="number" {...axis} allowDecimals={false} />
                      <YAxis type="category" dataKey="label" {...axis} width={170} />
                      <Tooltip {...tooltip} />
                      <Bar dataKey="count" name="Errors" fill="var(--p-danger)" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </div>

          <div className="p-card">
            <div className="p-card-head"><h2>Recent activity</h2></div>
            {data.recent_activity.length === 0 ? <Empty title="No activity yet" icon={<AlertTriangle size={32} />}>Key changes, requests, webhook deliveries and errors appear here.</Empty> : (
              <ul className="p-timeline">
                {data.recent_activity.map((item, index) => (
                  <li key={`${item.at}-${index}`}>
                    <span className="icon">{activityIcon(item)}</span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{item.label}</div>
                      <div className="p-small p-faint">{item.actor ?? "system"}</div>
                    </div>
                    <span className="p-small p-faint" title={item.at}>{relative(item.at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </>
  );
}

interface Notice { id: string; severity: string; title: string; body: string }

/** Notices from the KYC platform team (maintenance, outages, billing). */
function Notices() {
  const notices = useAsync((signal) => get<{ items: Notice[] }>("/api/partner/announcements", {}, signal), []);
  if (!notices.data?.items.length) return null;
  return (
    <div className="p-notices">
      {notices.data.items.map((item) => (
        <Alert key={item.id} tone={item.severity === "CRITICAL" ? "danger" : item.severity === "WARNING" ? "warning" : "info"} title={item.title}>
          <span style={{ whiteSpace: "pre-wrap" }}>{item.body}</span>
        </Alert>
      ))}
    </div>
  );
}
