import { Component, useCallback, useEffect, useState } from "react";
import type { ErrorInfo, ReactNode } from "react";
import { BadgeCheck, Hourglass, RotateCcw, UserCheck, UserX } from "lucide-react";
import { ApiError, get, post } from "../api";
import { useAsync } from "../useAsync";
import type { Environment, Paged, Partner } from "../types";
import { Alert, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, StatTile, StatusBadge } from "../components/ui";
import { documentLabel } from "@/lib/catalog";
import { dateTime, humanize, number, relative } from "../format";

/** Level one of the two-level review: OPS identity verification. Partner acceptance is shown, never changed. */
export type IdentityView = "QUEUE" | "MANUAL_REVIEW" | "VERIFIED" | "REJECTED" | "RESUBMISSION_REQUIRED" | "HISTORY" | "AUDIT";

const BASE = "/api/admin/identity";
const REFRESH_MS = 20000;
const TITLES: Record<IdentityView, [string, string]> = {
  QUEUE: ["Identity verification queue", "Verifications still with the customer or the automated checks (pending and processing)."],
  MANUAL_REVIEW: ["Manual review queue", "Uncertain OCR, document, face comparison and liveness results waiting for an OPS decision. Oldest first."],
  VERIFIED: ["Verified customer registry", "Identities OPS has verified, automatically or by review, with each partner's own acceptance decision."],
  REJECTED: ["Rejected applications", "Identity verifications OPS rejected."],
  RESUBMISSION_REQUIRED: ["Resubmission requests", "Customers OPS asked to capture their document again."],
  HISTORY: ["Review history", "Every identity review decision: who decided, the action and the reason code."],
  AUDIT: ["Review audit log", "Case and image views, assignments, decisions, refused actions and partner acceptance decisions."],
};

interface Assignment { admin_id: string; name: string | null; assigned_at: string }
interface IdentityItem {
  id: string; partner: { id: string; company_name: string }; environment: Environment; country: string;
  document_type: string; verification_level: string; session_status: string;
  identity_verification_status: string; partner_acceptance_status: string; verification_reference_id: string;
  verification_completed_at: string | null; review_reason: string | null; risk_reason_codes: string[];
  assignment: Assignment | null; waiting_minutes: number | null; created_at: string; updated_at: string; erased: boolean;
}
type IdentityPage = Paged<IdentityItem> & { counts: Record<string, number>; unassigned_in_review: number };
interface Reviewers {
  me: { id: string; role: string; permissions: string[] };
  decision_options: Record<string, string[]>;
  items: { id: string; full_name: string; email: string; role: string }[];
}
interface HistoryItem {
  id: string; session_id: string; action: string; reason_code: string; reviewer: string; reviewer_type: string;
  case_version_seen: number | null; decided_at: string; partner: { company_name: string }; environment: Environment;
}
interface AuditItem {
  id: string; at: string; action: string; actor: string; session_id: string | null; reason_codes: string[];
  details: Record<string, unknown>; partner: { company_name: string }; environment: Environment;
}

export default function AdminIdentityReviewPage({ view }: { view: IdentityView }) {
  const [title, description] = TITLES[view];
  const [partnerId, setPartnerId] = useState("");
  const [environment, setEnvironment] = useState("");
  const [page, setPage] = useState(1);
  const partners = useAsync((signal) => get<Paged<Partner>>("/api/admin/partners", { page_size: 100 }, signal), []);
  const filters = (
    <div className="p-filters">
      <select className="p-select" value={partnerId} onChange={(event) => { setPartnerId(event.target.value); setPage(1); }} aria-label="Partner">
        <option value="">All partners</option>
        {partners.data?.items.map((row) => <option key={row.id} value={row.id}>{row.company_name}</option>)}
      </select>
      <select className="p-select" value={environment} onChange={(event) => { setEnvironment(event.target.value); setPage(1); }} aria-label="Environment">
        <option value="">All environments</option><option value="SANDBOX">Sandbox</option><option value="PRODUCTION">Live</option>
      </select>
    </div>
  );
  return (
    <>
      <PageHead title={title} description={description} />
      {view === "HISTORY" ? <History filters={filters} partnerId={partnerId} environment={environment} page={page} setPage={setPage} />
        : view === "AUDIT" ? <Audit filters={filters} partnerId={partnerId} environment={environment} page={page} setPage={setPage} />
          : <Queue view={view} filters={filters} partnerId={partnerId} environment={environment} page={page} setPage={setPage} />}
    </>
  );
}

interface ListProps { filters: React.ReactNode; partnerId: string; environment: string; page: number; setPage: (page: number) => void }

function Queue({ view, filters, partnerId, environment, page, setPage }: ListProps & { view: IdentityView }) {
  const [assigned, setAssigned] = useState("ANY");
  const [selected, setSelected] = useState<string | null>(null);
  const { data, error, loading, reload } = useAsync((signal) => get<IdentityPage>(`${BASE}/verifications`, {
    view, partner_id: partnerId, environment, assigned: view === "MANUAL_REVIEW" ? assigned : "ANY", page, page_size: 25,
  }, signal), [view, partnerId, environment, assigned, page]);
  useEffect(() => {
    const timer = window.setInterval(() => { if (document.visibilityState === "visible" && !selected) reload(); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [reload, selected]);
  const close = useCallback(() => { setSelected(null); reload(); }, [reload]);
  const counts = data?.counts ?? {};

  return (
    <>
      {data && (
        <div className="p-grid p-grid-4" style={{ marginBottom: 16 }}>
          <StatTile label="Manual review" icon={<UserCheck size={13} />} value={number(counts.MANUAL_REVIEW)} hint={`${number(data.unassigned_in_review)} unassigned`} />
          <StatTile label="Pending / processing" icon={<Hourglass size={13} />} value={number((counts.PENDING ?? 0) + (counts.PROCESSING ?? 0))} />
          <StatTile label="Resubmission required" icon={<RotateCcw size={13} />} value={number(counts.RESUBMISSION_REQUIRED)} />
          <StatTile label="Verified / rejected" icon={<BadgeCheck size={13} />} value={`${number(counts.VERIFIED)} / ${number(counts.REJECTED)}`} />
        </div>
      )}
      <div className="p-card">
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          {filters}
          {view === "MANUAL_REVIEW" && (
            <select className="p-select" value={assigned} onChange={(event) => { setAssigned(event.target.value); setPage(1); }} aria-label="Assignment">
              <option value="ANY">Everyone's cases</option><option value="ME">Assigned to me</option><option value="UNASSIGNED">Unassigned</option>
            </select>
          )}
        </div>
        <ErrorAlert error={error} onRetry={reload} />
        {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="Nothing here">No verifications match this view.</Empty> : (
          <>
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Reference</th><th>Partner</th><th>Document</th><th>Identity verification</th><th>Partner acceptance</th>
                  <th>{view === "MANUAL_REVIEW" ? "Why in review" : "Reason"}</th><th>{view === "MANUAL_REVIEW" ? "Assigned" : "Completed"}</th><th>{view === "MANUAL_REVIEW" ? "Waiting" : "Updated"}</th></tr></thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr key={row.id} className="clickable" onClick={() => setSelected(row.id)}>
                      <td><code>{row.verification_reference_id.slice(0, 8)}</code></td>
                      <td><strong>{row.partner.company_name}</strong><div style={{ marginTop: 4 }}><EnvBadge environment={row.environment} /></div></td>
                      <td>{documentLabel(row.document_type)}<div className="p-small p-faint">{row.country} · {humanize(row.verification_level)}</div></td>
                      <td><StatusBadge status={row.identity_verification_status} /></td>
                      <td><StatusBadge status={row.partner_acceptance_status} /></td>
                      <td className="p-small">{view === "MANUAL_REVIEW" ? row.risk_reason_codes.map(humanize).join(", ") || "—" : row.review_reason ? humanize(row.review_reason) : "—"}</td>
                      <td className="p-small">{view === "MANUAL_REVIEW" ? row.assignment?.name ?? <span className="p-faint">Unassigned</span> : dateTime(row.verification_completed_at)}</td>
                      <td className="p-small" title={dateTime(row.updated_at)}>{view === "MANUAL_REVIEW" && row.waiting_minutes !== null ? `${number(row.waiting_minutes)} min` : relative(row.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
          </>
        ))}
      </div>
      {selected && <CaseBoundary key={selected} onClose={close}><CaseModal sessionId={selected} onClose={close} /></CaseBoundary>}
    </>
  );
}

// --- one case ---------------------------------------------------------------------------------

/** Keeps a case that cannot be drawn from blanking the whole console: shows the error in the window instead. */
class CaseBoundary extends Component<{ onClose: () => void; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error("Identity case view failed", error, info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Modal title="This case could not be shown" onClose={this.props.onClose}
        footer={<button className="p-btn" onClick={this.props.onClose}>Close</button>}>
        <Alert tone="danger">Something in this case's data could not be displayed ({this.state.error.message}). The queue still works; try another case or reload.</Alert>
      </Modal>
    );
  }
}

interface CaseBody {
  session: { session_id: string; status: string; version: number; user_id: string; country: string; created_at: string };
  partner: { company_name: string }; environment: Environment;
  identity: { identity_verification_status: string; partner_acceptance_status: string; review_reason: string | null; verification_reference_id: string };
  assignment: Assignment | null; permissions: string[]; decision_options: Record<string, string[]>;
  risk: { decision: string; reason_codes: string[]; policy_version: string } | null;
  check_results: { check_name: string; group: string; status: string; reason_codes?: string[] }[];
  fields: { name: string; value: string | null; confidence: number; flags?: string[] | null }[];
  face_comparisons: { reference: string; score: number; result: string; calibrated: boolean }[];
  liveness: { result: string; score: number | null; reason_codes?: string[] } | null;
  fraud_signals: { signal: string; severity: string; category: string }[];
  images: { image_id: string; kind: string; media_type: string; available_until?: string }[];
  images_allowed?: boolean;
  capture_retention_hours?: number | null;
  history: { action: string; reason_code: string; decided_at: string; reviewer: string; note: string | null }[];
}

function CaseModal({ sessionId, onClose }: { sessionId: string; onClose: () => void }) {
  const { data, error, loading, reload } = useAsync((signal) => get<CaseBody>(`${BASE}/verifications/${sessionId}`, undefined, signal), [sessionId]);
  const reviewers = useAsync((signal) => get<Reviewers>(`${BASE}/reviewers`, undefined, signal), []);
  const [action, setAction] = useState("");
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "danger" | "success"; text: string } | null>(null);

  const inReview = data?.session.status === "MANUAL_REVIEW";
  const canDecide = inReview && Object.keys(data?.decision_options ?? {}).length > 0;
  const me = reviewers.data?.me.id;

  async function run(work: () => Promise<unknown>, done: string) {
    setBusy(true); setMessage(null);
    try {
      await work();
      setMessage({ tone: "success", text: done });
      setAction(""); setReason(""); setNote("");
      await reload();
    } catch (caught) {
      const err = caught as ApiError;
      const blockers = (err.body as { blockers?: string[] } | null)?.blockers;
      setMessage({ tone: "danger", text: blockers?.length ? `${err.message} (${blockers.map(humanize).join(", ")})` : err.message });
    } finally {
      setBusy(false);
    }
  }
  const assign = (assignee: string | null) => run(() => post(`${BASE}/verifications/${sessionId}/assign`, { assignee_id: assignee }),
    assignee ? "Case assigned." : "Case released.");
  const decide = () => run(() => post(`${BASE}/verifications/${sessionId}/decision`, {
    action, reason_code: reason, note, expected_version: data?.session.version,
  }), "Decision recorded. The partner receives the new identity status and reason code.");

  return (
    <Modal wide title={`Identity verification ${sessionId.slice(0, 8)}`} onClose={onClose}>
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (
        <div style={{ display: "grid", gap: 16 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <strong>{data.partner.company_name}</strong><EnvBadge environment={data.environment} />
            <span className="p-small">Identity</span><StatusBadge status={data.identity.identity_verification_status} />
            <span className="p-small">Partner acceptance</span><StatusBadge status={data.identity.partner_acceptance_status} />
          </div>
          <div className="p-small">
            Customer reference <code>{data.session.user_id}</code> · {data.session.country} · created {dateTime(data.session.created_at)} · case version {data.session.version}
            <div className="p-faint">Reference <code>{data.identity.verification_reference_id}</code></div>
          </div>
          {message && <Alert tone={message.tone}>{message.text}</Alert>}

          {data.risk && (
            <Section title="Why the automated checks were uncertain">
              <div className="p-small"><StatusBadge status={data.risk.decision} /> {(data.risk.reason_codes ?? []).map(humanize).join(", ") || "No reason codes"} <span className="p-faint">· policy {data.risk.policy_version}</span></div>
            </Section>
          )}
          <Section title="Checks">
            <div className="p-table-wrap"><table className="p-table"><tbody>
              {(data.check_results ?? []).map((row) => (
                <tr key={row.check_name}><td>{humanize(row.check_name)}<div className="p-small p-faint">{humanize(row.group)}</div></td>
                  <td><StatusBadge status={row.status} /></td><td className="p-small">{(row.reason_codes ?? []).map(humanize).join(", ")}</td></tr>
              ))}
            </tbody></table></div>
          </Section>
          {(data.fields ?? []).length > 0 && (
            <Section title="OCR fields">
              <div className="p-table-wrap"><table className="p-table"><tbody>
                {data.fields.map((row) => (
                  <tr key={row.name}><td>{humanize(row.name)}</td><td>{row.value ?? <span className="p-faint">hidden</span>}</td>
                    <td className="p-small">{Math.round((row.confidence ?? 0) * 100)}%{row.flags?.length ? ` · ${row.flags.map(humanize).join(", ")}` : ""}</td></tr>
                ))}
              </tbody></table></div>
            </Section>
          )}
          {((data.face_comparisons ?? []).length > 0 || data.liveness) && (
            <Section title="Face comparison and liveness">
              {data.face_comparisons.map((row, index) => (
                <div key={index} className="p-small"><StatusBadge status={row.result} /> {humanize(row.reference)} · score {row.score}{row.calibrated ? "" : " (uncalibrated)"}</div>
              ))}
              {data.liveness && <div className="p-small" style={{ marginTop: 6 }}>Liveness <StatusBadge status={data.liveness.result} /> {(data.liveness.reason_codes ?? []).map(humanize).join(", ")}</div>}
            </Section>
          )}
          {(data.fraud_signals ?? []).length > 0 && (
            <Section title="Fraud signals">
              {data.fraud_signals.map((row) => <div key={row.signal} className="p-small"><StatusBadge status={row.severity} /> {humanize(row.signal)} <span className="p-faint">· {humanize(row.category)}</span></div>)}
            </Section>
          )}
          <Section title="Photos">
            {(data.images ?? []).length === 0 ? (
              <p className="p-small p-faint">
                {data.images_allowed === false
                  ? "Your role cannot view photos, or this customer's data was erased."
                  : `No photos are available. ID and selfie photos are deleted ${data.capture_retention_hours ?? 24} hours after the customer takes them, for privacy. Review the checks above, or choose "Request resubmission" so the customer takes new photos.`}
              </p>
            ) : (
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                {data.images.map((row) => (
                  <figure key={row.image_id} style={{ margin: 0 }}>
                    <img src={`${BASE}/verifications/${sessionId}/images/${row.image_id}`} alt={humanize(row.kind)} style={{ maxWidth: 220, maxHeight: 160, borderRadius: 8 }} />
                    <figcaption className="p-small p-faint">{humanize(row.kind)}{row.available_until ? ` · deleted ${dateTime(row.available_until)}` : ""}</figcaption>
                  </figure>
                ))}
              </div>
            )}
          </Section>
          <Section title="Review history">
            {(data.history ?? []).length === 0 ? <p className="p-small p-faint">No decisions yet.</p> : data.history.map((row, index) => (
              <div key={index} className="p-small" style={{ marginBottom: 6 }}>
                <StatusBadge status={row.action} /> {humanize(row.reason_code)} · {row.reviewer} · {dateTime(row.decided_at)}
                {row.note && <div className="p-faint">Internal note: {row.note}</div>}
              </div>
            ))}
          </Section>

          {inReview && (
            <Section title="Assignment">
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <span className="p-small">{data.assignment ? `Assigned to ${data.assignment.name ?? "a reviewer"} · ${relative(data.assignment.assigned_at)}` : "Unassigned"}</span>
                {canDecide && me && data.assignment?.admin_id !== me && <button className="p-btn small" disabled={busy} onClick={() => assign(me)}>Take this case</button>}
                {canDecide && (
                  <select className="p-select" value="" disabled={busy} aria-label="Assign to" onChange={(event) => event.target.value && assign(event.target.value === "-" ? null : event.target.value)}>
                    <option value="">Assign to…</option>
                    {reviewers.data?.items.map((row) => <option key={row.id} value={row.id}>{row.full_name}</option>)}
                    {data.assignment && <option value="-">Release (unassign)</option>}
                  </select>
                )}
              </div>
            </Section>
          )}
          {canDecide && (
            <Section title="Identity verification decision">
              <div style={{ display: "grid", gap: 10 }}>
                <Field label="Decision">
                  <select className="p-select" value={action} onChange={(event) => { setAction(event.target.value); setReason(""); }}>
                    <option value="">Choose…</option>
                    <option value="APPROVE">Approve: identity verified</option>
                    <option value="REJECT">Reject identity verification</option>
                    <option value="REQUEST_RECAPTURE">Request resubmission</option>
                  </select>
                </Field>
                {action && (
                  <Field label="Reason code" hint="The partner sees this code.">
                    <select className="p-select" value={reason} onChange={(event) => setReason(event.target.value)}>
                      <option value="">Choose…</option>
                      {data.decision_options[action]?.map((code) => <option key={code} value={code}>{humanize(code)}</option>)}
                    </select>
                  </Field>
                )}
                <Field label="Internal note" hint="Encrypted and visible to OPS reviewers only. Never sent to the partner.">
                  <textarea className="p-textarea" rows={3} value={note} maxLength={1000} onChange={(event) => setNote(event.target.value)} />
                </Field>
                <div><button className="p-btn primary" disabled={busy || !action || !reason || note.trim().length < 5} onClick={decide}>Record decision</button></div>
              </div>
            </Section>
          )}
          {!canDecide && inReview && <p className="p-small p-faint">Your platform role can view this case but not decide it.</p>}
        </div>
      )}
    </Modal>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="p-card" style={{ padding: 16 }}><div style={{ fontWeight: 600, marginBottom: 10 }}>{title}</div>{children}</div>;
}

// --- history and audit ------------------------------------------------------------------------

function History({ filters, partnerId, environment, page, setPage }: ListProps) {
  const [reviewer, setReviewer] = useState("ANY");
  const { data, error, loading, reload } = useAsync((signal) => get<Paged<HistoryItem>>(`${BASE}/history`, {
    partner_id: partnerId, environment, reviewer, page, page_size: 50 }, signal), [partnerId, environment, reviewer, page]);
  return (
    <div className="p-card">
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {filters}
        <select className="p-select" value={reviewer} onChange={(event) => { setReviewer(event.target.value); setPage(1); }} aria-label="Reviewer">
          <option value="ANY">All reviewers</option><option value="ME">My decisions</option>
        </select>
      </div>
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No decisions yet" /> : (
        <>
          <div className="p-table-wrap"><table className="p-table">
            <thead><tr><th>Decided</th><th>Reference</th><th>Partner</th><th>Decision</th><th>Reason</th><th>Reviewer</th></tr></thead>
            <tbody>{data.items.map((row) => (
              <tr key={row.id}><td className="p-small">{dateTime(row.decided_at)}</td><td><code>{row.session_id.slice(0, 8)}</code></td>
                <td>{row.partner.company_name} <EnvBadge environment={row.environment} /></td>
                <td><StatusBadge status={row.action} /></td><td className="p-small">{humanize(row.reason_code)}</td>
                <td className="p-small">{row.reviewer}<div className="p-faint">{humanize(row.reviewer_type)}</div></td></tr>
            ))}</tbody>
          </table></div>
          <Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
        </>
      ))}
    </div>
  );
}

function Audit({ filters, partnerId, environment, page, setPage }: ListProps) {
  const { data, error, loading, reload } = useAsync((signal) => get<Paged<AuditItem>>(`${BASE}/audit`, {
    partner_id: partnerId, environment, page, page_size: 50 }, signal), [partnerId, environment, page]);
  return (
    <div className="p-card">
      {filters}
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No review activity yet" icon={<UserX size={18} />} /> : (
        <>
          <div className="p-table-wrap"><table className="p-table">
            <thead><tr><th>When</th><th>Action</th><th>Actor</th><th>Reference</th><th>Partner</th><th>Details</th></tr></thead>
            <tbody>{data.items.map((row) => (
              <tr key={row.id}><td className="p-small">{dateTime(row.at)}</td><td>{humanize(row.action)}</td><td className="p-small">{row.actor}</td>
                <td>{row.session_id ? <code>{row.session_id.slice(0, 8)}</code> : "—"}</td>
                <td>{row.partner.company_name} <EnvBadge environment={row.environment} /></td>
                <td className="p-small p-faint">{Object.entries(row.details).filter(([, value]) => value !== null && value !== "").map(([key, value]) => `${humanize(key)}: ${String(value)}`).join(" · ")}</td></tr>
            ))}</tbody>
          </table></div>
          <Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
        </>
      ))}
    </div>
  );
}
