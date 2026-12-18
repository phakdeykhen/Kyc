import { useState } from "react";
import { Activity, Fingerprint, ScanFace, ShieldAlert, Users } from "lucide-react";
import { get, post, put } from "../api";
import { useAsync } from "../useAsync";
import type { Environment } from "../types";
import { Alert, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, SimulatedBadge, Spinner, StatTile, StatusBadge } from "../components/ui";
import { dateTime, humanize, number } from "../format";

const BASE = "/api/admin/face-recognition";
export type FaceRecognitionView = "overview" | "enrollments" | "settings" | "logs" | "review";

interface Overview {
  window_days: number;
  totals: { enrolled_identities: number; enrolled_sandbox: number; enrolled_production: number; requests: number; matched: number; no_match: number;
    ambiguous: number; liveness_failed: number; poor_quality: number; manual_review: number; technical_error: number; review_queue: number; success_rate: number | null };
  settings: { enabled: boolean; production_enabled: boolean; version: number | null };
  production_readiness: { ready: boolean; reason_codes: string[] };
}
interface Enrollment {
  id: string; kyc_reference: string; kyc_status?: string; enrollment_status: string; has_template: boolean; environment: Environment; synthetic: boolean;
  consent: { granted_at: string | null; withdrawn_at: string | null; purpose: string | null; notice_version: string | null };
  enrolled_at: string | null; enrollment_expires_at: string | null; revoked_at?: string | null; deletion_requested_at?: string | null;
  partner: { id: string; company_name: string | null };
}
interface LogRow {
  id: string; request_id: string; partner: { id: string; company_name: string | null }; environment: Environment; source: string; timestamp: string;
  status: string; result_status: string | null; reason_codes: string[]; provider: string; processing_ms: number; error_code: string | null;
  audit_reference: string | null; simulated: boolean; scenario: string | null; review_status: string;
  match: { candidates_compared?: number; best_score?: number | null; margin?: number | null; policy?: string };
  liveness: { result?: string; reason_codes?: string[]; calibrated?: boolean }; settings_version: number | null;
  reviewed_by: string | null; reviewed_at: string | null; review_note: string | null;
}
type Settings = Record<string, unknown> & {
  enabled: boolean; production_enabled: boolean; approved_providers: string[]; active_provider: string; match_threshold: number; review_threshold: number;
  ambiguity_margin: number; liveness_required: boolean; liveness_moves: number; accept_uncalibrated_liveness_sandbox: boolean;
  accept_uncalibrated_liveness_production: boolean; min_face_pixels: number; min_brightness: number; max_brightness: number; min_sharpness: number;
  session_timeout_seconds: number; session_retention_days: number; sandbox_enrollment_days: number; manual_review_on_uncertain: boolean;
  manual_review_on_uncalibrated_liveness: boolean; voice_default_enabled: boolean; voice_khmer_preferred: boolean; voice_fallback_language: string;
  quick_check_partners: string[];
};
interface SettingsPayload {
  settings: Settings; version: number | null; defaults: Settings; providers: { id: string; label: string; description: string }[];
  history: { version: number; active: boolean; reason: string; updated_by: string; effective_at: string }[];
  production_readiness: { ready: boolean; reason_codes: string[] }; liveness_calibrated: boolean;
  partners: { id: string; company_name: string }[];
}
const RESULTS = ["MATCHED", "NO_MATCH", "AMBIGUOUS", "LIVENESS_FAILED", "POOR_QUALITY", "MANUAL_REVIEW", "TECHNICAL_ERROR"];
const errorText = (caught: unknown) => (caught as Error).message || "That did not work. Try again.";

function OverviewView() {
  const [environment, setEnvironment] = useState("");
  const data = useAsync((signal) => get<Overview>(`${BASE}/overview`, { environment: environment || undefined }, signal), [environment]);
  if (data.error) return <ErrorAlert error={data.error} onRetry={data.reload} />;
  if (!data.data) return <Loading />;
  const t = data.data.totals;
  return (
    <div className="p-stack" style={{ gap: 16 }}>
      <div className="p-row">
        <select className="p-input" style={{ width: 200 }} value={environment} onChange={(event) => setEnvironment(event.target.value)} aria-label="Environment">
          <option value="">All environments</option><option value="SANDBOX">Sandbox</option><option value="PRODUCTION">Production</option>
        </select>
        <span className="p-small p-muted">Last {data.data.window_days} days</span>
      </div>
      {!data.data.settings.enabled && <Alert tone="warning" title="Face recognition is switched off for every partner." />}
      <Alert tone={data.data.production_readiness.ready && data.data.settings.production_enabled ? "success" : "info"} title="Production">
        {data.data.settings.production_enabled ? "Enabled in settings. " : "Disabled in settings. "}
        Biometric release gate: {data.data.production_readiness.ready ? "ready" : `not ready (${data.data.production_readiness.reason_codes.map(humanize).join(", ") || "not configured"})`}.
      </Alert>
      <div className="p-grid p-grid-4">
        <StatTile icon={<Users size={14} />} label="Enrolled identities" value={number(t.enrolled_identities)} hint={`${number(t.enrolled_sandbox)} sandbox · ${number(t.enrolled_production)} production`} />
        <StatTile icon={<Activity size={14} />} label="Recognition requests" value={number(t.requests)} />
        <StatTile icon={<ScanFace size={14} />} label="Matches" value={number(t.matched)} hint={t.success_rate === null ? "No decisions yet" : `${(t.success_rate * 100).toFixed(1)}% success rate`} />
        <StatTile icon={<ShieldAlert size={14} />} label="Review queue" value={number(t.review_queue)} />
        <StatTile label="No match" value={number(t.no_match)} />
        <StatTile label="Ambiguous" value={number(t.ambiguous)} />
        <StatTile label="Liveness failures" value={number(t.liveness_failed)} />
        <StatTile label="Poor quality / errors" value={`${number(t.poor_quality)} / ${number(t.technical_error)}`} />
      </div>
    </div>
  );
}

function EnrollmentsView() {
  const [filters, setFilters] = useState({ environment: "", status: "", search: "" });
  const [draft, setDraft] = useState("");
  const [page, setPage] = useState(1);
  const [revoking, setRevoking] = useState<Enrollment | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const list = useAsync((signal) => get<{ items: Enrollment[]; total: number; pages: number; counts: Record<string, number> }>(`${BASE}/enrollments`, {
    environment: filters.environment || undefined, status: filters.status || undefined, search: filters.search || undefined, page, page_size: 50,
  }, signal), [filters, page]);
  const act = async (work: () => Promise<unknown>, done: string) => {
    setError("");
    try { await work(); setNotice(done); setRevoking(null); setReason(""); list.reload(); } catch (caught) { setError(errorText(caught)); }
  };
  return (
    <div className="p-stack" style={{ gap: 12 }}>
      <Alert tone="info">Enrollment metadata only. Raw biometric templates are never shown or exported.</Alert>
      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <ErrorAlert error={error} />}
      <div className="p-card">
        <div className="p-filters p-card-pad">
          <input className="p-input" placeholder="Search KYC reference" value={draft} onChange={(event) => setDraft(event.target.value)}
                 onKeyDown={(event) => { if (event.key === "Enter") { setPage(1); setFilters({ ...filters, search: draft.trim() }); } }} />
          <select className="p-input" value={filters.environment} onChange={(event) => { setPage(1); setFilters({ ...filters, environment: event.target.value }); }} aria-label="Environment">
            <option value="">All environments</option><option value="SANDBOX">Sandbox</option><option value="PRODUCTION">Production</option>
          </select>
          <select className="p-input" value={filters.status} onChange={(event) => { setPage(1); setFilters({ ...filters, status: event.target.value }); }} aria-label="Status">
            <option value="">Any status</option>
            {["ENROLLED", "ACTIVE", "NOT_ENROLLED", "REVOKED", "DELETION_REQUESTED", "DELETED", "EXPIRED"].map((item) => <option key={item} value={item}>{humanize(item)}</option>)}
          </select>
          <button className="p-btn" onClick={() => { setPage(1); setFilters({ ...filters, search: draft.trim() }); }}>Search</button>
        </div>
        {list.error ? <ErrorAlert error={list.error} onRetry={list.reload} /> : !list.data ? <Loading /> : list.data.items.length === 0 ? <Empty title="No enrollments" /> : (
          <>
            <div className="p-table-wrap"><table className="p-table">
              <thead><tr><th>KYC reference</th><th>Partner</th><th>Environment</th><th>Status</th><th>Consent</th><th>Enrolled</th><th>Expires</th><th /></tr></thead>
              <tbody>{list.data.items.map((row) => (
                <tr key={`${row.environment}-${row.id}`}>
                  <td><strong>{row.kyc_reference}</strong>{row.synthetic && <div className="p-small p-muted">Mock identity</div>}</td>
                  <td>{row.partner.company_name ?? "—"}</td>
                  <td><EnvBadge environment={row.environment} /></td>
                  <td><StatusBadge status={row.enrollment_status} /></td>
                  <td className="p-small">{row.consent.withdrawn_at ? `Withdrawn ${dateTime(row.consent.withdrawn_at)}` : row.consent.granted_at ? `Given ${dateTime(row.consent.granted_at)}` : "None"}
                    {row.consent.purpose && <div className="p-muted">{humanize(row.consent.purpose)}</div>}</td>
                  <td>{row.enrolled_at ? dateTime(row.enrolled_at) : "—"}</td>
                  <td>{row.enrollment_expires_at ? dateTime(row.enrollment_expires_at) : "—"}</td>
                  <td><div className="p-row" style={{ justifyContent: "flex-end" }}>
                    {(row.has_template || row.enrollment_status === "ACTIVE") && <button className="p-btn small danger" onClick={() => setRevoking(row)}>Revoke</button>}
                    {row.enrollment_status === "DELETION_REQUESTED" && (
                      <button className="p-btn small danger" onClick={() => act(() => post(`${BASE}/enrollments/${row.id}/complete-deletion`, { partner_id: row.partner.id }), "Deletion completed.")}>Complete deletion</button>
                    )}
                  </div></td>
                </tr>
              ))}</tbody>
            </table></div>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} onPage={setPage} />
          </>
        )}
      </div>
      {revoking && (
        <Modal title={`Revoke enrollment ${revoking.kyc_reference}`} onClose={() => setRevoking(null)}
               footer={<><button className="p-btn" onClick={() => setRevoking(null)}>Cancel</button>
                 <button className="p-btn danger" disabled={reason.trim().length < 5} onClick={() => act(() => post(`${BASE}/enrollments/${revoking.id}/revoke`,
                   { environment: revoking.environment, partner_id: revoking.partner.id, reason: reason.trim() }), "Enrollment revoked. The template was deleted.")}>Revoke</button></>}>
          <p>The template is destroyed and the person is excluded from every search. This cannot be undone; the person must enroll again with new consent.</p>
          <Field label="Reason" required><input className="p-input" value={reason} onChange={(event) => setReason(event.target.value)} /></Field>
        </Modal>
      )}
    </div>
  );
}

function SettingsView() {
  const data = useAsync((signal) => get<SettingsPayload>(`${BASE}/settings`, undefined, signal), []);
  const [draft, setDraft] = useState<Settings | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  if (data.error) return <ErrorAlert error={data.error} onRetry={data.reload} />;
  if (!data.data) return <Loading />;
  const values = draft ?? data.data.settings;
  const set = (name: keyof Settings, value: unknown) => setDraft({ ...values, [name]: value });
  const toggle = (name: keyof Settings, label: string, hint?: string) => (
    <label className="p-check"><input type="checkbox" checked={Boolean(values[name])} onChange={(event) => set(name, event.target.checked)} />
      <span>{label}{hint && <span className="p-small p-muted" style={{ display: "block" }}>{hint}</span>}</span></label>
  );
  const numeric = (name: keyof Settings, label: string, step = 1, hint?: string) => (
    <Field label={label} hint={hint}><input className="p-input" type="number" step={step} value={String(values[name])} onChange={(event) => set(name, Number(event.target.value))} /></Field>
  );
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const saved = await put<{ version: number }>(`${BASE}/settings`, { settings: values, reason: reason.trim() });
      setNotice(`Saved as version ${saved.version}.`);
      setDraft(null);
      setReason("");
      data.reload();
    } catch (caught) { setError(errorText(caught)); } finally { setBusy(false); }
  };
  return (
    <div className="p-stack" style={{ gap: 16 }}>
      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <ErrorAlert error={error} />}
      {!data.data.liveness_calibrated && (
        <Alert tone="warning" title="Liveness policy is not calibrated">Completed head-movement challenges are accepted only where allowed below; otherwise they go to manual review.</Alert>
      )}
      <div className="p-grid p-grid-2" style={{ alignItems: "start" }}>
        <div className="p-card p-card-pad p-stack" style={{ gap: 10 }}>
          <strong>Availability</strong>
          {toggle("enabled", "Face recognition enabled", "Turns the feature off for every partner and environment.")}
          {toggle("production_enabled", "Allow production recognition", data.data.production_readiness.ready ? "The biometric release gate is ready."
            : `Also needs the biometric release gate: ${data.data.production_readiness.reason_codes.map(humanize).join(", ") || "not configured"}.`)}
          <Field label="Active provider" custom>
            <select className="p-input" value={values.active_provider} onChange={(event) => set("active_provider", event.target.value)}>
              {data.data.providers.filter((item) => values.approved_providers.includes(item.id)).map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </Field>
          <div className="p-small p-muted">Approved providers: {values.approved_providers.join(", ")}</div>
          <strong style={{ marginTop: 8 }}>Matching</strong>
          <div className="p-form-grid">
            {numeric("match_threshold", "Match threshold", 0.001, "Cosine similarity needed to identify")}
            {numeric("review_threshold", "Review threshold", 0.001, "Between this and the match threshold: no automatic identification")}
            {numeric("ambiguity_margin", "Ambiguity margin", 0.001, "Minimum lead over the next candidate")}
          </div>
          {toggle("manual_review_on_uncertain", "Send uncertain matches to manual review", "Otherwise they are returned as ambiguous.")}
          {toggle("manual_review_on_uncalibrated_liveness", "Manual review for production matches with uncalibrated liveness")}
        </div>
        <div className="p-card p-card-pad p-stack" style={{ gap: 10 }}>
          <strong>Liveness and quality</strong>
          {toggle("liveness_required", "Require active liveness")}
          <div className="p-form-grid">
            {numeric("liveness_moves", "Head movements", 1)}
            {numeric("min_face_pixels", "Minimum face size (px)", 1)}
            {numeric("min_brightness", "Minimum brightness", 1)}
            {numeric("max_brightness", "Maximum brightness", 1)}
            {numeric("min_sharpness", "Minimum sharpness", 1)}
          </div>
          <fieldset className="p-stack" style={{ gap: 6, border: 0, padding: 0, margin: 0 }}>
            <legend className="p-small" style={{ fontWeight: 600 }}>Quick check partners (no head movement)</legend>
            <span className="p-small p-muted">
              For greeting only (a mart or reception saying "Welcome"): recognized in about a second. A photo or phone screen of a
              customer can pass, so never tick a partner that uses recognition for doors, payment or attendance. Results are labelled "Quick check".
            </span>
            {data.data.partners.length === 0 && <span className="p-small p-muted">No active partners yet.</span>}
            {data.data.partners.map((partner) => {
              const chosen = (values.quick_check_partners ?? []).includes(partner.id);
              return (
                <label key={partner.id} className="p-check">
                  <input type="checkbox" checked={chosen} onChange={() => set("quick_check_partners", chosen
                    ? values.quick_check_partners.filter((id) => id !== partner.id) : [...(values.quick_check_partners ?? []), partner.id])} />
                  <span>{partner.company_name}</span>
                </label>
              );
            })}
          </fieldset>
          {toggle("accept_uncalibrated_liveness_sandbox", "Sandbox: accept a completed uncalibrated challenge")}
          {toggle("accept_uncalibrated_liveness_production", "Production: accept a completed uncalibrated challenge")}
          <strong style={{ marginTop: 8 }}>Timeouts and retention</strong>
          <div className="p-form-grid">
            {numeric("session_timeout_seconds", "Session timeout (seconds)")}
            {numeric("session_retention_days", "Keep request logs (days)")}
            {numeric("sandbox_enrollment_days", "Sandbox enrollment lifetime (days)")}
          </div>
          <strong style={{ marginTop: 8 }}>Voice announcement</strong>
          {toggle("voice_default_enabled", "Voice on by default")}
          {toggle("voice_khmer_preferred", "Prefer Khmer text-to-speech when the device has it")}
          <Field label="Fallback language" custom>
            <select className="p-input" value={values.voice_fallback_language} onChange={(event) => set("voice_fallback_language", event.target.value)}>
              <option value="en-US">English (US)</option><option value="en-GB">English (UK)</option><option value="km-KH">Khmer only</option><option value="none">No fallback</option>
            </select>
          </Field>
        </div>
      </div>
      <div className="p-card p-card-pad p-stack" style={{ gap: 10 }}>
        <Field label="Reason for this change" required><input className="p-input" value={reason} onChange={(event) => setReason(event.target.value)} /></Field>
        <div className="p-row">
          <button className="p-btn primary" disabled={busy || reason.trim().length < 5} onClick={save}>{busy && <Spinner />}Save new version</button>
          <button className="p-btn" onClick={() => setDraft(null)} disabled={!draft}>Discard changes</button>
          <button className="p-btn ghost" onClick={() => setDraft({ ...data.data!.defaults })}>Load defaults</button>
        </div>
        {data.data.history.length > 0 && (
          <div className="p-table-wrap"><table className="p-table">
            <thead><tr><th>Version</th><th>Reason</th><th>By</th><th>When</th></tr></thead>
            <tbody>{data.data.history.map((item) => (
              <tr key={item.version}><td>v{item.version} {item.active && <StatusBadge status="CURRENT" />}</td><td>{item.reason}</td><td className="p-small">{item.updated_by}</td><td>{dateTime(item.effective_at)}</td></tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
    </div>
  );
}

function LogsTable({ rows, onReview }: { rows: LogRow[]; onReview?: (row: LogRow) => void }) {
  return (
    <div className="p-table-wrap"><table className="p-table">
      <thead><tr><th>Request</th><th>Partner</th><th>Environment</th><th>Time</th><th>Result</th><th>Provider</th><th>Duration</th><th>Error</th><th>Audit ref</th>{onReview && <th />}</tr></thead>
      <tbody>{rows.map((row) => (
        <tr key={row.id}>
          <td><strong>{row.request_id}</strong> {row.simulated && <SimulatedBadge />}<div className="p-small p-muted">{humanize(row.source)}{row.scenario ? ` · ${humanize(row.scenario)}` : ""}</div></td>
          <td>{row.partner.company_name ?? "—"}</td>
          <td><EnvBadge environment={row.environment} /></td>
          <td>{dateTime(row.timestamp)}</td>
          <td><StatusBadge status={row.result_status ?? row.status} />
            {row.match.best_score != null && <div className="p-small p-muted">score {row.match.best_score}{row.match.margin != null ? ` · margin ${row.match.margin}` : ""} · {row.match.candidates_compared} compared</div>}
            {row.reason_codes.length > 0 && <div className="p-small p-muted">{row.reason_codes.slice(0, 3).map(humanize).join(", ")}</div>}</td>
          <td className="p-small">{row.provider}</td>
          <td>{row.processing_ms ? `${row.processing_ms} ms` : "—"}</td>
          <td className="p-small">{row.error_code ?? "—"}</td>
          <td className="p-small"><code>{row.audit_reference?.slice(0, 8) ?? "—"}</code></td>
          {onReview && <td><button className="p-btn small" onClick={() => onReview(row)}>Review</button></td>}
        </tr>
      ))}</tbody>
    </table></div>
  );
}

function LogsView() {
  const [filters, setFilters] = useState({ environment: "", result_status: "", search: "" });
  const [draft, setDraft] = useState("");
  const [page, setPage] = useState(1);
  const list = useAsync((signal) => get<{ items: LogRow[]; total: number; pages: number }>(`${BASE}/logs`, {
    environment: filters.environment || undefined, result_status: filters.result_status || undefined, search: filters.search || undefined, page, page_size: 50,
  }, signal), [filters, page]);
  return (
    <div className="p-card">
      <div className="p-filters p-card-pad">
        <input className="p-input" placeholder="Request ID (FR-…)" value={draft} onChange={(event) => setDraft(event.target.value)}
               onKeyDown={(event) => { if (event.key === "Enter") { setPage(1); setFilters({ ...filters, search: draft.trim() }); } }} />
        <select className="p-input" value={filters.environment} onChange={(event) => { setPage(1); setFilters({ ...filters, environment: event.target.value }); }} aria-label="Environment">
          <option value="">All environments</option><option value="SANDBOX">Sandbox</option><option value="PRODUCTION">Production</option>
        </select>
        <select className="p-input" value={filters.result_status} onChange={(event) => { setPage(1); setFilters({ ...filters, result_status: event.target.value }); }} aria-label="Result">
          <option value="">Any result</option>{RESULTS.map((item) => <option key={item} value={item}>{humanize(item)}</option>)}
        </select>
      </div>
      <p className="p-small p-muted p-card-pad" style={{ paddingTop: 0 }}>Request metadata only: no face images, templates or names are logged.</p>
      {list.error ? <ErrorAlert error={list.error} onRetry={list.reload} /> : !list.data ? <Loading /> : list.data.items.length === 0 ? <Empty title="No requests" /> : (
        <><LogsTable rows={list.data.items} /><Pagination page={page} pages={list.data.pages} total={list.data.total} onPage={setPage} /></>
      )}
    </div>
  );
}

function ReviewView() {
  const [status, setStatus] = useState<"PENDING" | "CONFIRMED" | "REJECTED">("PENDING");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<LogRow | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const list = useAsync((signal) => get<{ items: LogRow[]; total: number; pages: number }>(`${BASE}/review-queue`, { status, page, page_size: 50 }, signal), [status, page]);
  const decide = async (decision: "CONFIRMED" | "REJECTED") => {
    if (!open) return;
    setError("");
    try {
      await post(`${BASE}/sessions/${open.id}/review`, { decision, note: note.trim() });
      setOpen(null);
      setNote("");
      list.reload();
    } catch (caught) { setError(errorText(caught)); }
  };
  return (
    <div className="p-stack" style={{ gap: 12 }}>
      <Alert tone="info">A review records the reviewer's conclusion for the audit trail. It never turns a request into an automatic identification.</Alert>
      <div className="p-tabs" role="tablist">
        {(["PENDING", "CONFIRMED", "REJECTED"] as const).map((item) => (
          <button key={item} role="tab" aria-selected={status === item} className={status === item ? "active" : ""} onClick={() => { setPage(1); setStatus(item); }}>{humanize(item)}</button>
        ))}
      </div>
      <div className="p-card">
        {list.error ? <ErrorAlert error={list.error} onRetry={list.reload} /> : !list.data ? <Loading /> : list.data.items.length === 0 ? <Empty title="Nothing to review" /> : (
          <><LogsTable rows={list.data.items} onReview={status === "PENDING" ? setOpen : undefined} />
            <Pagination page={page} pages={list.data.pages} total={list.data.total} onPage={setPage} /></>
        )}
      </div>
      {open && (
        <Modal title={`Review ${open.request_id}`} onClose={() => setOpen(null)}
               footer={<><button className="p-btn" onClick={() => setOpen(null)}>Cancel</button>
                 <button className="p-btn danger" disabled={note.trim().length < 5} onClick={() => decide("REJECTED")}>Reject</button>
                 <button className="p-btn primary" disabled={note.trim().length < 5} onClick={() => decide("CONFIRMED")}>Confirm</button></>}>
          <dl className="p-kv">
            <dt>Partner</dt><dd>{open.partner.company_name}</dd>
            <dt>Reasons</dt><dd>{open.reason_codes.map(humanize).join(", ") || "—"}</dd>
            <dt>Liveness</dt><dd>{open.liveness.result ? humanize(open.liveness.result) : "—"}{open.liveness.calibrated === false ? " (uncalibrated)" : ""}</dd>
            <dt>Match</dt><dd>{open.match.best_score != null ? `best ${open.match.best_score}, ${open.match.candidates_compared} compared` : "—"}</dd>
          </dl>
          <Field label="Note" required><input className="p-input" value={note} onChange={(event) => setNote(event.target.value)} /></Field>
          {error && <ErrorAlert error={error} />}
        </Modal>
      )}
    </div>
  );
}

const TITLES: Record<FaceRecognitionView, [string, string]> = {
  overview: ["Face recognition", "Enrollments, requests and results across partners."],
  enrollments: ["Face enrollments", "Consented biometric enrollments linked to KYC records: status, consent, revocation and deletion."],
  settings: ["Face recognition settings", "Providers, thresholds, liveness, quality, timeouts, retention and voice. Every change is versioned and audited."],
  logs: ["Face recognition logs", "Every recognition request with its result, provider, duration and audit reference."],
  review: ["Face recognition review queue", "Requests that need a person to decide."],
};

export default function AdminFaceRecognitionPage({ view }: { view: FaceRecognitionView }) {
  const [title, description] = TITLES[view];
  return (
    <div className="p-stack" style={{ gap: 16 }}>
      <PageHead title={title} description={<><Fingerprint size={14} style={{ verticalAlign: "-2px" }} /> {description}</>} />
      {view === "overview" ? <OverviewView /> : view === "enrollments" ? <EnrollmentsView /> : view === "settings" ? <SettingsView />
        : view === "logs" ? <LogsView /> : <ReviewView />}
    </div>
  );
}
