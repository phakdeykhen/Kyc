import { useState } from "react";
import { RefreshCw, ScrollText, Search } from "lucide-react";
import { get } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { CopyButton, Empty, EnvBadge, ErrorAlert, Loading, Modal, PageHead, Pagination } from "../components/ui";
import { dateTime, serviceLabel } from "../format";

interface LogEntry {
  id: string; request_id: string; environment: string; method: string; endpoint: string; status_code: number;
  response_time_ms: number; error_code: string | null; service: string | null; source: string; api_key_prefix: string | null;
  created_at: string;
}
interface LogDetail extends LogEntry { error_message: string | null; credential: string | null; client_network: string | null }
interface LogPage { total: number; page: number; page_size: number; items: LogEntry[]; endpoints: string[]; from: string; to: string }

const PAGE_SIZE = 50;
const today = () => new Date().toISOString().slice(0, 10);
const daysAgo = (days: number) => new Date(Date.now() - days * 86400000).toISOString().slice(0, 10);
const CREDENTIALS: Record<string, string> = { api_key: "API key", session_client_token: "Session client token", none: "None" };

function StatusCode({ code }: { code: number }) {
  return <span className={`p-badge ${code >= 500 ? "danger" : code >= 400 ? "warning" : "success"}`}>{code}</span>;
}

export default function LogsPage() {
  const { environment } = usePortal();
  const [filters, setFilters] = useState({ status: "", method: "", endpoint: "", request_id: "", from: daysAgo(6), to: today() });
  const [draft, setDraft] = useState(filters);
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const logs = useAsync((signal) => get<LogPage>("/api/partner/logs", {
    environment, page, page_size: PAGE_SIZE, status: filters.status || undefined, method: filters.method || undefined,
    endpoint: filters.endpoint.trim() || undefined, request_id: filters.request_id.trim() || undefined, from: filters.from, to: filters.to,
  }, signal), [environment, page, filters]);
  const detail = useAsync((signal) => open ? get<LogDetail>(`/api/partner/logs/${open}`, undefined, signal) : Promise.resolve(null), [open]);
  const apply = () => { setPage(1); setFilters(draft); };
  const set = (name: keyof typeof draft) => (event: { target: { value: string } }) => setDraft((current) => ({ ...current, [name]: event.target.value }));
  const validRequestId = !draft.request_id.trim() || /^[0-9a-f-]{36}$/i.test(draft.request_id.trim());

  return (
    <div className="p-stack" style={{ gap: 20 }}>
      <PageHead title="API logs" description={<>API calls in the <EnvBadge environment={environment} /> environment. Metadata only: no bodies, secrets, documents or biometrics.</>}
        actions={<button className="p-btn" onClick={logs.reload}><RefreshCw size={14} />Refresh</button>} />
      <div className="p-card">
        <form className="p-filters" onSubmit={(event) => { event.preventDefault(); if (validRequestId) apply(); }}>
          <input className="p-input" placeholder="Request ID" value={draft.request_id} onChange={set("request_id")} aria-label="Request ID" aria-invalid={!validRequestId} style={{ minWidth: 260 }} />
          <input className="p-input" placeholder="Endpoint contains…" value={draft.endpoint} onChange={set("endpoint")} list="log-endpoints" aria-label="Endpoint" />
          <datalist id="log-endpoints">{logs.data?.endpoints.map((item) => <option key={item} value={item} />)}</datalist>
          <select className="p-select" value={draft.status} onChange={set("status")} aria-label="Status">
            <option value="">Any status</option><option value="success">Successful</option><option value="error">Failed</option>
            <option value="2xx">2xx</option><option value="4xx">4xx</option><option value="5xx">5xx</option>
          </select>
          <select className="p-select" value={draft.method} onChange={set("method")} aria-label="Method">
            <option value="">Any method</option>{["GET", "POST", "PUT", "PATCH", "DELETE"].map((item) => <option key={item}>{item}</option>)}
          </select>
          <input className="p-input" type="date" value={draft.from} max={draft.to} onChange={set("from")} aria-label="From" />
          <input className="p-input" type="date" value={draft.to} min={draft.from} max={today()} onChange={set("to")} aria-label="To" />
          <button className="p-btn primary" type="submit" disabled={!validRequestId}><Search size={14} />Search</button>
        </form>
        {logs.loading && !logs.data ? <Loading rows={6} /> : logs.error ? <div className="p-card-pad"><ErrorAlert error={logs.error} onRetry={logs.reload} /></div> : !logs.data?.items.length ? (
          <Empty title="No requests found" icon={<ScrollText size={32} />}>Calls made with your API keys appear here within seconds. Try a wider date range or fewer filters.</Empty>
        ) : (
          <>
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Time</th><th>Method</th><th>Endpoint</th><th>Status</th><th>Latency</th><th>Error</th><th>Key</th></tr></thead>
                <tbody>
                  {logs.data.items.map((item) => (
                    <tr key={item.id} onClick={() => setOpen(item.id)} style={{ cursor: "pointer" }}>
                      <td className="p-small" style={{ whiteSpace: "nowrap" }}>{dateTime(item.created_at)}</td>
                      <td><code>{item.method}</code></td>
                      <td className="p-small"><code>{item.endpoint}</code></td>
                      <td><StatusCode code={item.status_code} /></td>
                      <td className="p-small">{item.response_time_ms} ms</td>
                      <td className="p-small">{item.error_code ?? "—"}</td>
                      <td className="p-small">{item.api_key_prefix ? <code>{item.api_key_prefix}…</code> : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={logs.data.page} pages={Math.ceil(logs.data.total / PAGE_SIZE)} total={logs.data.total} onPage={setPage} />
          </>
        )}
      </div>
      <p className="p-small p-muted">Logs are kept for a limited period and then deleted automatically. Quote the request ID when you contact support.</p>
      {open && (
        <Modal title="Request details" onClose={() => setOpen(null)} wide>
          {detail.loading ? <Loading rows={4} /> : detail.error ? <ErrorAlert error={detail.error} /> : detail.data && (
            <dl className="p-kv">
              <dt>Request ID</dt><dd className="p-row"><code>{detail.data.request_id}</code><CopyButton value={detail.data.request_id} /></dd>
              <dt>Time</dt><dd>{dateTime(detail.data.created_at)}</dd>
              <dt>Environment</dt><dd><EnvBadge environment={detail.data.environment as "SANDBOX" | "PRODUCTION"} /></dd>
              <dt>Request</dt><dd><code>{detail.data.method} {detail.data.endpoint}</code></dd>
              <dt>Status</dt><dd><StatusCode code={detail.data.status_code} /> {detail.data.error_message}</dd>
              <dt>Error code</dt><dd>{detail.data.error_code ?? "—"}</dd>
              <dt>Latency</dt><dd>{detail.data.response_time_ms} ms</dd>
              <dt>Service</dt><dd>{detail.data.service ? serviceLabel(detail.data.service) : "—"}</dd>
              <dt>Credential</dt><dd>{CREDENTIALS[detail.data.credential ?? "none"] ?? detail.data.credential}{detail.data.api_key_prefix && <> · <code>{detail.data.api_key_prefix}…</code></>}</dd>
              <dt>Client network</dt><dd>{detail.data.client_network ?? "—"}</dd>
            </dl>
          )}
        </Modal>
      )}
    </div>
  );
}
