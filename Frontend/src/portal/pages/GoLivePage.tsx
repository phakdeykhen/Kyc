import { useState } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, Circle, Clock, Rocket, XCircle } from "lucide-react";
import { get, post } from "../api";
import { useAsync } from "../useAsync";
import type { GoLiveOverview } from "../types";
import { usePortal } from "../usePortal";
import { Alert, ErrorAlert, Field, Loading, PageHead, StatusBadge } from "../components/ui";
import { dateTime, number } from "../format";

const COMPLIANCE = [
  { key: "lawful_basis", text: "We have a lawful basis and each person's consent to verify their identity." },
  { key: "privacy_notice", text: "Our privacy notice tells people their ID document and face are processed for verification." },
  { key: "data_protection", text: "We protect verification results and identity data and keep them only as long as needed." },
  { key: "terms_accepted", text: "We accept the production terms of service, including per-verification billing." },
] as const;
type ComplianceKey = (typeof COMPLIANCE)[number]["key"];

const EMPTY = {
  production_use_case: "", estimated_monthly_volume: "", integration_status: "COMPLETE" as "COMPLETE" | "IN_PROGRESS",
  security_contact_name: "", security_contact_email: "", production_website: "",
  compliance: { lawful_basis: false, privacy_notice: false, data_protection: false, terms_accepted: false } as Record<ComplianceKey, boolean>,
};

/** Production access: sandbox readiness, the Go Live request and its review. */
export default function GoLivePage() {
  const { refresh } = usePortal();
  const { data, error, loading, reload } = useAsync((signal) => get<GoLiveOverview>("/api/partner/go-live", undefined, signal), []);
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const set = <K extends keyof typeof EMPTY>(key: K, value: (typeof EMPTY)[K]) => setForm((current) => ({ ...current, [key]: value }));

  const volume = Number(form.estimated_monthly_volume);
  const complete = form.production_use_case.trim().length >= 20 && volume >= 1 && form.security_contact_name.trim().length >= 2
    && form.security_contact_email.includes("@") && COMPLIANCE.every((item) => form.compliance[item.key]);

  const submit = async () => {
    setBusy(true);
    setSubmitError("");
    try {
      await post("/api/partner/go-live", {
        production_use_case: form.production_use_case, estimated_monthly_volume: volume,
        integration_status: form.integration_status, security_contact_name: form.security_contact_name,
        security_contact_email: form.security_contact_email,
        production_website: form.production_website.trim() || null, compliance: form.compliance,
      });
      setForm(EMPTY);
      await reload();
      await refresh();
    } catch (caught) {
      setSubmitError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const status = data?.production_status;
  const request = data?.request;
  const open = status === "SUBMITTED" || status === "UNDER_REVIEW";
  const steps = [
    { label: "Test in the sandbox", done: Boolean(data?.readiness.ready) },
    { label: "Request production access", done: Boolean(request) && status !== "REJECTED" },
    { label: "Platform review", done: status === "APPROVED" || status === "REJECTED", failed: status === "REJECTED" },
    { label: "Production keys", done: status === "APPROVED" },
  ];

  return (
    <>
      <PageHead title="Go live" description="Move from the sandbox to production: real verifications, kyc_live_ keys and production quotas."
        actions={<button className="p-btn" onClick={async () => { await reload(); await refresh(); }}>Refresh</button>} />
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <div className="p-card"><Loading /></div> : data && (
        <div className="p-stack">
          {status === "APPROVED" && <Alert tone="success" title="Production access approved">
            Switch to <strong>Production</strong> at the top of the page, then create a <code>kyc_live_</code> key on the <Link to="/partner/api-keys">API keys</Link> page.
            {request?.decision_note && <div className="p-small p-muted">Reviewer note: {request.decision_note}</div>}
          </Alert>}
          {open && <Alert tone="warning" title="Waiting for review">Your request was sent {request ? dateTime(request.submitted_at) : ""}. You will get production access as soon as it is approved. Keep using the sandbox meanwhile.</Alert>}
          {status === "REJECTED" && <Alert tone="danger" title="Not approved yet">{request?.decision_note ?? "Contact support for details."} You can fix this and send a new request below.</Alert>}
          {status === "SUSPENDED" && <Alert tone="danger" title="Production suspended">Production access is suspended. Contact support.</Alert>}

          <div className="p-card p-card-pad">
            <div className="p-grid p-grid-4">
              {steps.map((step) => (
                <div key={step.label} className="p-row" style={{ alignItems: "flex-start" }}>
                  {step.failed ? <XCircle color="var(--p-danger)" size={20} /> : step.done ? <CheckCircle2 color="var(--p-success)" size={20} /> : <Clock color="var(--p-faint)" size={20} />}
                  <strong>{step.label}</strong>
                </div>
              ))}
            </div>
          </div>

          <div className="p-card">
            <div className="p-card-head"><h2>Sandbox readiness</h2><StatusBadge status={data.readiness.ready ? "READY" : "NOT_READY"} /></div>
            <ul className="p-card-pad" style={{ listStyle: "none", margin: 0, display: "grid", gap: 10 }}>
              {data.readiness.checks.map((check) => (
                <li key={check.code} className="p-row" style={{ alignItems: "flex-start" }}>
                  {check.passed ? <CheckCircle2 color="var(--p-success)" size={18} /> : <Circle color={check.required ? "var(--p-danger)" : "var(--p-faint)"} size={18} />}
                  <div>
                    {check.label}{check.value !== null && <span className="p-muted"> · {number(check.value)}</span>}
                    <div className="p-small p-muted">{check.required ? "Required" : "Recommended"}</div>
                  </div>
                </li>
              ))}
            </ul>
            {!data.readiness.ready && <div className="p-card-pad p-small p-muted">
              Run a verification in the <Link to="/partner/playground">Testing playground</Link> or from your backend with a sandbox key, then press Refresh.
            </div>}
          </div>

          {data.can_submit && (
            <div className="p-card">
              <div className="p-card-head"><h2><Rocket size={18} style={{ verticalAlign: "-3px" }} /> Request production access</h2></div>
              <div className="p-card-pad p-stack">
                {submitError && <Alert tone="danger">{submitError}</Alert>}
                <div className="p-form-grid">
                  <Field label="How will you use identity verification in production?" full required hint="At least 20 characters: who is verified, when, and why.">
                    <textarea className="p-textarea" value={form.production_use_case} maxLength={2000}
                      onChange={(event) => set("production_use_case", event.target.value)} />
                  </Field>
                  <Field label="Expected verifications per month" required>
                    <input className="p-input" type="number" min={1} value={form.estimated_monthly_volume}
                      onChange={(event) => set("estimated_monthly_volume", event.target.value)} />
                  </Field>
                  <Field label="Integration" required>
                    <select className="p-select" value={form.integration_status}
                      onChange={(event) => set("integration_status", event.target.value as "COMPLETE" | "IN_PROGRESS")}>
                      <option value="COMPLETE">Finished and tested in the sandbox</option>
                      <option value="IN_PROGRESS">Almost finished</option>
                    </select>
                  </Field>
                  <Field label="Security contact name" required>
                    <input className="p-input" value={form.security_contact_name} onChange={(event) => set("security_contact_name", event.target.value)} />
                  </Field>
                  <Field label="Security contact email" required>
                    <input className="p-input" type="email" value={form.security_contact_email} onChange={(event) => set("security_contact_email", event.target.value)} />
                  </Field>
                  <Field label="Production website or app link" optional full>
                    <input className="p-input" value={form.production_website} onChange={(event) => set("production_website", event.target.value)} />
                  </Field>
                  {COMPLIANCE.map((item) => (
                    <label key={item.key} className="p-check full">
                      <input type="checkbox" checked={form.compliance[item.key]}
                        onChange={(event) => set("compliance", { ...form.compliance, [item.key]: event.target.checked })} />
                      <span>{item.text}</span>
                    </label>
                  ))}
                </div>
                <div><button className="p-btn primary" disabled={!complete || busy} onClick={submit}>{busy ? "Sending…" : "Send Go Live request"}</button></div>
              </div>
            </div>
          )}

          {request && (
            <div className="p-card">
              <div className="p-card-head"><h2>Latest request</h2><StatusBadge status={request.status} /></div>
              <dl className="p-kv p-card-pad">
                <dt>Use case</dt><dd>{request.production_use_case}</dd>
                <dt>Monthly volume</dt><dd>{number(request.estimated_monthly_volume)}</dd>
                <dt>Security contact</dt><dd>{request.security_contact_name} · {request.security_contact_email}</dd>
                <dt>Sent</dt><dd>{dateTime(request.submitted_at)}</dd>
                {request.reviewed_at && <><dt>Reviewed</dt><dd>{dateTime(request.reviewed_at)}</dd></>}
                {request.decision_note && <><dt>Reviewer note</dt><dd>{request.decision_note}</dd></>}
              </dl>
            </div>
          )}
        </div>
      )}
    </>
  );
}
