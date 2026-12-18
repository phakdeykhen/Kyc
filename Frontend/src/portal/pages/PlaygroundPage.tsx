import { useCallback, useEffect, useState } from "react";
import QRCode from "qrcode";
import { Cpu, ExternalLink, FlaskConical, Pencil, Play, Plus, RefreshCw, Shuffle, Trash2, UserRound } from "lucide-react";
import { del, get, post, put } from "../api";
import { usePortal } from "../usePortal";
import { ScenarioRunner } from "./FaceRecognitionPage";
import { useAsync } from "../useAsync";
import { applicantLink } from "@/pages/verify/applicantLink";
import { Alert, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, SimulatedBadge, Spinner, StatusBadge } from "../components/ui";
import { dateOnly, dateTime, humanize } from "../format";
import { Select } from "../components/Select";
import { CountrySelect } from "../components/CountrySelect";

type SessionKind = "OCR" | "MRZ" | "FACE_MATCH" | "LIVENESS" | "FULL";

interface Catalog {
  session_kinds: { kind: SessionKind; label: string; verification_level: string }[];
  document_types: string[];
  applicant_document_types: string[];
  nfc_scenarios: { scenario: string; description: string }[];
  face_match_thresholds: { pass: number; fail: number };
  data_policy: string;
}

interface Applicant {
  id: string; full_name: string; date_of_birth: string; gender: string | null; nationality: string; document_type: string;
  document_number: string; expiry_date: string; test_email: string | null; test_phone: string | null; created_at: string;
}

interface Run {
  id: string; kind: string; label: string; status: "IN_PROGRESS" | "COMPLETED" | "FAILED"; decision: "PASS" | "REVIEW" | "FAIL" | null;
  simulated: boolean; engine: string; applicant_id: string | null; session_id: string | null; error_code: string | null;
  processing_ms: number; result: RunResult; created_at: string; completed_at: string | null;
}

interface RunResult {
  // Session runs
  session_status?: string;
  checks?: Record<string, string>;
  document?: { type: string; country: string | null; expiry_status: string } | null;
  mrz?: { format: string; mrz_valid: boolean; field_consistency: Record<string, string> } | null;
  face_match?: { score: number | null; result: string; model: string; calibrated: boolean } | null;
  liveness?: string | null;
  decision?: { result: string; reason_codes: string[]; policy_version: string } | null;
  // Simulated NFC runs
  scenario?: string;
  scenario_description?: string;
  simulation_notice?: string;
  nfc_status?: string;
  reasons?: string[];
  passive_authentication?: { signature_valid: boolean | null; dsc_trusted: boolean | null; data_group_hashes: Record<string, string> } | null;
  active_authentication?: boolean | null;
  data_groups_read?: string[];
  applicant_consistency?: Record<string, string> | null;
}

interface Capture { session_id: string; organization_id: string; client_token: string; expires_at: string }

const KIND_HELP: Record<SessionKind, string> = {
  OCR: "Upload a document; the OCR engine reads its fields and data checks run.",
  MRZ: "Upload a passport data page or the back of an ID card; the MRZ is read and its check digits verified.",
  FACE_MATCH: "Document, then a selfie; the face on the document is compared with the selfie.",
  LIVENESS: "Document, selfie and the active liveness challenge.",
  FULL: "The complete flow: document, selfie, liveness and the risk engine's decision.",
};

const EMPTY_APPLICANT = {
  full_name: "", date_of_birth: "", gender: "F", nationality: "UTO", document_type: "PASSPORT", document_number: "", expiry_date: "",
  test_email: "", test_phone: "",
};

function ApplicantModal({ initial, documentTypes, onClose, onSaved }: {
  initial: Applicant | null; documentTypes: string[]; onClose: () => void; onSaved: () => void;
}) {
  const [form, setForm] = useState(() => initial ? {
    ...initial, gender: initial.gender ?? "", test_email: initial.test_email ?? "", test_phone: initial.test_phone ?? "",
  } : EMPTY_APPLICANT);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (key: keyof typeof EMPTY_APPLICANT, value: string) => setForm((current) => ({ ...current, [key]: value }));
  const generate = async () => {
    try {
      const generated = await get<typeof EMPTY_APPLICANT>("/api/partner/playground/applicants/synthetic");
      setForm({ ...EMPTY_APPLICANT, ...generated, test_email: generated.test_email ?? "", test_phone: generated.test_phone ?? "" });
    } catch (caught) { setError((caught as Error).message); }
  };
  const save = async () => {
    setBusy(true); setError("");
    const body = { full_name: form.full_name, date_of_birth: form.date_of_birth, gender: form.gender || null, nationality: form.nationality,
      document_type: form.document_type, document_number: form.document_number, expiry_date: form.expiry_date,
      test_email: form.test_email || null, test_phone: form.test_phone || null, synthetic_data_confirmed: confirmed };
    try {
      if (initial) await put(`/api/partner/playground/applicants/${initial.id}`, body);
      else await post("/api/partner/playground/applicants", body);
      onSaved();
    } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title={initial ? "Edit test applicant" : "New test applicant"} onClose={onClose} wide
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={busy || !confirmed} onClick={save}>{busy && <Spinner />}Save</button></>}>
      <div className="p-stack">
        <ErrorAlert error={error} />
        <div className="p-row" style={{ justifyContent: "space-between" }}>
          <span className="p-small p-muted">Fictional people only. UTO is ICAO's specimen state, so generated data can never match a real document.</span>
          <button className="p-btn small" onClick={generate}><Shuffle size={13} />Generate synthetic</button>
        </div>
        <div className="p-form-grid">
          <Field label="Full name"><input className="p-input" value={form.full_name} onChange={(event) => set("full_name", event.target.value)} /></Field>
          <Field label="Date of birth"><input className="p-input" type="date" value={form.date_of_birth} onChange={(event) => set("date_of_birth", event.target.value)} /></Field>
          <Field label="Gender"><select className="p-select" value={form.gender ?? ""} onChange={(event) => set("gender", event.target.value)}><option value="">Not set</option><option value="F">F</option><option value="M">M</option><option value="X">X</option></select></Field>
          <Field label="Nationality" hint="Three-letter code"><input className="p-input" maxLength={3} value={form.nationality} onChange={(event) => set("nationality", event.target.value.toUpperCase())} /></Field>
          <Field label="Document type"><select className="p-select" value={form.document_type} onChange={(event) => set("document_type", event.target.value)}>{documentTypes.map((item) => <option key={item} value={item}>{humanize(item)}</option>)}</select></Field>
          <Field label="Document number"><input className="p-input" value={form.document_number} onChange={(event) => set("document_number", event.target.value.toUpperCase())} /></Field>
          <Field label="Expiry date"><input className="p-input" type="date" value={form.expiry_date} onChange={(event) => set("expiry_date", event.target.value)} /></Field>
          <Field label="Test email (optional)"><input className="p-input" type="email" value={form.test_email ?? ""} onChange={(event) => set("test_email", event.target.value)} /></Field>
          <Field label="Test phone (optional)"><input className="p-input" value={form.test_phone ?? ""} onChange={(event) => set("test_phone", event.target.value)} /></Field>
        </div>
        <label className="p-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
          <span>This is synthetic data, or data I am explicitly authorised to use for testing. It is not a real customer's data.</span></label>
      </div>
    </Modal>
  );
}

function ResultDetails({ run, thresholds }: { run: Run; thresholds?: { pass: number; fail: number } }) {
  const result = run.result as RunResult;
  if (run.kind === "NFC") {
    const passive = result.passive_authentication ?? null;
    return (
      <div className="p-stack">
        <Alert tone="warning" title="Simulated NFC">{result.simulation_notice}</Alert>
        <dl className="p-kv">
          <dt>Scenario</dt><dd>{humanize(result.scenario ?? "")}: {result.scenario_description}</dd>
          <dt>Chip status</dt><dd><code>{result.nfc_status}</code></dd>
          <dt>Signature valid</dt><dd>{String(passive?.signature_valid ?? "—")}</dd>
          <dt>Issuer trusted</dt><dd>{String(passive?.dsc_trusted ?? "—")}</dd>
          <dt>Data group hashes</dt><dd>{passive ? Object.entries(passive.data_group_hashes).map(([key, value]) => `${key}: ${value}`).join(", ") : "—"}</dd>
          <dt>Active Authentication</dt><dd>{result.active_authentication === null ? "Not supported by this chip" : result.active_authentication ? "Passed" : "Failed"}</dd>
          <dt>Data groups read</dt><dd>{(result.data_groups_read ?? []).join(", ")}</dd>
          {result.applicant_consistency && <><dt>Matches applicant</dt><dd>{Object.entries(result.applicant_consistency).map(([key, value]) => `${humanize(key)}: ${value}`).join(", ")}</dd></>}
          <dt>Reason codes</dt><dd>{result.reasons?.length ? result.reasons.join(", ") : "None"}</dd>
        </dl>
      </div>
    );
  }
  const face = result.face_match ?? null;
  const mrz = result.mrz ?? null;
  const decision = result.decision ?? null;
  const checks = result.checks ?? {};
  return (
    <dl className="p-kv">
      <dt>Session status</dt><dd><StatusBadge status={result.session_status} /></dd>
      {result.document && <><dt>Document</dt><dd>{humanize(result.document.type)}, expiry {result.document.expiry_status.toLowerCase()}</dd></>}
      {mrz && <><dt>MRZ</dt><dd>{mrz.format}, check digits {mrz.mrz_valid ? "valid" : "invalid"}{Object.keys(mrz.field_consistency).length > 0 && ` · ${Object.entries(mrz.field_consistency).map(([key, value]) => `${humanize(key)}: ${value}`).join(", ")}`}</dd></>}
      {face && <><dt>Face match</dt><dd>{face.score != null && <>Score {face.score.toFixed(3)} → </>}<StatusBadge status={face.result} /> {thresholds && <span className="p-small p-muted">(pass ≥ {thresholds.pass}, fail &lt; {thresholds.fail}; {face.calibrated ? "calibrated" : "uncalibrated"} {face.model})</span>}</dd></>}
      {result.liveness && <><dt>Liveness</dt><dd><StatusBadge status={result.liveness} /></dd></>}
      {decision && <><dt>Risk decision</dt><dd><StatusBadge status={decision.result} /> {decision.reason_codes.join(", ")} <span className="p-small p-muted">({decision.policy_version})</span></dd></>}
      {Object.keys(checks).length > 0 && <><dt>All checks</dt><dd className="p-small">{Object.entries(checks).map(([key, value]) => `${humanize(key)}: ${value}`).join(" · ")}</dd></>}
      <dt>Engine</dt><dd className="p-small">{run.engine}</dd>
    </dl>
  );
}

function CapturePanel({ run, capture, onRefresh }: { run: Run; capture: Capture; onRefresh: () => void }) {
  const link = applicantLink(capture.session_id, capture.organization_id, capture.client_token);
  const [qr, setQr] = useState("");
  useEffect(() => {
    let cancelled = false;
    QRCode.toDataURL(link, { margin: 1, width: 200, errorCorrectionLevel: "M" }).then((url) => { if (!cancelled) setQr(url); }).catch(() => setQr(""));
    return () => { cancelled = true; };
  }, [link]);
  return (
    <div className="p-card p-card-pad p-stack">
      <div className="p-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
        <div><strong>{run.label}</strong> <EnvBadge environment="SANDBOX" /> <StatusBadge status={run.status} /></div>
        <button className="p-btn small" onClick={onRefresh}><RefreshCw size={13} />Refresh</button>
      </div>
      <div className="p-row" style={{ alignItems: "flex-start", gap: 20, flexWrap: "wrap" }}>
        <div className="p-stack" style={{ flex: "1 1 280px" }}>
          <p style={{ margin: 0 }}>Capture this sandbox session in the hosted verification flow, on this computer or on a phone. The real engines process it; this page updates as checks finish.</p>
          <div><a className="p-btn primary" href={link} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} />Open capture</a></div>
          <p className="p-small p-muted" style={{ margin: 0 }}>The link carries a short-lived session token that only works for this session (expires {dateTime(capture.expires_at)}). Session <code>{capture.session_id}</code>.</p>
        </div>
        {qr && <img src={qr} width={160} height={160} alt="QR code to continue the capture on a phone" style={{ borderRadius: 8, background: "#fff", padding: 6 }} />}
      </div>
    </div>
  );
}

function RunTab({ catalog, applicants }: { catalog: Catalog; applicants: Applicant[] }) {
  const [kind, setKind] = useState<SessionKind>("FULL");
  const [documentType, setDocumentType] = useState("PASSPORT");
  const [country, setCountry] = useState("KH");
  const [applicantId, setApplicantId] = useState("");
  const [scenario, setScenario] = useState("GENUINE");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [active, setActive] = useState<{ run: Run; capture: Capture } | null>(null);
  const [nfc, setNfc] = useState<Run | null>(null);

  const refresh = useCallback(async () => {
    if (!active) return;
    try {
      const run = await get<Run>(`/api/partner/playground/runs/${active.run.id}`);
      setActive((current) => current && current.run.id === run.id ? { ...current, run } : current);
    } catch (caught) { setError((caught as Error).message); }
  }, [active]);

  useEffect(() => {
    if (!active || active.run.status !== "IN_PROGRESS") return;
    const timer = window.setInterval(refresh, 4000);
    return () => window.clearInterval(timer);
  }, [active, refresh]);

  const start = async () => {
    setBusy(true); setError("");
    try {
      setActive(await post<{ run: Run; capture: Capture }>("/api/partner/playground/runs", {
        kind, document_type: documentType, country, applicant_id: applicantId || null,
      }));
    } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
  };
  const simulate = async () => {
    setBusy(true); setError("");
    try { setNfc(await post<Run>("/api/partner/playground/nfc-simulations", { scenario, applicant_id: applicantId || null })); }
    catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="p-stack" style={{ gap: 16 }}>
      <ErrorAlert error={error} />
      <div className="p-card p-card-pad p-stack">
        <h2 style={{ margin: 0 }}>Verification test</h2>
        <div className="p-grid p-grid-3">
          {catalog.session_kinds.map((item) => (
            <button key={item.kind} type="button" className={`p-card p-card-pad ${kind === item.kind ? "p-selected" : ""}`} onClick={() => setKind(item.kind)}
              style={{ textAlign: "left", cursor: "pointer", borderColor: kind === item.kind ? "var(--p-accent)" : undefined }} aria-pressed={kind === item.kind}>
              <strong>{item.label}</strong>
              <div className="p-small p-muted" style={{ marginTop: 4 }}>{KIND_HELP[item.kind]}</div>
            </button>
          ))}
        </div>
        <div className="p-form-grid">
          <Field label="Document type" required custom><Select value={documentType} onChange={setDocumentType} aria-label="Document type" options={catalog.document_types.map((item) => ({ value: item, label: humanize(item) }))} /></Field>
          <Field label="Issuing country" required custom><CountrySelect value={country} onChange={setCountry} required /></Field>
          <Field label="Test applicant" optional full custom><Select value={applicantId} onChange={setApplicantId} aria-label="Test applicant" searchable searchPlaceholder="Search test applicants"
            options={[{ value: "", label: "None" }, ...applicants.map((item) => ({ value: item.id, label: `${item.full_name} · ${item.document_number}` }))]} /></Field>
        </div>
        <div><button className="p-btn primary" disabled={busy} onClick={start}>{busy && <Spinner />}<Play size={14} />Start sandbox session</button></div>
      </div>
      {active && (
        <>
          {active.run.status === "IN_PROGRESS" ? <CapturePanel run={active.run} capture={active.capture} onRefresh={refresh} /> : (
            <div className="p-card p-card-pad p-stack">
              <div className="p-row"><strong>{active.run.label}</strong><StatusBadge status={active.run.decision ?? active.run.status} />
                {active.run.error_code && <span className="p-small p-muted">{humanize(active.run.error_code)}</span>}
                <span className="p-small p-muted">{(active.run.processing_ms / 1000).toFixed(1)} s</span></div>
              <ResultDetails run={active.run} thresholds={catalog.face_match_thresholds} />
            </div>
          )}
        </>
      )}
      <div className="p-card p-card-pad p-stack">
        <div className="p-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
          <h2 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8 }}><Cpu size={16} />NFC chip check</h2><SimulatedBadge label="Simulated: no chip hardware" />
        </div>
        <p className="p-muted" style={{ margin: 0 }}>Browsers cannot read chips, so this builds a synthetic ePassport chip (from the selected test applicant) signed by a fictional test PKI, then runs the real server-side chip verification on it.</p>
        <Field label="Scenario" custom><Select value={scenario} onChange={setScenario} aria-label="Scenario" options={catalog.nfc_scenarios.map((item) => ({ value: item.scenario, label: humanize(item.scenario) }))} /></Field>
        <p className="p-small p-muted" style={{ margin: 0 }}>{catalog.nfc_scenarios.find((item) => item.scenario === scenario)?.description}</p>
        <div><button className="p-btn" disabled={busy} onClick={simulate}>{busy && <Spinner />}Run simulated NFC check</button></div>
        {nfc && <div className="p-stack"><div className="p-row"><StatusBadge status={nfc.decision} /><span className="p-small p-muted">{nfc.processing_ms} ms</span></div><ResultDetails run={nfc} /></div>}
      </div>
    </div>
  );
}

function ApplicantsTab({ catalog, applicants, loading, onChanged }: { catalog: Catalog; applicants: Applicant[]; loading: boolean; onChanged: () => void }) {
  const [editing, setEditing] = useState<Applicant | null | "new">(null);
  const [error, setError] = useState("");
  const remove = async (item: Applicant) => {
    if (!window.confirm(`Delete test applicant ${item.full_name}?`)) return;
    try { await del(`/api/partner/playground/applicants/${item.id}`); onChanged(); } catch (caught) { setError((caught as Error).message); }
  };
  return (
    <div className="p-stack">
      <ErrorAlert error={error} />
      <div><button className="p-btn primary" onClick={() => setEditing("new")}><Plus size={14} />New test applicant</button></div>
      <div className="p-card">
        {loading ? <Loading /> : !applicants.length ? <Empty title="No test applicants" icon={<UserRound size={32} />}>Create fictional applicants to reuse across tests.</Empty> : (
          <div className="p-table-wrap"><table className="p-table">
            <thead><tr><th>Name</th><th>Date of birth</th><th>Nationality</th><th>Document</th><th>Expires</th><th /></tr></thead>
            <tbody>{applicants.map((item) => (
              <tr key={item.id}>
                <td><strong>{item.full_name}</strong> <span className="p-badge accent">synthetic</span></td><td>{dateOnly(item.date_of_birth)}</td><td>{item.nationality}</td>
                <td>{humanize(item.document_type)} <code>{item.document_number}</code></td><td>{dateOnly(item.expiry_date)}</td>
                <td style={{ whiteSpace: "nowrap" }}><button className="p-btn small" onClick={() => setEditing(item)}><Pencil size={13} />Edit</button>{" "}
                  <button className="p-btn small danger" onClick={() => remove(item)}><Trash2 size={13} />Delete</button></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
      {editing && <ApplicantModal initial={editing === "new" ? null : editing} documentTypes={catalog.applicant_document_types}
        onClose={() => setEditing(null)} onSaved={() => { setEditing(null); onChanged(); }} />}
    </div>
  );
}

function HistoryTab({ catalog }: { catalog: Catalog }) {
  const runs = useAsync((signal) => get<{ items: Run[] }>("/api/partner/playground/runs", { limit: 100 }, signal), []);
  const [open, setOpen] = useState<Run | null>(null);
  return (
    <div className="p-card">
      {runs.loading && !runs.data ? <Loading /> : runs.error ? <div className="p-card-pad"><ErrorAlert error={runs.error} onRetry={runs.reload} /></div> : !runs.data?.items.length ? (
        <Empty title="No test runs yet" icon={<FlaskConical size={32} />}>Runs you start appear here with their results.</Empty>
      ) : (
        <div className="p-table-wrap"><table className="p-table">
          <thead><tr><th>Test</th><th>Status</th><th>Result</th><th>Time</th><th>Started</th></tr></thead>
          <tbody>{runs.data.items.map((run) => (
            <tr key={run.id} className="clickable" onClick={() => setOpen(run)}>
              <td>{run.label} {run.simulated && <SimulatedBadge />}</td><td><StatusBadge status={run.status} /></td>
              <td>{run.decision ? <StatusBadge status={run.decision} /> : run.error_code ? <span className="p-small p-muted">{humanize(run.error_code)}</span> : "—"}</td>
              <td className="p-small">{run.status === "IN_PROGRESS" ? "—" : `${(run.processing_ms / 1000).toFixed(1)} s`}</td>
              <td className="p-small">{dateTime(run.created_at)}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      {open && <Modal title={open.label} onClose={() => setOpen(null)} wide><ResultDetails run={open} thresholds={catalog.face_match_thresholds} /></Modal>}
    </div>
  );
}

export default function PlaygroundPage() {
  const { environment, setEnvironment, can } = usePortal();
  const [tab, setTab] = useState<"run" | "applicants" | "history" | "face">("run");
  const catalog = useAsync((signal) => get<Catalog>("/api/partner/playground/catalog", undefined, signal), []);
  const applicants = useAsync((signal) => get<{ items: Applicant[] }>("/api/partner/playground/applicants", undefined, signal), []);
  return (
    <div className="p-stack" style={{ gap: 20 }}>
      <PageHead title="Testing playground" description={<>Run real verifications against your <EnvBadge environment="SANDBOX" /> environment. Results never touch production.</>} />
      {environment === "PRODUCTION" && (
        <Alert tone="info" title="The playground always uses the sandbox">
          <div className="p-row"><span>You are viewing production elsewhere in the portal; tests here run in the sandbox only.</span><button className="p-btn small" onClick={() => setEnvironment("SANDBOX")}>Switch to sandbox</button></div>
        </Alert>
      )}
      <Alert tone="warning" title="Test data only">{catalog.data?.data_policy ?? "Use synthetic or explicitly authorised test data only."}</Alert>
      <ErrorAlert error={catalog.error || applicants.error} />
      <div className="p-tabs" role="tablist">
        {([["run", "Run a test"], ["applicants", "Test applicants"], ["history", "History"], ...(can("face_recognition:run") ? [["face", "Face recognition"]] as const : [])] as const).map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>
      {tab === "face" ? <ScenarioRunner /> : !catalog.data ? <Loading /> : tab === "run" ? <RunTab catalog={catalog.data} applicants={applicants.data?.items ?? []} />
        : tab === "applicants" ? <ApplicantsTab catalog={catalog.data} applicants={applicants.data?.items ?? []} loading={applicants.loading} onChanged={applicants.reload} />
        : <HistoryTab catalog={catalog.data} />}
    </div>
  );
}
