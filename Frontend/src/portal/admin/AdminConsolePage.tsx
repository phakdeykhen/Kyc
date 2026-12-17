import { useState } from "react";
import { Inbox, Plus, RefreshCw, Search } from "lucide-react";
import { get, post, put } from "../api";
import { useAsync } from "../useAsync";
import { Alert, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, StatTile, Empty } from "../components/ui";
import { number } from "../format";
import type { Column, ConsoleConfig, ConsoleResponse, FormField, FormSpec, Row } from "./consoleCells";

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

const resolve = <T,>(value: T | ((row?: Row) => T), row?: Row): T => (typeof value === "function" ? (value as (row?: Row) => T)(row) : value);

function PartnerSelect({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const list = useAsync((signal) => get<{ items: { id: string; company_name: string }[] }>("/api/admin/partners", { status: "ACTIVE", page_size: 100 }, signal), []);
  return (
    <select className="p-select" value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">All partners</option>
      {list.data?.items.map((partner) => <option key={partner.id} value={partner.id}>{partner.company_name}</option>)}
    </select>
  );
}

function FormInput({ field, value, onChange }: { field: FormField; value: unknown; onChange: (value: unknown) => void }) {
  const common = { className: "p-input", required: field.required, placeholder: field.placeholder };
  switch (field.type) {
    case "textarea":
      return <textarea {...common} rows={field.rows ?? 4} maxLength={field.maxLength} value={String(value ?? "")} onChange={(event) => onChange(event.target.value)} />;
    case "number":
      return <input {...common} type="number" min={field.min} max={field.max} value={value === null || value === undefined ? "" : String(value)}
        onChange={(event) => onChange(event.target.value === "" ? null : Number(event.target.value))} />;
    case "money":
      // Stored in cents, typed in whole currency units.
      return <input {...common} type="number" min={0} step="0.01" value={typeof value === "number" ? String(value / 100) : ""}
        onChange={(event) => onChange(event.target.value === "" ? null : Math.round(Number(event.target.value) * 100))} />;
    case "select":
      return (
        <select className="p-select" value={String(value ?? "")} onChange={(event) => onChange(event.target.value)}>
          {field.options?.map(([option, name]) => <option key={option} value={option}>{name}</option>)}
        </select>
      );
    case "checkbox":
      return <label className="p-row"><input type="checkbox" checked={Boolean(value)} onChange={(event) => onChange(event.target.checked)} /> {field.hint}</label>;
    case "partner":
      return <PartnerSelect value={String(value ?? "")} onChange={onChange} />;
    default:
      return <input {...common} maxLength={field.maxLength} value={String(value ?? "")} onChange={(event) => onChange(event.target.value)} />;
  }
}

function FormModal({ spec, row, onDone, onClose }: { spec: FormSpec; row?: Row; onDone: (message: string) => void; onClose: () => void }) {
  const [values, setValues] = useState<Row>(() => spec.initial?.(row) ?? {});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const shown = spec.fields.filter((field) => !field.when || field.when(values));
  const missing = shown.some((field) => field.required && (values[field.name] === undefined || values[field.name] === null || String(values[field.name]).trim() === ""));
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      // Blank optional values are sent as null, and hidden fields are left out.
      const body = Object.fromEntries(shown.map((field) => {
        const value = values[field.name];
        return [field.name, typeof value === "string" ? (value.trim() || null) : value ?? null];
      }));
      const endpoint = resolve(spec.endpoint, row);
      await (spec.method === "put" ? put(endpoint, body) : post(endpoint, body));
      onDone(typeof spec.success === "function" ? spec.success(values, row) : spec.success);
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const intro = spec.intro === undefined ? null : resolve(spec.intro, row);
  return (
    <Modal wide={Boolean(spec.preview) || spec.fields.some((field) => field.type === "textarea")} title={resolve(spec.title, row)} onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button>
        <button className={`p-btn ${spec.danger ? "danger" : "primary"}`} disabled={busy || missing} onClick={submit}>{busy ? "Saving…" : spec.submitLabel ?? "Save"}</button></>}>
      <ErrorAlert error={error} />
      {intro && <Alert tone={spec.danger ? "warning" : "info"}>{intro}</Alert>}
      <div className="p-stack">
        {shown.map((field) => field.type === "checkbox"
          ? <div key={field.name}><FormInput field={field} value={values[field.name]} onChange={(value) => setValues({ ...values, [field.name]: value })} /></div>
          : (
            <Field key={field.name} label={field.label} required={field.required} hint={field.hint} custom={field.type === "partner"}>
              <FormInput field={field} value={values[field.name]} onChange={(value) => setValues({ ...values, [field.name]: value })} />
            </Field>
          ))}
      </div>
      {spec.preview && <div className="p-form-preview">{spec.preview(values, row)}</div>}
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
  const [form, setForm] = useState<{ spec: FormSpec; row?: Row } | null>(null);
  const [done, setDone] = useState("");
  // An endpoint may carry fixed parameters (`/invoices?view=PAID`); they are merged with the filters.
  const [path, fixed = ""] = config.endpoint.split("?");
  const query = { ...Object.fromEntries(new URLSearchParams(fixed)), ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)),
    search: search || undefined, ...(config.paged ? { page, page_size: 50 } : {}) };
  const data = useAsync((signal) => get<ConsoleResponse>(path, query, signal), [path, JSON.stringify(query)]);
  const rowActions = config.rowActions ?? [];
  const withActions: Column[] = rowActions.length ? [...config.columns, {
    label: "",
    cell: (row: Row) => (
      <span className="p-row" style={{ gap: 6, flexWrap: "nowrap" }}>
        {rowActions.filter((spec) => !spec.show || spec.show(row)).map((spec) => (
          <button key={spec.button} className={`p-btn small ${spec.danger ? "danger" : ""}`} onClick={() => setForm({ spec, row })}>{spec.button}</button>
        ))}
      </span>
    ),
  }] : config.columns;
  const columns: Column[] = config.action ? [...withActions, {
    label: "",
    cell: (row: Row) => config.action === "revoke-key"
      ? (row.status === "ACTIVE" && <button className="p-btn small danger" onClick={() => setActing(row)}>Revoke</button>)
      : <button className="p-btn small" onClick={() => setActing(row)}>Edit</button>,
  }] : withActions;
  const finish = (message: string) => { setActing(null); setDone(message); data.reload(); };

  return (
    <>
      <PageHead title={config.title} description={config.description}
        actions={<>
          <button className="p-btn" onClick={data.reload} disabled={data.loading}><RefreshCw size={16} /> Refresh</button>
          {config.create && <button className="p-btn primary" onClick={() => setForm({ spec: config.create! })}><Plus size={16} /> {config.create.button}</button>}
        </>} />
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
      {form && <FormModal spec={form.spec} row={form.row} onClose={() => setForm(null)} onDone={(message) => { setForm(null); finish(message); }} />}
      {acting && config.action === "revoke-key" && <RevokeKey row={acting} onClose={() => setActing(null)} onDone={() => finish(`${acting.name} was revoked.`)} />}
      {acting && config.action === "edit-limits" && <EditLimits row={acting} onClose={() => setActing(null)} onDone={() => finish(`Limits for ${acting.partner.company_name} saved.`)} />}
    </>
  );
}

