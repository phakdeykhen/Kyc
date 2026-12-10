import { useCallback, useEffect, useState } from "react";
import Modal from "@/components/base/Modal";
import { apiJson, type ApiError } from "@/api/http";
import type { ApiKey } from "@/api/client";
import { useApiKey } from "@/auth/useStaffAuth";
import { DOCUMENT_LABELS } from "@/lib/catalog";

// /v1/applications: one entry per partner app (POS, HR, school, bank…). Each app gets its own
// credentials, return URLs, quota and webhook. Sandbox apps return simulated results only.

interface Application {
  id: string;
  name: string;
  mode: "sandbox" | "production";
  active: boolean;
  workflows: Record<string, { country: string; expected_document_type: string; verification_level: string }>;
  return_urls: string[];
  branding: { display_name?: string; color?: string } | null;
  daily_session_quota: number;
  rate_limit_per_minute: number;
}
interface Capabilities { kyc: { ready: boolean; reason_codes: string[] } }
interface Secret { title: string; label: string; value: string; note: string }
interface TestSession { sessionId: string; url: string; result: Record<string, unknown> | null }

const APP_SCOPES = ["sessions:write", "sessions:read", "results:checks"];
const OUTCOMES = ["VERIFIED", "MANUAL_REVIEW", "REJECTED", "EXPIRED"] as const;
const HOSTED_DOCUMENTS = ["KH_NATIONAL_ID", "KH_PASSPORT", "PASSPORT", "NATIONAL_ID", "DRIVING_LICENSE", "RESIDENCE_CARD"];

const input = "mt-1.5 w-full rounded-md border border-background-300 bg-background-50 px-3 py-2 font-label text-sm text-foreground-900 placeholder:text-foreground-400 focus:border-primary-400 focus:outline-none focus:ring-2 focus:ring-primary-100";
const smallButton = "inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-background-300 bg-background-50 px-2.5 py-1.5 font-label text-xs text-foreground-700 transition-colors hover:bg-background-100 disabled:opacity-50";
const primary = "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md bg-primary-500 px-4 py-2.5 font-label text-sm font-medium text-background-50 transition-colors hover:bg-primary-600 disabled:opacity-50";
const label = "font-label text-xs font-medium text-foreground-700";

export default function ApplicationsPanel() {
  const { apiKey } = useApiKey();
  const [apps, setApps] = useState<Application[] | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [creating, setCreating] = useState(false);
  const [secret, setSecret] = useState<Secret | null>(null);
  const [webhookFor, setWebhookFor] = useState<Application | null>(null);
  // Application keys issued in this tab, kept in memory only, so the sandbox test can use them.
  const [appKeys, setAppKeys] = useState<Record<string, string>>({});
  const [tests, setTests] = useState<Record<string, TestSession>>({});

  const load = useCallback(async () => {
    if (!apiKey) return;
    try {
      const [list, caps] = await Promise.all([
        apiJson<Application[]>(apiKey, "/v1/applications"),
        apiJson<Capabilities>(apiKey, "/v1/integration/capabilities").catch(() => null),
      ]);
      setApps(list);
      setCapabilities(caps);
      setError("");
    } catch (caught) {
      setError((caught as Error).message);
    }
  }, [apiKey]);

  useEffect(() => {
    load();
  }, [load]);

  const run = async (key: string, action: () => Promise<void>) => {
    setBusy(key);
    setError("");
    try {
      await action();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy("");
    }
  };

  const issueKey = (app: Application) => run(`key-${app.id}`, async () => {
    if (!apiKey) return;
    const created = await apiJson<{ api_key: string }>(apiKey, `/v1/applications/${app.id}/credentials`, {
      method: "POST", json: { name: `${app.name} backend`, scopes: APP_SCOPES, expires_in_days: 90,
                              rate_limit_per_minute: Math.min(60, app.rate_limit_per_minute) },
    });
    setAppKeys((keys) => ({ ...keys, [app.id]: created.api_key }));
    setSecret({ title: "Application API key", label: "X-API-Key", value: created.api_key,
                note: "Shown once. Put it in the partner app's server settings, never in browser or mobile code." });
  });

  const disable = (app: Application) => run(`disable-${app.id}`, async () => {
    if (!apiKey || !window.confirm(`Disable ${app.name}? Its keys and open verification links stop working.`)) return;
    await apiJson(apiKey, `/v1/applications/${app.id}`, { method: "DELETE" });
    await load();
  });

  const appCredential = (app: Application): ApiKey | null =>
    apiKey && appKeys[app.id] ? { kind: "apiKey", organizationId: apiKey.organizationId, key: appKeys[app.id] } : null;

  const startTest = (app: Application) => run(`test-${app.id}`, async () => {
    const credential = appCredential(app);
    if (!credential) return;
    const created = await apiJson<{ session_id: string; hosted_verification_url: string }>(credential, "/v1/verification-sessions", {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
      json: { external_subject_id: `SANDBOX-${Date.now()}`, workflow_id: Object.keys(app.workflows)[0], reference: "console-test",
              return_url: app.return_urls[0], locale: "km" },
    });
    setTests((all) => ({ ...all, [app.id]: { sessionId: created.session_id, url: created.hosted_verification_url, result: null } }));
  });

  const simulate = (app: Application, outcome: string) => run(`sim-${app.id}`, async () => {
    const credential = appCredential(app);
    const test = tests[app.id];
    if (!credential || !test) return;
    await apiJson(credential, `/v1/verification-sessions/${test.sessionId}/sandbox-result`, { method: "POST", json: { outcome } });
    const result = await apiJson<Record<string, unknown>>(credential, `/v1/verification-sessions/${test.sessionId}/result`);
    setTests((all) => ({ ...all, [app.id]: { ...test, result } }));
  });

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3 rounded-lg border border-background-200 bg-background-50 p-4 sm:flex-row sm:items-center sm:justify-between md:p-5">
        <div>
          <h2 className="font-heading text-base font-semibold text-foreground-950">Partner applications</h2>
          <p className="mt-0.5 max-w-2xl font-label text-sm text-foreground-600">
            Register each web app that will use this KYC service. Its server creates a session with
            <code className="font-mono"> POST /v1/verification-sessions</code>, sends the person to the returned link, then reads
            <code className="font-mono"> GET /v1/verification-sessions/:id/result</code> or waits for the signed webhook.
          </p>
        </div>
        <button type="button" onClick={() => setCreating(true)} className={primary}>
          <i className="ri-add-line text-base leading-none"></i>New application
        </button>
      </div>

      {capabilities && !capabilities.kyc.ready && (
        <div className="rounded-md border border-accent-200 bg-accent-50 px-4 py-3 font-label text-sm text-accent-900">
          <p className="font-medium">Production apps are not open yet. Sandbox apps work now.</p>
          <p className="mt-1 text-xs">Waiting on: {capabilities.kyc.reason_codes.join(", ")}</p>
        </div>
      )}
      {error && <p role="alert" className="rounded-md border border-accent-200 bg-accent-50 px-4 py-3 font-label text-sm text-accent-800">{error}</p>}

      {!apps ? (
        <div className="flex items-center gap-2 py-8 font-label text-sm text-foreground-500"><i className="ri-loader-4-line animate-spin"></i>Loading…</div>
      ) : apps.length === 0 ? (
        <div className="rounded-lg border border-dashed border-background-300 bg-background-100/50 p-8 text-center font-label text-sm text-foreground-600">
          No applications yet. Create a sandbox application to try the flow end to end.
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          {apps.map((app) => {
            const workflow = Object.entries(app.workflows)[0];
            const test = tests[app.id];
            return (
              <div key={app.id} className={`rounded-lg border bg-background-50 p-4 ${app.active ? "border-background-200" : "border-background-200 opacity-60"}`}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2 font-label text-sm font-medium text-foreground-950">
                      {app.name}
                      <span className={`rounded-full px-1.5 py-0.5 text-[10px] ${app.mode === "sandbox" ? "bg-accent-100 text-accent-800" : "bg-primary-100 text-primary-800"}`}>{app.mode}</span>
                      {!app.active && <span className="rounded-full bg-background-200 px-1.5 py-0.5 text-[10px] text-foreground-600">disabled</span>}
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[11px] text-foreground-500">{app.id}</div>
                  </div>
                </div>
                <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-label text-xs">
                  <dt className="text-foreground-500">Workflow</dt>
                  <dd className="truncate text-foreground-800"><code className="font-mono">{workflow?.[0]}</code> · {workflow && (DOCUMENT_LABELS[workflow[1].expected_document_type]?.label ?? workflow[1].expected_document_type)}</dd>
                  <dt className="text-foreground-500">Return URL</dt>
                  <dd className="truncate text-foreground-800">{app.return_urls.join(", ")}</dd>
                  <dt className="text-foreground-500">Quota</dt>
                  <dd className="text-foreground-800">{app.daily_session_quota}/day · {app.rate_limit_per_minute}/min</dd>
                </dl>
                {app.active && (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    <button type="button" className={smallButton} disabled={!!busy} onClick={() => issueKey(app)}>
                      <i className="ri-key-2-line"></i>Issue API key
                    </button>
                    <button type="button" className={smallButton} disabled={!!busy} onClick={() => setWebhookFor(app)}>
                      <i className="ri-link-m"></i>Add webhook
                    </button>
                    <button type="button" className={`${smallButton} text-accent-700`} disabled={!!busy} onClick={() => disable(app)}>
                      <i className="ri-forbid-line"></i>Disable
                    </button>
                  </div>
                )}
                {app.active && app.mode === "sandbox" && (
                  <div className="mt-3 rounded-md border border-background-200 bg-background-100/60 p-3">
                    <div className="font-label text-xs font-medium text-foreground-800">Sandbox test</div>
                    {!appKeys[app.id] ? (
                      <p className="mt-1 font-label text-xs text-foreground-600">Issue an API key above to run a test from here.</p>
                    ) : (
                      <>
                        <button type="button" className={`${smallButton} mt-2`} disabled={!!busy} onClick={() => startTest(app)}>
                          <i className="ri-play-line"></i>{test ? "Start another test session" : "Start test session"}
                        </button>
                        {test && (
                          <div className="mt-2 flex flex-col gap-2 font-label text-xs">
                            <a href={test.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-primary-700 underline">
                              Open the verification link as the user<i className="ri-external-link-line"></i>
                            </a>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-foreground-600">Simulate result:</span>
                              {OUTCOMES.map((outcome) => (
                                <button key={outcome} type="button" className={smallButton} disabled={!!busy} onClick={() => simulate(app, outcome)}>{outcome}</button>
                              ))}
                            </div>
                            {test.result && (
                              <pre className="overflow-x-auto rounded border border-background-200 bg-background-50 p-2 font-mono text-[11px] text-foreground-800">
                                {JSON.stringify(test.result, null, 2)}
                              </pre>
                            )}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {creating && apiKey && (
        <CreateApplication apiKey={apiKey} productionOpen={!!capabilities?.kyc.ready}
                           onClose={() => setCreating(false)} onCreated={async () => { setCreating(false); await load(); }} />
      )}
      {webhookFor && apiKey && (
        <AddWebhook apiKey={apiKey} app={webhookFor} onClose={() => setWebhookFor(null)}
                    onCreated={(value) => {
                      setWebhookFor(null);
                      setSecret({ title: "Webhook signing secret", label: "Signing secret", value,
                                  note: "Shown once. The partner app uses it to check the KYC-Signature header on each event." });
                    }} />
      )}
      {secret && <SecretModal secret={secret} onClose={() => setSecret(null)} />}
    </div>
  );
}

function CreateApplication({ apiKey, productionOpen, onClose, onCreated }:
  { apiKey: ApiKey; productionOpen: boolean; onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [mode, setMode] = useState<"sandbox" | "production">("sandbox");
  const [returnUrl, setReturnUrl] = useState("");
  const [documentType, setDocumentType] = useState("KH_NATIONAL_ID");
  const [country, setCountry] = useState("KH");
  const [quota, setQuota] = useState(200);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    if (!name.trim()) return setError("Enter a name.");
    if (!/^https:\/\/[^/?#]+/i.test(returnUrl.trim())) return setError("Enter the https:// page the person returns to when done.");
    if (!/^[A-Z]{2}$/.test(country)) return setError("Country is a two-letter code, for example KH.");
    setBusy(true);
    setError("");
    try {
      await apiJson(apiKey, "/v1/applications", {
        method: "POST",
        json: {
          name: name.trim(), mode,
          branding: { display_name: displayName.trim() || name.trim(), color: "#164e63" },
          workflows: { default: { country, expected_document_type: documentType, verification_level: "DOCUMENT_FACE_LIVENESS" } },
          return_urls: [returnUrl.trim()], identity_fields: [], check_fields: ["expiry", "liveness", "face_match"],
          populations: [], purposes: [], profile_fields: [], daily_session_quota: quota, rate_limit_per_minute: 60,
        },
      });
      onCreated();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title="New application" subtitle="A web app that will send its users here to verify" icon="ri-apps-2-line"
           footer={<button type="button" className={primary} disabled={busy} onClick={save}>{busy ? "Creating…" : "Create application"}</button>}>
      <div className="flex flex-col gap-3">
        <label className={label}>Name (internal)
          <input className={input} value={name} onChange={(e) => setName(e.target.value)} placeholder="POS staff onboarding" />
        </label>
        <label className={label}>Name shown to the person
          <input className={input} value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="OPS POS" />
        </label>
        <fieldset className={label}>Mode
          <div className="mt-1.5 flex gap-4 font-normal">
            <label className="inline-flex items-center gap-1.5"><input type="radio" checked={mode === "sandbox"} onChange={() => setMode("sandbox")} />Sandbox (simulated results)</label>
            <label className={`inline-flex items-center gap-1.5 ${productionOpen ? "" : "opacity-50"}`}>
              <input type="radio" disabled={!productionOpen} checked={mode === "production"} onChange={() => setMode("production")} />Production
            </label>
          </div>
          <span className="mt-1 block font-normal text-foreground-500">The mode cannot be changed later. Create another application instead.</span>
        </fieldset>
        <label className={label}>Return URL
          <input className={input} value={returnUrl} onChange={(e) => setReturnUrl(e.target.value)} placeholder="https://pos.example.com/kyc/return" />
          <span className="mt-1 block font-normal text-foreground-500">Must match exactly what the app sends when it creates a session.</span>
        </label>
        <div className="grid grid-cols-[1fr_auto] gap-3">
          <label className={label}>Document
            <select className={input} value={documentType} onChange={(e) => setDocumentType(e.target.value)}>
              {HOSTED_DOCUMENTS.map((code) => <option key={code} value={code}>{DOCUMENT_LABELS[code]?.label ?? code}</option>)}
            </select>
          </label>
          <label className={label}>Country
            <input className={`${input} w-20 uppercase`} maxLength={2} value={country} onChange={(e) => setCountry(e.target.value.toUpperCase())} />
          </label>
        </div>
        <label className={label}>Daily session quota
          <input className={input} type="number" min={1} value={quota} onChange={(e) => setQuota(Number(e.target.value) || 1)} />
        </label>
        {error && <p role="alert" className="rounded-md border border-accent-200 bg-accent-50 px-3 py-2 font-label text-sm text-accent-800">{error}</p>}
      </div>
    </Modal>
  );
}

function AddWebhook({ apiKey, app, onClose, onCreated }: { apiKey: ApiKey; app: Application; onClose: () => void; onCreated: (secret: string) => void }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    if (!/^https:\/\/.+/i.test(url.trim())) return setError("Enter an https:// URL. Its host must resolve to public addresses only.");
    setBusy(true);
    setError("");
    try {
      const created = await apiJson<{ secret: string }>(apiKey, `/v1/applications/${app.id}/webhooks`, {
        method: "POST", json: { url: url.trim(), event_types: ["verification.result.updated"], description: `${app.name} results` },
      });
      onCreated(created.secret);
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open onClose={onClose} title={`Webhook for ${app.name}`} subtitle="Sends verification.result.updated when a result is ready" icon="ri-link-m"
           footer={<button type="button" className={primary} disabled={busy} onClick={save}>{busy ? "Adding…" : "Add webhook"}</button>}>
      <label className={label}>Endpoint URL
        <input className={input} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://pos.example.com/webhooks/kyc" />
      </label>
      {error && <p role="alert" className="mt-3 rounded-md border border-accent-200 bg-accent-50 px-3 py-2 font-label text-sm text-accent-800">{error}</p>}
    </Modal>
  );
}

function SecretModal({ secret, onClose }: { secret: Secret; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(secret.value);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <Modal open onClose={onClose} title={secret.title} subtitle={secret.note} icon="ri-key-2-line"
           footer={<button type="button" className={primary} onClick={onClose}>I have saved it</button>}>
      <div className={label}>{secret.label}</div>
      <div className="mt-1.5 flex items-center gap-2">
        <code className="min-w-0 flex-1 break-all rounded-md border border-background-200 bg-background-100 px-3 py-2 font-mono text-xs text-foreground-900">{secret.value}</code>
        <button type="button" className={smallButton} onClick={copy}><i className={copied ? "ri-check-line" : "ri-file-copy-line"}></i>{copied ? "Copied" : "Copy"}</button>
      </div>
    </Modal>
  );
}
