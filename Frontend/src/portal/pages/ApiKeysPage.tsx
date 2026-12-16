import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { KeyRound, Lock, Plus, RotateCw, ShieldAlert, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import { del, get, post } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import type { Environment, EnvironmentInfo } from "../types";
import { Alert, CopyButton, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Spinner, StatusBadge } from "../components/ui";
import { dateTime, relative } from "../format";
import { Select } from "../components/Select";

export interface ApiKey {
  id: string;
  environment: Environment;
  name: string;
  key_prefix: string;
  permissions: string[];
  status: "ACTIVE" | "REVOKED" | "EXPIRED";
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  rate_limit_per_minute: number;
  allowed_cidrs: string[];
  rotated_from_id: string | null;
  rotated_at: string | null;
}

interface Scope { scope: string; description: string; default: boolean; sensitive_in_production: boolean }
interface Issued { key: ApiKey; secret: string; notice: string; previous?: ApiKey }

const EXPIRY_OPTIONS: [string, string][] = [["", "Never"], ["30", "30 days"], ["90", "90 days"], ["180", "180 days"], ["365", "1 year"]];
const GRACE_OPTIONS: [number, string][] = [[0, "Immediately"], [1, "After 1 hour"], [24, "After 24 hours"], [72, "After 72 hours"]];

/** QR code the KYC Simulator app scans to connect to this sandbox. Sandbox keys only. */
function SimulatorCode({ organizationId, secret }: { organizationId: string; secret: string }) {
  const [image, setImage] = useState("");
  useEffect(() => {
    const payload = JSON.stringify({ kyc_simulator: 1, server: window.location.origin, organization_id: organizationId, api_key: secret });
    QRCode.toDataURL(payload, { margin: 1, width: 220, errorCorrectionLevel: "M" }).then(setImage).catch(() => setImage(""));
  }, [organizationId, secret]);
  if (!image) return null;
  return (
    <div className="p-sim-code">
      <img src={image} width={180} height={180} alt="QR code to connect the KYC Simulator app" />
      <div>
        <strong>Test on your phone</strong>
        <p className="p-small p-muted">Open the KYC Simulator app and tap <em>Scan QR code</em>. It connects this sandbox key so you can run the full verification on the phone. This code contains the secret: don't share it.</p>
      </div>
    </div>
  );
}

function SecretModal({ issued, organizationId, onClose }: { issued: Issued; organizationId?: string; onClose: () => void }) {
  const [stored, setStored] = useState(false);
  return (
    <Modal title={issued.previous ? "Key rotated" : "API key created"} onClose={() => stored && onClose()}
      footer={<button className="p-btn primary" disabled={!stored} onClick={onClose}>Done</button>}>
      <div className="p-stack">
        <Alert tone="warning" title="Copy the secret now">{issued.notice}</Alert>
        <div className="p-secret"><code>{issued.secret}</code><CopyButton value={issued.secret} /></div>
        {issued.key.environment === "SANDBOX" && organizationId && <SimulatorCode organizationId={organizationId} secret={issued.secret} />}
        <dl className="p-kv">
          <dt>Name</dt><dd>{issued.key.name}</dd>
          <dt>Environment</dt><dd><EnvBadge environment={issued.key.environment} /></dd>
          <dt>Permissions</dt><dd>{issued.key.permissions.join(", ")}</dd>
          {issued.previous && <><dt>Previous key</dt><dd>{issued.previous.status === "REVOKED" ? "Revoked now" : `Stops working ${dateTime(issued.previous.expires_at)}`}</dd></>}
        </dl>
        <label className="p-check"><input type="checkbox" checked={stored} onChange={(event) => setStored(event.target.checked)} />I have stored this secret somewhere safe.</label>
      </div>
    </Modal>
  );
}

function CreateKeyModal({ environment, scopes, rpm, onClose, onIssued }: {
  environment: Environment; scopes: Scope[]; rpm: number; onClose: () => void; onIssued: (issued: Issued) => void;
}) {
  const { can } = usePortal();
  const [name, setName] = useState("");
  // No permission picker: a key gets every permission this user may grant here.
  const chosen = scopes.filter((item) => !(environment === "PRODUCTION" && item.sensitive_in_production && !can("keys:manage_live")))
    .map((item) => item.scope);
  const [expires, setExpires] = useState("");
  const [cidrs, setCidrs] = useState("");
  const [rate, setRate] = useState(String(rpm));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async () => {
    setBusy(true); setError("");
    try {
      const networks = cidrs.split(/[\s,]+/).map((item) => item.trim()).filter(Boolean);
      const issued = await post<Issued>("/api/partner/api-keys", {
        environment, name, permissions: chosen, expires_in_days: expires ? Number(expires) : null,
        allowed_cidrs: networks.length ? networks : null, rate_limit_per_minute: Number(rate) || null,
      });
      onIssued(issued);
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={`New ${environment === "SANDBOX" ? "sandbox" : "live"} API key`} onClose={onClose} wide
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={busy || !name.trim() || !chosen.length} onClick={submit}>{busy && <Spinner />}Create key</button></>}>
      <div className="p-stack">
        <ErrorAlert error={error} />
        <div className="p-form-grid">
          <Field label="Name" hint="Where the key is used, e.g. “Backend server”"><input className="p-input" value={name} maxLength={80} onChange={(event) => setName(event.target.value)} autoFocus /></Field>
          <Field label="Expires" custom><Select aria-label="Expires" value={expires} onChange={setExpires} options={EXPIRY_OPTIONS.map(([value, label]) => ({ value, label }))} /></Field>
          <Field label="Rate limit (requests per minute)" hint={`At most ${rpm} in this environment`}><input className="p-input" type="number" min={1} max={rpm} value={rate} onChange={(event) => setRate(event.target.value)} /></Field>
          <Field label="IP allow-list" hint="CIDRs separated by commas or spaces. Empty: your company allow-list, or any address."><input className="p-input" placeholder="203.0.113.0/24" value={cidrs} onChange={(event) => setCidrs(event.target.value)} /></Field>
        </div>
      </div>
    </Modal>
  );
}

export default function ApiKeysPage() {
  const { environment, can, me } = usePortal();
  const keys = useAsync((signal) => get<{ items: ApiKey[] }>("/api/partner/api-keys", { environment }, signal), [environment]);
  const meta = useAsync(async (signal) => {
    const [scopes, envs] = await Promise.all([
      get<{ scopes: Scope[] }>("/api/partner/api-keys/scopes", undefined, signal),
      get<{ environments: EnvironmentInfo[] }>("/api/partner/environments", undefined, signal),
    ]);
    return { scopes: scopes.scopes, envs: envs.environments };
  }, []);
  const [creating, setCreating] = useState(false);
  const [issued, setIssued] = useState<Issued | null>(null);
  const [rotating, setRotating] = useState<ApiKey | null>(null);
  const [grace, setGrace] = useState(24);
  const [revoking, setRevoking] = useState<ApiKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");

  const info = meta.data?.envs.find((item) => item.environment === environment);
  const orgId = me?.environments[environment]?.organization_id;
  const manage = can(environment === "PRODUCTION" ? "keys:manage_live" : "keys:manage");
  const available = Boolean(info?.available);

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true); setActionError("");
    try { await action(); await keys.reload(); } catch (caught) { setActionError((caught as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="p-stack" style={{ gap: 20 }}>
      <PageHead title="API keys" description={<>Keys for the <EnvBadge environment={environment} /> environment. Secrets are shown once and stored only as hashes.</>}
        actions={manage && available && <button className="p-btn primary" onClick={() => setCreating(true)} disabled={!meta.data}><Plus size={15} />Create key</button>} />
      <ErrorAlert error={meta.error || actionError} />
      {environment === "PRODUCTION" && meta.data && !available && (
        <Alert tone="info" title="Production keys are locked">
          Live keys can be created after your Go Live request is approved. Until then, build and test with sandbox keys.
        </Alert>
      )}
      {info && orgId && (
        <div className="p-card p-card-pad">
          <dl className="p-kv">
            <dt>API base URL</dt><dd className="p-row"><code>{info.api_base_url}</code><CopyButton value={info.api_base_url} /></dd>
            <dt>X-Organization-ID</dt><dd className="p-row"><code>{orgId}</code><CopyButton value={orgId} /></dd>
            <dt>Key prefix</dt><dd><code>{info.key_prefix}</code> — a key only works in its own environment</dd>
            {info.quota && <><dt>Rate limit ceiling</dt><dd>{info.quota.requests_per_minute} requests per minute per key</dd></>}
          </dl>
        </div>
      )}
      <div className="p-card">
        {keys.loading && !keys.data ? <Loading /> : keys.error ? <div className="p-card-pad"><ErrorAlert error={keys.error} onRetry={keys.reload} /></div> : !keys.data?.items.length ? (
          <Empty title="No API keys yet" icon={<KeyRound size={32} />}
            action={manage && available ? <button className="p-btn primary" onClick={() => setCreating(true)}><Plus size={15} />Create your first key</button> : undefined}>
            {available ? "Create a key to call the KYC API from your servers." : "This environment is not available yet."}
          </Empty>
        ) : (
          <div className="p-table-wrap">
            <table className="p-table">
              <thead><tr><th>Name</th><th>Key</th><th>Permissions</th><th>Status</th><th>Last used</th><th>Expires</th><th>Created</th>{manage && <th />}</tr></thead>
              <tbody>
                {keys.data.items.map((key) => (
                  <tr key={key.id}>
                    <td><strong>{key.name}</strong>{key.allowed_cidrs.length > 0 && <div className="p-small p-muted"><Lock size={11} /> {key.allowed_cidrs.join(", ")}</div>}
                      {key.rotated_at && <div className="p-small p-muted">Rotated {relative(key.rotated_at)}</div>}</td>
                    <td><code>{key.key_prefix}…</code></td>
                    <td className="p-small">{key.permissions.join(", ")}</td>
                    <td><StatusBadge status={key.status} /></td>
                    <td className="p-small">{key.last_used_at ? relative(key.last_used_at) : "Never"}</td>
                    <td className="p-small">{key.expires_at ? dateTime(key.expires_at) : "Never"}</td>
                    <td className="p-small">{dateTime(key.created_at)}</td>
                    {manage && (
                      <td style={{ whiteSpace: "nowrap" }}>
                        {key.status === "ACTIVE" && <>
                          <button className="p-btn small" onClick={() => setRotating(key)}><RotateCw size={13} />Rotate</button>{" "}
                          <button className="p-btn small danger" onClick={() => setRevoking(key)}><Trash2 size={13} />Revoke</button>
                        </>}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <p className="p-small p-muted">Every create, rotate and revoke is recorded in your audit trail. See the <Link to="/partner/docs">documentation</Link> for how to authenticate.</p>

      {creating && meta.data && info?.quota && (
        <CreateKeyModal environment={environment} scopes={meta.data.scopes} rpm={info.quota.requests_per_minute}
          onClose={() => setCreating(false)} onIssued={(value) => { setCreating(false); setIssued(value); keys.reload(); }} />
      )}
      {issued && <SecretModal issued={issued} organizationId={orgId} onClose={() => setIssued(null)} />}
      {rotating && (
        <Modal title={`Rotate “${rotating.name}”`} onClose={() => setRotating(null)}
          footer={<><button className="p-btn" onClick={() => setRotating(null)}>Cancel</button>
            <button className="p-btn primary" disabled={busy} onClick={() => act(async () => {
              const result = await post<Issued>(`/api/partner/api-keys/${rotating.id}/rotate`, { grace_hours: grace });
              setRotating(null); setIssued(result);
            })}>{busy && <Spinner />}Rotate key</button></>}>
          <div className="p-stack">
            <p>A new secret is issued with the same name, permissions, IP allow-list and rate limit.</p>
            <Field label="Old key stops working"><select className="p-select" value={grace} onChange={(event) => setGrace(Number(event.target.value))}>{GRACE_OPTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
          </div>
        </Modal>
      )}
      {revoking && (
        <Modal title="Revoke API key" onClose={() => setRevoking(null)}
          footer={<><button className="p-btn" onClick={() => setRevoking(null)}>Cancel</button>
            <button className="p-btn danger" disabled={busy} onClick={() => act(async () => { await del(`/api/partner/api-keys/${revoking.id}`); setRevoking(null); })}>{busy && <Spinner />}Revoke now</button></>}>
          <Alert tone="danger" title={`“${revoking.name}” (${revoking.key_prefix}…) stops working immediately`}>
            <ShieldAlert size={13} /> Requests using it will get 401. This cannot be undone.
          </Alert>
        </Modal>
      )}
    </div>
  );
}
