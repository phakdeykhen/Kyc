import { useState } from "react";
import type { ReactNode } from "react";
import { Ban, Download, FileText, LifeBuoy, RotateCcw, Search, ShieldCheck } from "lucide-react";
import { get, post } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { Alert, CopyButton, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, StatTile, StatusBadge } from "../components/ui";
import { dateTime, humanize, number } from "../format";
import { documentLabel } from "@/lib/catalog";
import { FaceRecognitionHistory } from "./FaceRecognitionPage";

interface Verification {
  id: string; reference_id: string; application_id: string | null; application_name: string | null; environment: string; country: string;
  document_type: string; verification_level: string; status: string; lifecycle_status: string; final_decision: string;
  final_result: string; decision: string | null; failure_reasons: string[]; created_at: string; updated_at: string;
  completed_at: string | null; erased: boolean; version: number;
  // Two-level review: OPS identity verification and your own customer acceptance are separate.
  identity_verification_status: string; partner_acceptance_status: string; verification_reference_id: string;
  verification_completed_at: string | null; review_reason: string | null;
}
interface Acceptance {
  status: string; identity_verification_status: string; can_decide: boolean; allowed_statuses: string[];
  reason_codes: Record<string, string[]>;
  history: { id: string; status: string; reason_code: string; note: string | null; decided_by: string; identity_verification_status: string; decided_at: string }[];
}
interface VerificationPage {
  total: number; page: number; page_size: number; pages: number; items: Verification[];
  summary: { total: number; verified: number; rejected: number; manual_review: number; expired: number; in_progress: number;
    pending_acceptance: number; resubmission_required: number; acceptance: Record<string, number> };
  applications?: { id: string; name: string }[];
}
interface Attempt { attempt_number: number; trigger: string; status: string; decision: string; ruleset_version: string | null; parent_session_id: string | null; started_at: string; completed_at: string | null; notes: string | null }
interface VerificationDetail extends Verification {
  identity_visible: boolean; expires_at: string; attempts: Attempt[];
  result: { identity?: Record<string, unknown> | null; check_results?: { check: string; result: string; reason_codes?: string[] }[] };
  customer_document: { uploads: { id: string; side: string; media_type: string; quality_scores: Record<string, unknown>; created_at: string }[]; selfie_quality: Record<string, unknown> | null; document_extraction_version: string | null; classification_confidence: number | null };
  ocr_details: { engine_version: string | null; fields: { field_name: string; value: string | null; masked: boolean; confidence: number; source: string; side: string | null; flags: string[]; uncertain: boolean }[]; uncertain_fields: string[] };
  face_matching: { face_detected: boolean; portrait_quality: any; selfie_quality: any; comparisons: any[] };
  liveness_detail: any | null;
  authenticity_detail: { checks: { check_type: string; result: string }[]; barcodes: any[]; nfc: any | null; check_results: { check: string; result: string; reason_codes?: string[] }[] };
  risk_assessment: { decision: string; policy_version: string; reason_codes: string[]; assessed_at: string; explanation: any } | null;
  manual_reviews: { action: string; reason_code: string; decided_at: string }[];
  timeline: { event: string; label: string; at: string }[];
  api_webhook: { api_logs: any[]; webhook_deliveries: any[] };
  support_issues: { id: string; subject: string; category: string; status: string; created_at: string; resolution_note: string | null }[];
  acceptance: Acceptance;
  customer_history: { id: string; current: boolean; created_at: string; identity_verification_status: string; partner_acceptance_status: string }[];
}

const PAGE_SIZE = 25;
const LIFECYCLE: [string, string][] = [["", "Any status"], ["ACTIVE", "Created or in progress"], ["FINISHED", "Completed"], ["EXPIRED", "Expired"], ["CANCELLED", "Cancelled"], ["TECHNICAL_ERROR", "Technical error"]];
const DECISIONS: [string, string][] = [["", "Any decision"], ["PASS", "Pass"], ["REVIEW", "Review"], ["FAIL", "Fail"], ["NOT_DECIDED", "Not decided"]];
const IDENTITY: [string, string][] = [["", "Any identity result"], ["PENDING", "Pending"], ["PROCESSING", "Processing"], ["MANUAL_REVIEW", "In OPS review"],
  ["RESUBMISSION_REQUIRED", "Resubmission required"], ["VERIFIED", "Verified"], ["REJECTED", "Rejected"], ["EXPIRED", "Expired"]];
const ACCEPTANCE: [string, string][] = [["", "Any acceptance"], ["PENDING", "Awaiting my decision"], ["NOT_REVIEWED", "Not reviewed"],
  ["APPROVED", "Approved"], ["REJECTED", "Rejected"], ["ON_HOLD", "On hold"]];
const ACCEPTANCE_LABELS: Record<string, string> = { APPROVED: "Approve customer", REJECTED: "Reject customer", ON_HOLD: "Put on hold / ask for more information" };
const DOCUMENTS = ["", "KH_NATIONAL_ID", "KH_PASSPORT", "PASSPORT", "KH_NSSF", "NATIONAL_ID", "RESIDENCE_CARD", "DRIVING_LICENSE"];
const TABS = ["Overview", "Acceptance", "Document", "OCR", "Face match", "Liveness", "Authenticity", "Risk", "Timeline", "API & webhooks", "Support"] as const;
type Tab = typeof TABS[number];
const reason = (code: string) => humanize(code);
const finished = (row: Verification) => ["COMPLETED", "EXPIRED", "CANCELLED", "TECHNICAL_ERROR"].includes(row.lifecycle_status);

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

const kv = (entries: [string, ReactNode][]) => (
  <dl className="p-kv">{entries.map(([name, value]) => <div key={name} style={{ display: "contents" }}><dt>{name}</dt><dd>{value ?? "—"}</dd></div>)}</dl>
);
const none = (text: string) => <p className="p-small p-muted">{text}</p>;

function Section({ item, tab }: { item: VerificationDetail; tab: Tab }) {
  switch (tab) {
    case "Overview":
      return (
        <>
          {kv([
            ["Reference ID", item.reference_id],
            ["Verification ID", <><code>{item.id}</code> <CopyButton value={item.id} /></>],
            ["Application", item.application_name],
            ["Environment", <EnvBadge environment={item.environment as "SANDBOX" | "PRODUCTION"} />],
            ["Status", <StatusBadge status={item.lifecycle_status} />],
            ["Identity verification (OPS)", <><StatusBadge status={item.identity_verification_status} />{item.review_reason && <span className="p-small p-muted"> · {reason(item.review_reason)}</span>}</>],
            ["Your customer acceptance", <StatusBadge status={item.partner_acceptance_status} />],
            ["Decision", <StatusBadge status={item.final_decision} />],
            ["Document", `${documentLabel(item.document_type)} · ${item.country}`],
            ["Checks requested", humanize(item.verification_level)],
            ["Created", dateTime(item.created_at)],
            ["Completed", item.completed_at ? dateTime(item.completed_at) : "—"],
            ...(item.failure_reasons.length ? [["Why it did not pass", item.failure_reasons.map(reason).join(", ")] as [string, ReactNode]] : []),
            ...(item.erased ? [["Data", "Erased on request"] as [string, ReactNode]] : []),
          ])}
          <h3 className="p-small" style={{ marginTop: 16 }}>Attempts</h3>
          <table className="p-table"><thead><tr><th>#</th><th>How it started</th><th>Status</th><th>Decision</th><th>Rules version</th><th>Started</th></tr></thead>
            <tbody>{item.attempts.map((attempt) => (
              <tr key={attempt.attempt_number}><td>{attempt.attempt_number}</td>
                <td>{humanize(attempt.trigger)}{attempt.parent_session_id && <div className="p-small p-faint">after {attempt.parent_session_id.slice(0, 8)}…</div>}</td>
                <td><StatusBadge status={attempt.status} /></td><td><StatusBadge status={attempt.decision} /></td>
                <td className="p-small">{attempt.ruleset_version ?? "—"}</td><td className="p-small">{dateTime(attempt.started_at)}</td></tr>
            ))}</tbody></table>
          {item.customer_history.length > 1 && (
            <>
              <h3 className="p-small" style={{ marginTop: 16 }}>Customer verification history (same reference ID)</h3>
              <table className="p-table"><thead><tr><th>Verification</th><th>Identity verification</th><th>Your acceptance</th><th>Created</th></tr></thead>
                <tbody>{item.customer_history.map((row) => (
                  <tr key={row.id}><td><code>{row.id.slice(0, 8)}</code>{row.current && <span className="p-small p-faint"> (this one)</span>}</td>
                    <td><StatusBadge status={row.identity_verification_status} /></td><td><StatusBadge status={row.partner_acceptance_status} /></td>
                    <td className="p-small">{dateTime(row.created_at)}</td></tr>
                ))}</tbody></table>
            </>
          )}
        </>
      );
    case "Acceptance":
      return null; // rendered by AcceptancePanel, which needs actions
    case "Document": {
      const doc = item.customer_document;
      return (
        <>
          {item.result.identity && (
            <>
              <h3 className="p-small">Customer {item.identity_visible ? "" : "(masked: your role cannot see identity data)"}</h3>
              {kv(Object.entries(item.result.identity).filter(([, value]) => value !== null && typeof value !== "object").map(([name, value]) => [humanize(name), String(value)]))}
            </>
          )}
          <h3 className="p-small" style={{ marginTop: 16 }}>Uploads and image quality</h3>
          {doc.uploads.length === 0 ? none("No document uploaded yet.") : (
            <table className="p-table"><thead><tr><th>Side</th><th>Quality</th><th>Uploaded</th></tr></thead>
              <tbody>{doc.uploads.map((upload) => (
                <tr key={upload.id}><td>{humanize(upload.side)}</td>
                  <td className="p-small">{Object.entries(upload.quality_scores).map(([name, value]) => `${humanize(name)}: ${typeof value === "number" ? value.toFixed(2) : String(value)}`).join(" · ") || "—"}</td>
                  <td className="p-small">{dateTime(upload.created_at)}</td></tr>
              ))}</tbody></table>
          )}
          {kv([["Document read by", doc.document_extraction_version], ["Document type confidence", doc.classification_confidence === null ? null : `${Math.round(doc.classification_confidence * 100)}%`]])}
        </>
      );
    }
    case "OCR": {
      const ocr = item.ocr_details;
      if (!ocr.fields.length) return none("No text was read from a document yet.");
      return (
        <>
          <p className="p-small p-muted">Engine {ocr.engine_version ?? "—"}. Fields under 70% confidence or with warnings are marked uncertain. Document numbers stay masked.</p>
          <table className="p-table"><thead><tr><th>Field</th><th>Value</th><th>Confidence</th><th>Source</th><th>Warnings</th></tr></thead>
            <tbody>{ocr.fields.map((field) => (
              <tr key={`${field.field_name}-${field.side}`}><td>{humanize(field.field_name)}</td>
                <td>{field.masked ? <span className="p-faint">{field.value ?? "hidden"}</span> : field.value ?? "—"}</td>
                <td>{field.uncertain ? <StatusBadge status="REVIEW" /> : null} {Math.round(field.confidence * 100)}%</td>
                <td className="p-small">{humanize(field.source)}{field.side ? ` · ${humanize(field.side)}` : ""}</td>
                <td className="p-small">{field.flags.map(reason).join(", ") || "—"}</td></tr>
            ))}</tbody></table>
        </>
      );
    }
    case "Face match": {
      const face = item.face_matching;
      return (
        <>
          {kv([["Face found", face.face_detected ? "Yes" : "No"], ["Document photo quality", face.portrait_quality ? <StatusBadge status={face.portrait_quality.result} /> : null],
            ["Selfie quality", face.selfie_quality ? <StatusBadge status={face.selfie_quality.result} /> : null]])}
          {face.comparisons.length === 0 ? none("No face comparison was run.") : (
            <table className="p-table" style={{ marginTop: 12 }}><thead><tr><th>Result</th><th>Similarity</th><th>Model</th><th>Thresholds</th><th>Reasons</th></tr></thead>
              <tbody>{face.comparisons.map((match, index) => (
                <tr key={index}><td><StatusBadge status={match.result} /></td>
                  <td>{match.similarity_score === null ? <span className="p-faint">hidden for your role</span> : match.similarity_score}</td>
                  <td className="p-small">{match.model_name} {match.model_version}{match.calibrated ? "" : " · not calibrated"}</td>
                  <td className="p-small">{match.threshold_policy_version}</td><td className="p-small">{(match.reason_codes ?? []).map(reason).join(", ") || "—"}</td></tr>
              ))}</tbody></table>
          )}
        </>
      );
    }
    case "Liveness": {
      const live = item.liveness_detail;
      if (!live) return none("No liveness check was run.");
      return kv([["Method", humanize(live.method)], ["Result", <StatusBadge status={live.result} />], ["Score", live.score ?? "hidden for your role"],
        ["Attack type", live.attack_type ? humanize(live.attack_type) : null], ["Model", `${live.model_name ?? ""} ${live.model_version ?? ""}`.trim() || null],
        ["Calibrated", live.calibrated ? "Yes" : "No"], ["Reasons", (live.reason_codes ?? []).map(reason).join(", ") || null]]);
    }
    case "Authenticity": {
      const auth = item.authenticity_detail;
      return (
        <>
          {auth.checks.length === 0 && auth.barcodes.length === 0 && !auth.nfc ? none("No authenticity checks were run on this document.") : (
            <table className="p-table"><thead><tr><th>Check</th><th>Result</th></tr></thead>
              <tbody>
                {auth.checks.map((check, index) => <tr key={index}><td>{humanize(check.check_type)}</td><td><StatusBadge status={check.result} /></td></tr>)}
                {auth.barcodes.map((code, index) => <tr key={`b${index}`}><td>Barcode {code.symbology}</td><td>{code.format_valid ? "Valid format" : "Invalid format"}{code.signature_present ? ` · signature ${code.signature_valid ? "valid" : "invalid"}` : ""}</td></tr>)}
                {auth.nfc && <tr><td>NFC chip</td><td><StatusBadge status={auth.nfc.status} /></td></tr>}
              </tbody></table>
          )}
          <p className="p-small p-muted" style={{ marginTop: 12 }}>Government database checks are not connected, so no result here comes from a government source.</p>
        </>
      );
    }
    case "Risk": {
      const risk = item.risk_assessment;
      return (
        <>
          {!risk ? none("Not assessed yet.") : kv([["Automated decision", <StatusBadge status={risk.decision} />], ["Rules version", risk.policy_version],
            ["Triggered rules", risk.reason_codes.map(reason).join(", ") || "None"], ["Assessed", dateTime(risk.assessed_at)],
            ["Explanation", typeof risk.explanation === "string" ? risk.explanation : risk.explanation?.summary ?? null]])}
          <h3 className="p-small" style={{ marginTop: 16 }}>Manual review (kept separate from the automated decision)</h3>
          {item.manual_reviews.length === 0 ? none("No manual review.") : (
            <table className="p-table"><thead><tr><th>Decision</th><th>Reason</th><th>When</th></tr></thead>
              <tbody>{item.manual_reviews.map((review, index) => <tr key={index}><td><StatusBadge status={review.action} /></td><td>{reason(review.reason_code)}</td><td className="p-small">{dateTime(review.decided_at)}</td></tr>)}</tbody></table>
          )}
        </>
      );
    }
    case "Timeline":
      return item.timeline.length === 0 ? none("No events yet.") : (
        <ol className="p-timeline">{item.timeline.map((event, index) => <li key={index}><strong>{event.label}</strong> <span className="p-small p-muted">{dateTime(event.at)}</span></li>)}</ol>
      );
    case "API & webhooks":
      return (
        <>
          <h3 className="p-small">Webhook deliveries for this verification</h3>
          {item.api_webhook.webhook_deliveries.length === 0 ? none("No webhook deliveries.") : (
            <table className="p-table"><thead><tr><th>Event</th><th>Status</th><th>Attempts</th><th>Last response</th><th>Next retry</th></tr></thead>
              <tbody>{item.api_webhook.webhook_deliveries.map((delivery) => (
                <tr key={delivery.id}><td><code className="p-small">{delivery.event_type}</code></td><td><StatusBadge status={delivery.status} /></td><td>{delivery.attempts}</td>
                  <td className="p-small">{delivery.last_status_code ?? delivery.last_error ?? "—"}</td><td className="p-small">{delivery.next_attempt_at ? dateTime(delivery.next_attempt_at) : "—"}</td></tr>
              ))}</tbody></table>
          )}
          <h3 className="p-small" style={{ marginTop: 16 }}>Recent verification API calls in this environment</h3>
          {item.api_webhook.api_logs.length === 0 ? none("No API calls recorded.") : (
            <table className="p-table"><thead><tr><th>Request</th><th>Status</th><th>Time</th><th>When</th></tr></thead>
              <tbody>{item.api_webhook.api_logs.map((log) => (
                <tr key={log.request_id}><td className="p-small"><code>{log.method} {log.endpoint}</code></td><td><StatusBadge status={log.status_code < 400 ? "OK" : log.status_code < 500 ? "WARNING" : "FAILED"} /> {log.status_code}</td>
                  <td className="p-small">{log.response_time_ms} ms</td><td className="p-small">{dateTime(log.created_at)}</td></tr>
              ))}</tbody></table>
          )}
        </>
      );
    case "Support":
      return item.support_issues.length === 0 ? none("No issues reported. Use Report an issue below if a result looks wrong.") : (
        <table className="p-table"><thead><tr><th>Subject</th><th>Type</th><th>Status</th><th>Reported</th><th>Answer</th></tr></thead>
          <tbody>{item.support_issues.map((issue) => (
            <tr key={issue.id}><td>{issue.subject}</td><td>{humanize(issue.category)}</td><td><StatusBadge status={issue.status} /></td><td className="p-small">{dateTime(issue.created_at)}</td><td className="p-small">{issue.resolution_note ?? "—"}</td></tr>
          ))}</tbody></table>
      );
  }
}

function AcceptancePanel({ item, environment, onDone }: { item: VerificationDetail; environment: string; onDone: (text: string) => void }) {
  const acceptance = item.acceptance;
  const [status, setStatus] = useState("");
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await post(`/api/partner/verifications/${item.id}/acceptance?environment=${environment}`, {
        status, reason_code: code, note: note.trim() || undefined, expected_version: item.version });
      setStatus(""); setCode(""); setNote("");
      onDone("Customer acceptance recorded. The OPS identity verification result is unchanged.");
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <p className="p-small p-muted">Identity verification is decided by OPS and you cannot change it. Customer acceptance is your own business decision, recorded only for your team.</p>
      {kv([["Identity verification (OPS)", <StatusBadge status={acceptance.identity_verification_status} />],
        ["Your customer acceptance", <StatusBadge status={acceptance.status} />]])}
      {acceptance.can_decide ? (
        <div className="p-stack" style={{ marginTop: 16 }}>
          <ErrorAlert error={error} />
          <Field label="Decision" required>
            <select className="p-select" value={status} onChange={(event) => { setStatus(event.target.value); setCode(""); }}>
              <option value="">Choose…</option>
              {acceptance.allowed_statuses.map((value) => <option key={value} value={value}>{ACCEPTANCE_LABELS[value] ?? humanize(value)}</option>)}
            </select>
          </Field>
          {status && (
            <Field label="Reason" required>
              <select className="p-select" value={code} onChange={(event) => setCode(event.target.value)}>
                <option value="">Choose…</option>
                {(acceptance.reason_codes[status] ?? []).map((value) => <option key={value} value={value}>{reason(value)}</option>)}
              </select>
            </Field>
          )}
          <Field label="Note" optional hint="Visible to your team only; stored encrypted. Do not paste identity numbers.">
            <textarea className="p-textarea" rows={3} maxLength={1000} value={note} onChange={(event) => setNote(event.target.value)} />
          </Field>
          <div><button className="p-btn primary" disabled={busy || !status || !code} onClick={submit}>{busy ? "Saving…" : "Record decision"}</button></div>
        </div>
      ) : (
        <p className="p-small p-muted" style={{ marginTop: 12 }}>
          {acceptance.allowed_statuses.length === 0 ? "You can decide once OPS has finished the identity verification."
            : "Only owners and admins can record customer acceptance."}
        </p>
      )}
      <h3 className="p-small" style={{ marginTop: 16 }}>Acceptance history</h3>
      {acceptance.history.length === 0 ? none("No acceptance decision yet.") : (
        <table className="p-table"><thead><tr><th>Decision</th><th>Reason</th><th>Note</th><th>By</th><th>When</th></tr></thead>
          <tbody>{acceptance.history.map((row) => (
            <tr key={row.id}><td><StatusBadge status={row.status} /></td><td>{reason(row.reason_code)}</td>
              <td className="p-small">{row.note ?? "—"}</td><td className="p-small">{row.decided_by}</td><td className="p-small">{dateTime(row.decided_at)}</td></tr>
          ))}</tbody></table>
      )}
    </>
  );
}

function ReportIssue({ id, environment, onDone, onClose }: { id: string; environment: string; onDone: () => void; onClose: () => void }) {
  const [values, setValues] = useState({ subject: "", category: "VERIFICATION_DISPUTE", description: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const valid = values.subject.trim().length >= 4 && values.description.trim().length >= 10;
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await post(`/api/partner/verifications/${id}/issues?environment=${environment}`, values);
      onDone();
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Report an issue" onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={!valid || busy} onClick={submit}>{busy ? "Sending…" : "Send to KYC support"}</button></>}>
      <ErrorAlert error={error} />
      <div className="p-stack">
        <Field label="Type" required>
          <select className="p-select" value={values.category} onChange={(event) => setValues({ ...values, category: event.target.value })}>
            <option value="VERIFICATION_DISPUTE">The result looks wrong</option><option value="TECHNICAL_ERROR">Technical problem</option>
            <option value="BILLING">Billing</option><option value="GENERAL">Something else</option>
          </select>
        </Field>
        <Field label="Subject" required><input className="p-input" maxLength={200} value={values.subject} onChange={(event) => setValues({ ...values, subject: event.target.value })} /></Field>
        <Field label="What happened" required hint="At least 10 characters. Do not paste identity numbers.">
          <textarea className="p-input" rows={4} maxLength={4000} value={values.description} onChange={(event) => setValues({ ...values, description: event.target.value })} />
        </Field>
      </div>
    </Modal>
  );
}

/** Verification sessions of the selected environment: search, filter, full results per check, and actions. */
function KycVerifications() {
  const { environment, can } = usePortal();
  const empty = { search: "", status: "", decision: "", identity: "", acceptance: "", application_id: "", document_type: "", from: "", to: "" };
  const [filters, setFilters] = useState(empty);
  const [draft, setDraft] = useState(empty);
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("Overview");
  const [busy, setBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [reporting, setReporting] = useState(false);
  const list = useAsync((signal) => get<VerificationPage>("/api/partner/verifications", {
    environment, page, page_size: PAGE_SIZE, search: filters.search.trim() || undefined, status: filters.status || undefined,
    decision: filters.decision || undefined, application_id: filters.application_id || undefined,
    identity_verification_status: filters.identity || undefined, partner_acceptance_status: filters.acceptance || undefined,
    document_type: filters.document_type || undefined, from: filters.from || undefined, to: filters.to || undefined,
  }, signal), [environment, page, filters]);
  const detail = useAsync((signal) => open
    ? get<VerificationDetail>(`/api/partner/verifications/${open}`, { environment }, signal) : Promise.resolve(null), [open, environment]);
  const set = (name: keyof typeof draft) => (event: { target: { value: string } }) => setDraft((current) => ({ ...current, [name]: event.target.value }));
  const apply = () => { setPage(1); setFilters(draft); };
  const canReport = can("verifications:report");
  const canManage = can("applications:manage");
  const close = () => { setOpen(null); setActionError(""); setTab("Overview"); };

  const act = async (name: string, work: () => Promise<void>) => {
    setBusy(name);
    setActionError("");
    try {
      await work();
    } catch (caught) {
      setActionError((caught as Error).message || "That did not work. Try again.");
    } finally {
      setBusy("");
    }
  };
  const downloadJson = (id: string) => act("json", async () => {
    const report = await get<unknown>(`/api/partner/verifications/${id}/report`, { environment });
    saveFile(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }), `verification-${id}.json`);
  });
  const downloadPdf = (id: string) => act("pdf", async () => {
    const response = await fetch(`/api/partner/verifications/${id}/report.pdf?environment=${environment}`, { credentials: "same-origin", headers: { "X-Portal-Request": "1" } });
    if (!response.ok) throw new Error(response.status === 403 ? "Your role cannot download reports." : "The PDF could not be created.");
    saveFile(await response.blob(), `verification-${id}.pdf`);
  });
  const cancel = (id: string) => act("cancel", async () => {
    await post(`/api/partner/verifications/${id}/cancel?environment=${environment}`, {});
    setConfirmCancel(false);
    setNotice("Verification cancelled. Your customer can no longer continue it.");
    detail.reload();
    list.reload();
  });
  const retry = (id: string) => act("retry", async () => {
    const created = await post<{ verification: Verification }>(`/api/partner/verifications/${id}/retry?environment=${environment}`, {});
    setNotice("A new attempt was started. The earlier result is kept unchanged.");
    list.reload();
    setTab("Overview");
    setOpen(String(created.verification.id));
  });

  const summary = list.data?.summary;
  const item = detail.data;
  return (
    <>
      <PageHead title="Verifications" description={<>Every verification in the <EnvBadge environment={environment} /> environment: where it is, the decision and why.</>} />
      {notice && <Alert tone="success">{notice}</Alert>}
      {summary && (
        <div className="p-grid p-grid-4" style={{ marginBottom: 16 }}>
          <StatTile label="Pass" value={number(summary.verified)} hint={`of ${number(summary.total)}`} />
          <StatTile label="Fail" value={number(summary.rejected)} />
          <StatTile label="Review" value={number(summary.manual_review)} />
          <StatTile label="Not decided yet" value={number(summary.in_progress)} hint={`${number(summary.expired)} expired or cancelled`} />
        </div>
      )}
      {summary?.acceptance && (
        <div className="p-grid p-grid-4" style={{ marginBottom: 16 }}>
          <StatTile label="Awaiting your acceptance" value={number(summary.pending_acceptance)} hint="Identity verified by OPS" />
          <StatTile label="Customers approved" value={number(summary.acceptance.APPROVED)} />
          <StatTile label="Customers rejected" value={number(summary.acceptance.REJECTED)} hint={`${number(summary.acceptance.ON_HOLD)} on hold`} />
          <StatTile label="Resubmission requested" value={number(summary.resubmission_required)} hint="OPS asked for new photos" />
        </div>
      )}
      <div className="p-card">
        <div className="p-filters">
          <div className="p-row" style={{ flex: "1 1 260px" }}>
            <Search size={16} aria-hidden="true" />
            <input className="p-input" style={{ flex: 1, minWidth: 220 }} placeholder="Reference ID or verification ID" value={draft.search} onChange={set("search")}
              onKeyDown={(event) => { if (event.key === "Enter") apply(); }} aria-label="Search by reference ID" />
          </div>
          {(list.data?.applications?.length ?? 0) > 0 && (
            <select className="p-select" value={draft.application_id} onChange={set("application_id")} aria-label="Application">
              <option value="">Any application</option>
              {list.data!.applications!.map((app) => <option key={app.id} value={app.id}>{app.name}</option>)}
            </select>
          )}
          <select className="p-select" value={draft.status} onChange={set("status")} aria-label="Status">
            {LIFECYCLE.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
          <select className="p-select" value={draft.decision} onChange={set("decision")} aria-label="Decision">
            {DECISIONS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
          <select className="p-select" value={draft.identity} onChange={set("identity")} aria-label="Identity verification">
            {IDENTITY.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
          <select className="p-select" value={draft.acceptance} onChange={set("acceptance")} aria-label="Customer acceptance">
            {ACCEPTANCE.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
          <select className="p-select" value={draft.document_type} onChange={set("document_type")} aria-label="Document type">
            {DOCUMENTS.map((value) => <option key={value} value={value}>{value ? documentLabel(value) : "Any document"}</option>)}
          </select>
          <input className="p-input" type="date" value={draft.from} onChange={set("from")} aria-label="From" />
          <input className="p-input" type="date" value={draft.to} onChange={set("to")} aria-label="To" />
          <button className="p-btn primary" onClick={apply}>Search</button>
          <button className="p-btn" onClick={() => { setDraft(empty); setFilters(empty); setPage(1); }}>Clear</button>
        </div>
        <ErrorAlert error={list.error} onRetry={list.reload} />
        {list.loading && !list.data ? <Loading /> : list.data && (list.data.items.length === 0
          ? <Empty title="No verifications" icon={<ShieldCheck size={22} />}>Nothing matches. Verifications appear here as soon as your backend or the playground creates them.</Empty>
          : (
            <>
              <div className="p-table-wrap">
                <table className="p-table">
                  <thead><tr><th>Reference ID</th><th>Application</th><th>Document</th><th>Status</th><th>Identity verification</th><th>Your acceptance</th><th>Reason</th><th>Created</th><th /></tr></thead>
                  <tbody>
                    {list.data.items.map((row) => (
                      <tr key={row.id}>
                        <td><strong>{row.reference_id}</strong><div className="p-small p-faint">{row.id.slice(0, 8)}…</div></td>
                        <td className="p-small">{row.application_name ?? <span className="p-faint">API</span>}</td>
                        <td>{documentLabel(row.document_type)}<div className="p-small p-faint">{row.country} · {humanize(row.verification_level)}</div></td>
                        <td><StatusBadge status={row.lifecycle_status} /></td>
                        <td><StatusBadge status={row.identity_verification_status} /></td>
                        <td><StatusBadge status={row.partner_acceptance_status} /></td>
                        <td className="p-small">{row.review_reason ? reason(row.review_reason) : row.failure_reasons.length ? row.failure_reasons.slice(0, 2).map(reason).join(", ") + (row.failure_reasons.length > 2 ? "…" : "") : "—"}</td>
                        <td className="p-small">{dateTime(row.created_at)}{row.completed_at && <div className="p-faint">done {dateTime(row.completed_at)}</div>}</td>
                        <td><button className="p-btn small" onClick={() => { setNotice(""); setOpen(row.id); }}>Details</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={list.data.page} pages={list.data.pages} total={list.data.total} onPage={setPage} />
            </>
          ))}
      </div>

      {open && (
        <Modal wide title={item ? `Verification · ${item.reference_id}` : "Verification"} onClose={close}
          footer={item ? (
            <div className="p-row" style={{ flexWrap: "wrap", gap: 8, width: "100%" }}>
              <button className="p-btn" onClick={() => setReporting(true)}><LifeBuoy size={16} /> Report an issue</button>
              {canManage && !finished(item) && item.status !== "MANUAL_REVIEW" && <button className="p-btn danger" disabled={Boolean(busy)} onClick={() => setConfirmCancel(true)}><Ban size={16} /> Cancel</button>}
              {canManage && finished(item) && item.final_decision !== "PASS" && (
                <button className="p-btn" disabled={Boolean(busy)} onClick={() => retry(item.id)}><RotateCcw size={16} /> {busy === "retry" ? "Starting…" : "New attempt"}</button>
              )}
              <span style={{ flex: 1 }} />
              {canReport ? (
                <>
                  <button className="p-btn" disabled={Boolean(busy)} onClick={() => downloadJson(item.id)}><Download size={16} /> {busy === "json" ? "Preparing…" : "JSON"}</button>
                  <button className="p-btn primary" disabled={Boolean(busy)} onClick={() => downloadPdf(item.id)}><FileText size={16} /> {busy === "pdf" ? "Preparing…" : "PDF report"}</button>
                </>
              ) : <span className="p-small p-muted">Reports with identity data are for owners and admins.</span>}
            </div>
          ) : undefined}>
          <ErrorAlert error={detail.error} onRetry={detail.reload} />
          {actionError && <ErrorAlert error={actionError} />}
          {item?.environment === "SANDBOX" && <Alert tone="warning">Sandbox: test data. Results may be simulated and are never billed.</Alert>}
          {detail.loading && !item ? <Loading /> : item && (
            <>
              <div className="p-tabs" role="tablist">
                {TABS.map((name) => <button key={name} role="tab" aria-selected={tab === name} className={`p-tab ${tab === name ? "active" : ""}`} onClick={() => setTab(name)}>{name}</button>)}
              </div>
              {tab === "Acceptance"
                ? <AcceptancePanel item={item} environment={environment} onDone={(text) => { setNotice(text); detail.reload(); list.reload(); }} />
                : <Section item={item} tab={tab} />}
            </>
          )}
        </Modal>
      )}
      {confirmCancel && item && (
        <Modal title="Cancel this verification?" onClose={() => setConfirmCancel(false)}
          footer={<><button className="p-btn" onClick={() => setConfirmCancel(false)}>Keep it</button><button className="p-btn danger" disabled={busy === "cancel"} onClick={() => cancel(item.id)}>{busy === "cancel" ? "Cancelling…" : "Cancel verification"}</button></>}>
          <p>{item.reference_id} stops at once and your customer can no longer finish it. You can start a new attempt afterwards. This is recorded in your activity log.</p>
        </Modal>
      )}
      {reporting && item && (
        <ReportIssue id={item.id} environment={environment} onClose={() => setReporting(false)}
          onDone={() => { setReporting(false); setNotice("Issue sent to KYC support. You can follow it in the Support tab."); setTab("Support"); detail.reload(); }} />
      )}
    </>
  );
}

/** KYC verifications, plus face recognition requests as a second kind of verification history. */
export default function VerificationsPage() {
  const { environment, can } = usePortal();
  const [kind, setKind] = useState<"kyc" | "face">("kyc");
  if (!can("face_recognition:run")) return <KycVerifications />;
  return (
    <>
      <div className="p-tabs" role="tablist" style={{ marginBottom: 12 }}>
        <button role="tab" aria-selected={kind === "kyc"} className={kind === "kyc" ? "active" : ""} onClick={() => setKind("kyc")}>KYC verifications</button>
        <button role="tab" aria-selected={kind === "face"} className={kind === "face" ? "active" : ""} onClick={() => setKind("face")}>Face recognition</button>
      </div>
      {kind === "kyc" ? <KycVerifications /> : (
        <>
          <PageHead title="Face recognition history" description={<>Recognition requests in the <EnvBadge environment={environment} /> environment.</>} />
          <FaceRecognitionHistory environment={environment} />
        </>
      )}
    </>
  );
}
