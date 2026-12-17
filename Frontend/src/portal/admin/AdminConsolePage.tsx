import { useState } from "react";
import { Inbox, RefreshCw, Search } from "lucide-react";
import { get, post, put } from "../api";
import { useAsync } from "../useAsync";
import { Alert, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, StatTile, Empty } from "../components/ui";
import { number } from "../format";
import type { Column, ConsoleConfig, ConsoleResponse, Row } from "./consoleCells";

const TILE_TONES: Record<string, string> = { danger: "p-tile-danger", warning: "p-tile-warning" };

function RevokeKey({ row, onDone, onClose }: { row: Row; onDone: () => void; onClose: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await post(`/api/admin/console/keys/${row.id}/revoke`, { organization_id: row.organization_id, note: note.trim() });
      onDone();
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Revoke key" onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn danger" disabled={busy || note.trim().length < 3} onClick={submit}>{busy ? "Revoking…" : "Revoke now"}</button></>}>
      <ErrorAlert error={error} />
      <Alert tone="warning">
        <strong>{row.name}</strong> (<code>{row.key_prefix}…</code>) of {row.partner?.company_name} stops working immediately. The partner sees this in their activity log. This cannot be undone.
      </Alert>
      <Field label="Reason" required hint="Recorded in the partner's audit log.">
        <textarea className="p-input" rows={3} maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} placeholder="For example: secret found in a public repository." />
      </Field>
    </Modal>
  );
}

function EditLimits({ row, onDone, onClose }: { row: Row; onDone: () => void; onClose: () => void }) {
  const [values, setValues] = useState({ requests_per_minute: row.requests_per_minute, daily_limit: row.daily_limit, monthly_quota: row.monthly_quota });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (name: keyof typeof values) => (event: { target: { value: string } }) => setValues({ ...values, [name]: Number(event.target.value) });
  const valid = values.requests_per_minute >= 1 && values.daily_limit >= 0 && values.monthly_quota >= 0;
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await put(`/api/admin/partners/${row.partner.id}/quotas/${row.environment}`, { ...values, allowed_services: row.allowed_services });
      onDone();
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={`Limits · ${row.partner.company_name}`} onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={busy || !valid} onClick={submit}>{busy ? "Saving…" : "Save limits"}</button></>}>
      <ErrorAlert error={error} />
      <p className="p-small p-muted"><EnvBadge environment={row.environment} /> Applies from the partner's next API call and is recorded in their audit log.</p>
      <div className="p-stack">
        <Field label="Requests per minute" hint={row.defaults ? `Default ${number(row.defaults.requests_per_minute)}` : undefined}><input className="p-input" type="number" min={1} value={values.requests_per_minute} onChange={set("requests_per_minute")} /></Field>
        <Field label="Requests per day" hint={row.defaults ? `Default ${number(row.defaults.daily_limit)}` : undefined}><input className="p-input" type="number" min={0} value={values.daily_limit} onChange={set("daily_limit")} /></Field>
        <Field label="Requests per month" hint={row.defaults ? `Default ${number(row.defaults.monthly_quota)}` : undefined}><input className="p-input" type="number" min={0} value={values.monthly_quota} onChange={set("monthly_quota")} /></Field>
      </div>
    </Modal>
  );
}

/** One superadmin console view: summary tiles, filters and a table, driven by its config. */
export default function AdminConsolePage({ config }: { config: ConsoleConfig }) {
  const initial = Object.fromEntries((config.filters ?? []).map((filter) => [filter.name, filter.initial ?? ""]));
  const [filters, setFilters] = useState<Record<string, string>>(initial);
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [acting, setActing] = useState<Row | null>(null);
  const [done, setDone] = useState("");
  // An endpoint may carry fixed parameters (`/invoices?view=PAID`); they are merged with the filters.
  const [path, fixed = ""] = config.endpoint.split("?");
  const query = { ...Object.fromEntries(new URLSearchParams(fixed)), ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)),
    search: search || undefined, ...(config.paged ? { page, page_size: 50 } : {}) };
  const data = useAsync((signal) => get<ConsoleResponse>(path, query, signal), [path, JSON.stringify(query)]);
  const columns: Column[] = config.action ? [...config.columns, {
    label: "",
    cell: (row: Row) => config.action === "revoke-key"
      ? (row.status === "ACTIVE" && <button className="p-btn small danger" onClick={() => setActing(row)}>Revoke</button>)
      : <button className="p-btn small" onClick={() => setActing(row)}>Edit</button>,
  }] : config.columns;
  const finish = (message: string) => { setActing(null); setDone(message); data.reload(); };

  return (
    <>
      <PageHead title={config.title} description={config.description}
        actions={<button className="p-btn" onClick={data.reload} disabled={data.loading}><RefreshCw size={16} /> Refresh</button>} />
      {done && <Alert tone="success">{done}</Alert>}
      <ErrorAlert error={data.error} onRetry={data.reload} />
      {data.data?.summary && data.data.summary.length > 0 && (
        <div className="p-grid p-grid-4" style={{ marginBottom: 16 }}>
          {data.data.summary.map((tile) => (
            <div key={tile.label} className={tile.tone ? TILE_TONES[tile.tone] : undefined}>
              <StatTile label={tile.label} value={typeof tile.value === "number" ? number(tile.value) : (tile.value ?? "—")} hint={tile.hint ?? undefined} />
            </div>
          ))}
        </div>
      )}
      <div className="p-card">
        {(config.filters?.length || config.search) && (
          <div className="p-filters">
            {config.search && (
              <div className="p-row" style={{ flex: "1 1 240px" }}>
                <Search size={16} aria-hidden="true" />
                <input className="p-input" placeholder={config.search} value={draft} aria-label={config.search}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Enter") { setPage(1); setSearch(draft.trim()); } }} />
              </div>
            )}
            {config.filters?.map((filter) => (
              <select key={filter.name} className="p-select" aria-label={filter.label} value={filters[filter.name]}
                onChange={(event) => { setPage(1); setFilters({ ...filters, [filter.name]: event.target.value }); }}>
                {filter.options.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
              </select>
            ))}
            {config.search && <button className="p-btn primary" onClick={() => { setPage(1); setSearch(draft.trim()); }}>Search</button>}
          </div>
        )}
        {data.loading && !data.data ? <Loading /> : data.data && (data.data.items.length === 0
          ? <Empty title="Nothing here yet" icon={<Inbox size={22} />}>{config.empty}</Empty>
          : (
            <>
              <div className="p-table-wrap">
                <table className="p-table">
                  <thead><tr>{columns.map((column, index) => <th key={index} style={column.width ? { width: column.width } : undefined}>{column.label}</th>)}</tr></thead>
                  <tbody>
                    {data.data.items.map((row, index) => (
                      <tr key={String(row.id ?? index)}>{columns.map((column, at) => <td key={at}>{column.cell(row)}</td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {config.paged && <Pagination page={data.data.page} pages={data.data.pages} total={data.data.total} onPage={setPage} />}
            </>
          ))}
        {config.note && <p className="p-small p-muted" style={{ marginTop: 12 }}>{config.note}</p>}
      </div>
      {acting && config.action === "revoke-key" && <RevokeKey row={acting} onClose={() => setActing(null)} onDone={() => finish(`${acting.name} was revoked.`)} />}
      {acting && config.action === "edit-limits" && <EditLimits row={acting} onClose={() => setActing(null)} onDone={() => finish(`Limits for ${acting.partner.company_name} saved.`)} />}
    </>
  );
}

