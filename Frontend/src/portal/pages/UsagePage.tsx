import { useState, type ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { CalendarDays, Gauge, Timer } from "lucide-react";
import { get } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { Alert, Empty, EnvBadge, ErrorAlert, Loading, PageHead } from "../components/ui";
import { dateTime, humanize, number, percent, serviceLabel } from "../format";

interface Meter { used: number; limit: number | null; remaining: number | null; ratio: number | null; resets_at: string }
interface Usage {
  environment: string;
  quota: { monthly_quota: number; daily_limit: number; requests_per_minute: number; allowed_services: string[]; updated_at: string } | null;
  consumption: { month: Meter; today: Meter };
  services: { service: string; requests: number; successes: number; errors: number; this_month: number }[];
  charts: {
    daily: { date: string; requests: number; successes: number; errors: number }[];
    weekly: { week_start: string; requests: number }[];
    monthly: { month: string; requests: number }[];
  };
}

const tooltip = { contentStyle: { background: "var(--p-surface)", border: "1px solid var(--p-border)", borderRadius: 8, color: "var(--p-text)", fontSize: 12 } };
const axis = { stroke: "var(--p-faint)", fontSize: 11, tickLine: false, axisLine: false };
const ALL_SERVICES = ["OCR", "MRZ", "FACE_MATCH", "LIVENESS", "NFC", "FACE_RECOGNITION"];

function QuotaMeter({ title, icon, meter }: { title: string; icon: ReactNode; meter: Meter }) {
  const ratio = meter.ratio ?? 0;
  return (
    <div className="p-card p-stat">
      <div className="p-stat-label">{icon}{title}</div>
      <div className="p-stat-value">{number(meter.used)}<span className="p-muted" style={{ fontSize: 14, fontWeight: 400 }}> / {meter.limit === null ? "—" : number(meter.limit)}</span></div>
      <div className={`p-progress ${ratio > 0.9 ? "danger" : ratio > 0.75 ? "warn" : ""}`} style={{ marginTop: 8 }}><span style={{ width: `${ratio * 100}%` }} /></div>
      <div className="p-stat-hint">{meter.remaining === null ? "No quota set" : `${number(meter.remaining)} left`} · resets {dateTime(meter.resets_at)}</div>
    </div>
  );
}

export default function UsagePage() {
  const { environment } = usePortal();
  const [range, setRange] = useState<"daily" | "weekly" | "monthly">("daily");
  const usage = useAsync((signal) => get<Usage>("/api/partner/usage", { environment }, signal), [environment]);
  const data = usage.data;
  const chart = !data ? [] : range === "daily" ? data.charts.daily.map((item) => ({ label: item.date.slice(5), successes: item.successes, errors: item.errors }))
    : range === "weekly" ? data.charts.weekly.map((item) => ({ label: item.week_start.slice(5), requests: item.requests }))
      : data.charts.monthly.map((item) => ({ label: item.month, requests: item.requests }));
  const month = data?.consumption.month;

  return (
    <div className="p-stack" style={{ gap: 20 }}>
      <PageHead title="Usage & quotas" description={<>Requests counted for the <EnvBadge environment={environment} /> environment. Quotas are set by the platform; contact support to change them.</>} />
      {usage.loading && !data ? <Loading rows={4} /> : usage.error ? <ErrorAlert error={usage.error} onRetry={usage.reload} /> : data && (
        <>
          {!data.quota && <Alert tone="info" title="This environment is not available yet">Usage appears here once the environment is provisioned.</Alert>}
          {month?.ratio !== null && month?.ratio !== undefined && month.ratio >= 0.8 && (
            <Alert tone={month.ratio >= 1 ? "danger" : "warning"} title={month.ratio >= 1 ? "Monthly quota reached" : "Approaching the monthly quota"}>
              {month.ratio >= 1 ? "API calls are refused with 429 MONTHLY_QUOTA_EXCEEDED until the quota resets or is raised." : `${percent(month.ratio)} of this month's quota is used.`}
            </Alert>
          )}
          <div className="p-grid p-grid-3">
            <QuotaMeter title="This month" icon={<CalendarDays size={13} />} meter={data.consumption.month} />
            <QuotaMeter title="Today (UTC)" icon={<Gauge size={13} />} meter={data.consumption.today} />
            <div className="p-card p-stat">
              <div className="p-stat-label"><Timer size={13} />Rate limit</div>
              <div className="p-stat-value">{data.quota ? number(data.quota.requests_per_minute) : "—"}<span className="p-muted" style={{ fontSize: 14, fontWeight: 400 }}> req/min</span></div>
              <div className="p-stat-hint">Per API key, capped at this value. Exceeding it returns 429 with Retry-After.</div>
            </div>
          </div>
          <div className="p-card p-card-pad">
            <div className="p-row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
              <strong>Requests</strong>
              <div className="p-segment">
                {(["daily", "weekly", "monthly"] as const).map((item) => <button key={item} className={range === item ? "active" : ""} onClick={() => setRange(item)}>{humanize(item)}</button>)}
              </div>
            </div>
            <div style={{ height: 260 }}>
              <ResponsiveContainer>
                <BarChart data={chart}>
                  <CartesianGrid stroke="var(--p-border)" vertical={false} />
                  <XAxis dataKey="label" {...axis} />
                  <YAxis allowDecimals={false} {...axis} width={40} />
                  <Tooltip {...tooltip} cursor={{ fill: "var(--p-raised)" }} />
                  {range === "daily" ? <>
                    <Bar dataKey="successes" name="Successful" stackId="a" fill="var(--p-success)" />
                    <Bar dataKey="errors" name="Failed" stackId="a" fill="var(--p-danger)" radius={[3, 3, 0, 0]} />
                  </> : <Bar dataKey="requests" name="Requests" fill="var(--p-accent)" radius={[3, 3, 0, 0]} />}
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <div className="p-grid p-grid-2">
            <div className="p-card">
              <div className="p-card-pad"><strong>By service (last 30 days)</strong></div>
              {!data.services.length ? <Empty title="No requests yet">Make a call with a sandbox key to see usage by service.</Empty> : (
                <div className="p-table-wrap">
                  <table className="p-table">
                    <thead><tr><th>Service</th><th>This month</th><th>30 days</th><th>Failed</th></tr></thead>
                    <tbody>{data.services.map((item) => (
                      <tr key={item.service}><td>{serviceLabel(item.service)}</td><td>{number(item.this_month)}</td><td>{number(item.requests)}</td><td>{number(item.errors)}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
            </div>
            <div className="p-card p-card-pad">
              <strong>Plan limits</strong>
              {data.quota ? (
                <dl className="p-kv" style={{ marginTop: 12 }}>
                  <dt>Monthly quota</dt><dd>{number(data.quota.monthly_quota)} requests</dd>
                  <dt>Daily limit</dt><dd>{number(data.quota.daily_limit)} requests</dd>
                  <dt>Per minute</dt><dd>{number(data.quota.requests_per_minute)} per key</dd>
                  <dt>Services</dt><dd className="p-row" style={{ flexWrap: "wrap", gap: 6 }}>{ALL_SERVICES.map((item) => (
                    <span key={item} className={`p-badge ${data.quota?.allowed_services.includes(item) ? "success" : ""}`}>{serviceLabel(item)}{data.quota?.allowed_services.includes(item) ? "" : " · off"}</span>
                  ))}</dd>
                  <dt>Last changed</dt><dd>{dateTime(data.quota.updated_at)}</dd>
                </dl>
              ) : <p className="p-muted">No quota yet.</p>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
