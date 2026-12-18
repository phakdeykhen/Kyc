import { useState } from "react";
import { AppWindow, KeyRound, Plus } from "lucide-react";
import { del, get, post, put } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { Alert, CopyButton, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, StatusBadge } from "../components/ui";
import { dateOnly, dateTime, humanize, number } from "../format";
import { documentLabel } from "@/lib/catalog";

interface Workflow {
  country: string; expected_document_type: string; verification_level: string;
  /** Other documents the person may choose on the verification page. */
  also_accept?: string[];
  /** Where the verification page may be used; a computer shows a QR code when it is "phone". */
  capture_device?: "any" | "phone" | "desktop";
  offer_face_recognition?: boolean;
}
interface Application {
  id: string; name: string; environment: string; status: string; workflows: Record<string, Workflow>; return_urls: string[];
  branding: { display_name: string; color?: string }; daily_session_quota: number; rate_limit_per_minute: number;
  active_credentials: number; verifications: number; created_at: string;
}
interface ApplicationList { items: Application[]; capabilities: { verification_levels: string[]; credential_scopes: string[] } }
interface Credential {
  id: string; name: string; key_prefix: string; scopes: string[]; status: string; created_at: string; expires_at: string | null;
  last_used_at: string | null;
}
interface Issued { credential: Credential; secret: string; notice: string }

const DOCUMENTS = ["KH_NATIONAL_ID", "KH_PASSPORT", "PASSPORT", "KH_NSSF", "NATIONAL_ID", "RESIDENCE_CARD", "DRIVING_LICENSE"];
const DEVICES: Record<string, string> = {
  any: "Phone or computer",
  phone: "Phone only (computer shows a QR code)",
  desktop: "Computer only",
};
const LEVELS: Record<string, string> = {
  DOCUMENT_FACE_LIVENESS: "Document + face match + liveness",
  DOCUMENT_FACE_LIVENESS_NFC: "Document + face match + liveness + NFC chip",
};

interface Draft { name: string; display_name: string; color: string; return_urls: string; workflows: (Workflow & { key: string })[] }
const blank: Draft = {
  name: "", display_name: "", color: "#164e63", return_urls: "",
  workflows: [{ key: "onboarding", country: "KH", expected_document_type: "KH_NATIONAL_ID", verification_level: "DOCUMENT_FACE_LIVENESS" }],
};
const EXAMPLE: Draft = {
  name: "OPS Wallet app", display_name: "OPS Wallet", color: "#164e63", return_urls: "https://wallet.example.com/kyc/done",
  workflows: [
    { key: "onboarding", country: "KH", expected_document_type: "KH_NATIONAL_ID", verification_level: "DOCUMENT_FACE_LIVENESS", also_accept: ["KH_PASSPORT"], capture_device: "any" },
    { key: "passport", country: "KH", expected_document_type: "KH_PASSPORT", verification_level: "DOCUMENT_FACE_LIVENESS" },
  ],
};
const toDraft = (app: Application): Draft => ({
  name: app.name, display_name: app.branding.display_name, color: app.branding.color ?? "#164e63", return_urls: app.return_urls.join("\n"),
  workflows: Object.entries(app.workflows).map(([key, value]) => ({ key, ...value })),
});

function ApplicationForm({ initial, environment, onSaved, onClose, id }: {
  initial: Draft; environment: string; id?: string; onSaved: () => void; onClose: () => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const setWorkflow = (index: number, change: Partial<Draft["workflows"][number]>) =>
    setDraft((current) => ({ ...current, workflows: current.workflows.map((row, at) => at === index ? { ...row, ...change } : row) }));
  const save = async () => {
    setSaving(true);
    setError("");
    const body = {
      name: draft.name.trim(),
      branding: { display_name: draft.display_name.trim() || draft.name.trim(), color: draft.color },
      return_urls: draft.return_urls.split(/\s+/).map((url) => url.trim()).filter(Boolean),
      workflows: Object.fromEntries(draft.workflows.map(({ key, ...rest }) => [key.trim(), {
        ...rest, also_accept: (rest.also_accept ?? []).filter((value) => value !== rest.expected_document_type),
        capture_device: rest.capture_device ?? "any", offer_face_recognition: rest.offer_face_recognition ?? false }])),
    };
    try {
      if (id) await put(`/api/partner/applications/${id}?environment=${environment}`, body);
      else await post(`/api/partner/applications?environment=${environment}`, body);
      onSaved();
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const valid = draft.name.trim() && draft.return_urls.trim() && draft.workflows.every((row) => /^[a-z0-9_-]{1,40}$/i.test(row.key.trim()));
  return (
    <Modal wide title={id ? "Edit application" : "New application"} onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={!valid || saving} onClick={save}>{saving ? "Saving…" : "Save"}</button></>}>
      <ErrorAlert error={error} />
      {!id && (
        <Alert tone="info" title="What is an application?">
          One application = one product of yours that checks people's ID, for example your mobile wallet app.
          <div style={{ marginTop: 8 }}><button className="p-btn small" onClick={() => setDraft(EXAMPLE)}>Fill with an example</button></div>
        </Alert>
      )}
      <div className="p-stack">
        <Field label="Application name" required hint="Only you see this. Example: OPS Wallet app.">
          <input className="p-input" maxLength={120} value={draft.name} placeholder="OPS Wallet app" onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
        </Field>
        <Field label="Name shown to your customers" hint="Shown at the top of the ID scan page your customer opens. Example: OPS Wallet.">
          <input className="p-input" maxLength={120} value={draft.display_name} placeholder="OPS Wallet" onChange={(event) => setDraft({ ...draft, display_name: event.target.value })} />
        </Field>
        <Field label="Brand colour" hint="Colour of the buttons on the ID scan page.">
          <input className="p-input" type="color" value={draft.color} onChange={(event) => setDraft({ ...draft, color: event.target.value })} />
        </Field>
        <Field label="Callback URLs" required hint="Where your customer is sent back after the ID scan. Must start with https://. One per line.">
          <textarea className="p-input" rows={2} value={draft.return_urls} onChange={(event) => setDraft({ ...draft, return_urls: event.target.value })} placeholder="https://wallet.example.com/kyc/done" />
        </Field>
        <div>
          <strong className="p-small">Verification services (workflows)</strong>
          <p className="p-small p-muted" style={{ margin: "4px 0 0" }}>
            A workflow says which ID to scan and which checks to run. Your server names the workflow ID when it starts a verification.
          </p>
          {draft.workflows.map((row, index) => (
            <div key={index} className="p-workflow-row">
              <label className="p-small">Workflow ID
                <input className="p-input" value={row.key} onChange={(event) => setWorkflow(index, { key: event.target.value })} placeholder="onboarding" />
              </label>
              <label className="p-small">Country
                <input className="p-input" value={row.country} maxLength={2} onChange={(event) => setWorkflow(index, { country: event.target.value.toUpperCase() })} placeholder="KH" />
              </label>
              <label className="p-small">Document to scan
                <select className="p-select" value={row.expected_document_type} onChange={(event) => setWorkflow(index, { expected_document_type: event.target.value })}>
                  {DOCUMENTS.map((value) => <option key={value} value={value}>{documentLabel(value)}</option>)}
                </select>
              </label>
              <label className="p-small">Checks
                <select className="p-select" value={row.verification_level} onChange={(event) => setWorkflow(index, { verification_level: event.target.value })}>
                  {Object.entries(LEVELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <label className="p-small">Device
                <select className="p-select" value={row.capture_device ?? "any"}
                        onChange={(event) => setWorkflow(index, { capture_device: event.target.value as Workflow["capture_device"] })}>
                  {Object.entries(DEVICES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <fieldset className="p-small" style={{ border: 0, padding: 0, margin: 0, gridColumn: "1 / -1" }}>
                <legend>Also accept (the person chooses)</legend>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 14px", marginTop: 4 }}>
                  {DOCUMENTS.filter((value) => value !== row.expected_document_type).map((value) => {
                    const checked = (row.also_accept ?? []).includes(value);
                    return (
                      <label key={value} style={{ display: "inline-flex", alignItems: "center", gap: 6, fontWeight: 400 }}>
                        <input type="checkbox" checked={checked} onChange={() => setWorkflow(index, {
                          also_accept: checked ? (row.also_accept ?? []).filter((item) => item !== value) : [...(row.also_accept ?? []), value] })} />
                        {documentLabel(value)}
                      </label>
                    );
                  })}
                </div>
              </fieldset>
              <label className="p-small" style={{ display: "inline-flex", alignItems: "center", gap: 6, fontWeight: 400, gridColumn: "1 / -1" }}>
                <input type="checkbox" checked={row.offer_face_recognition ?? false}
                       onChange={(event) => setWorkflow(index, { offer_face_recognition: event.target.checked })} />
                After KYC, ask the person if you may recognize their face next time (face check-in). Sandbox only for now.
              </label>
              {draft.workflows.length > 1 && <button className="p-btn small" onClick={() => setDraft({ ...draft, workflows: draft.workflows.filter((_, at) => at !== index) })}>Remove</button>}
            </div>
          ))}
          <button className="p-btn small" style={{ marginTop: 8 }} onClick={() => setDraft({ ...draft, workflows: [...draft.workflows, { ...blank.workflows[0], key: `workflow_${draft.workflows.length + 1}` }] })}>
            <Plus size={14} /> Add workflow
          </button>
        </div>
      </div>
    </Modal>
  );
}

function Credentials({ app, environment, canManage, onChanged }: { app: Application; environment: string; canManage: boolean; onChanged: () => void }) {
  const list = useAsync((signal) => get<{ items: Credential[] }>(`/api/partner/applications/${app.id}/credentials`, { environment }, signal), [app.id, environment]);
  const [name, setName] = useState("");
  const [issued, setIssued] = useState<Issued | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try { await action(); list.reload(); onChanged(); } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="p-stack">
      <ErrorAlert error={error || list.error} />
      {issued && (
        <Alert tone="warning" title="Copy the secret now">
          {issued.notice}
          <div className="p-row" style={{ marginTop: 8 }}><code style={{ wordBreak: "break-all" }}>{issued.secret}</code> <CopyButton value={issued.secret} /></div>
        </Alert>
      )}
      {canManage && app.status === "ACTIVE" && (
        <div className="p-filters">
          <input className="p-input" style={{ flex: 1, minWidth: 240 }} placeholder="Credential name, e.g. Backend server" value={name} maxLength={80} onChange={(event) => setName(event.target.value)} />
          <button className="p-btn primary" disabled={!name.trim() || busy} onClick={() => run(async () => {
            setIssued(await post<Issued>(`/api/partner/applications/${app.id}/credentials?environment=${environment}`, { name: name.trim() }));
            setName("");
          })}><KeyRound size={16} /> Create credential</button>
        </div>
      )}
      {list.loading && !list.data ? <Loading rows={2} /> : list.data && (list.data.items.length === 0 ? <p className="p-small p-muted">No credentials yet.</p> : (
        <div className="p-table-wrap">
          <table className="p-table">
            <thead><tr><th>Name</th><th>Key</th><th>Status</th><th>Expires</th><th>Last used</th><th /></tr></thead>
            <tbody>
              {list.data.items.map((key) => (
                <tr key={key.id}>
                  <td>{key.name}</td><td><code>{key.key_prefix}…</code></td><td><StatusBadge status={key.status} /></td>
                  <td className="p-small">{dateOnly(key.expires_at)}</td><td className="p-small">{key.last_used_at ? dateTime(key.last_used_at) : "Never"}</td>
                  <td>{canManage && key.status === "ACTIVE" && (
                    <button className="p-btn small danger" disabled={busy} onClick={() => run(async () => { await del(`/api/partner/applications/${app.id}/credentials/${key.id}?environment=${environment}`); })}>Revoke</button>
                  )}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

/** Applications: one per product or channel, with its workflows, callback URLs and credentials. */
export default function ApplicationsPage() {
  const { environment, can } = usePortal();
  const canManage = can("applications:manage");
  const list = useAsync((signal) => get<ApplicationList>("/api/partner/applications", { environment }, signal), [environment]);
  const [editing, setEditing] = useState<{ id?: string; draft: Draft } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const toggle = async (app: Application) => {
    setError("");
    try {
      await post(`/api/partner/applications/${app.id}/${app.status === "ACTIVE" ? "disable" : "enable"}?environment=${environment}`);
      list.reload();
    } catch (caught) {
      setError((caught as Error).message);
    }
  };
  const selected = list.data?.items.find((app) => app.id === open);
  return (
    <>
      <PageHead title="Applications" description={<>Each product or channel that verifies people, in the <EnvBadge environment={environment} /> environment.</>}
        actions={canManage && <button className="p-btn primary" onClick={() => setEditing({ draft: blank })}><Plus size={16} /> New application</button>} />
      <ErrorAlert error={error || list.error} onRetry={list.reload} />
      {list.loading && !list.data ? <Loading /> : list.data && (list.data.items.length === 0
        ? <div className="p-card"><Empty title="No applications yet" icon={<AppWindow size={22} />}
            action={canManage && <button className="p-btn primary" onClick={() => setEditing({ draft: blank })}>Create application</button>}>
            An application holds the verification workflows, callback URLs and its own credentials.
          </Empty></div>
        : (
          <div className="p-card">
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Application</th><th>Application ID</th><th>Workflows</th><th>Credentials</th><th>Verifications</th><th>Status</th><th /></tr></thead>
                <tbody>
                  {list.data.items.map((app) => (
                    <tr key={app.id}>
                      <td><strong>{app.name}</strong><div className="p-small p-faint">Created {dateOnly(app.created_at)}</div></td>
                      <td><code className="p-small">{app.id.slice(0, 8)}…</code> <CopyButton value={app.id} /></td>
                      <td className="p-small">{Object.keys(app.workflows).join(", ")}</td>
                      <td>{number(app.active_credentials)}</td>
                      <td>{number(app.verifications)}</td>
                      <td><StatusBadge status={app.status} /></td>
                      <td><button className="p-btn small" onClick={() => setOpen(app.id)}>Manage</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))}

      {selected && (
        <Modal wide title={selected.name} onClose={() => setOpen(null)}
          footer={canManage && <>
            <button className="p-btn" onClick={() => toggle(selected)}>{selected.status === "ACTIVE" ? "Disable" : "Enable"}</button>
            <button className="p-btn primary" onClick={() => { setEditing({ id: selected.id, draft: toDraft(selected) }); setOpen(null); }}>Edit</button>
          </>}>
          <dl className="p-kv">
            <dt>Application ID</dt><dd><code>{selected.id}</code> <CopyButton value={selected.id} /></dd>
            <dt>Environment</dt><dd><EnvBadge environment={environment} /></dd>
            <dt>Status</dt><dd><StatusBadge status={selected.status} /></dd>
            <dt>Callback URLs</dt><dd>{selected.return_urls.map((url) => <div key={url}><code>{url}</code></div>)}</dd>
            <dt>Workflows</dt><dd>{Object.entries(selected.workflows).map(([key, row]) => (
              <div key={key}><code>{key}</code>: {[row.expected_document_type, ...(row.also_accept ?? [])].map(documentLabel).join(" or ")} ({row.country}), {LEVELS[row.verification_level] ?? humanize(row.verification_level)}, {DEVICES[row.capture_device ?? "any"]}{row.offer_face_recognition ? ", offers face check-in" : ""}</div>
            ))}</dd>
            <dt>Limits</dt><dd>{number(selected.daily_session_quota)} sessions a day · {number(selected.rate_limit_per_minute)} requests a minute</dd>
          </dl>
          <h3 className="p-small" style={{ margin: "16px 0 8px" }}>{environment === "PRODUCTION" ? "Production" : "Sandbox"} credentials</h3>
          <Credentials app={selected} environment={environment} canManage={canManage} onChanged={list.reload} />
        </Modal>
      )}

      {editing && (
        <ApplicationForm initial={editing.draft} id={editing.id} environment={environment} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); list.reload(); }} />
      )}
    </>
  );
}
