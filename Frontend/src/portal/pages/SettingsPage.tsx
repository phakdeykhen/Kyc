import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { Bell, Building2, ChevronRight, ImageUp, KeyRound, ShieldCheck, ShieldEllipsis, Trash2, type LucideIcon } from "lucide-react";
import { CompanyAvatar } from "../components/PortalHeader";
import { del, get, patch, portalFetch, post, put } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import type { Partner } from "../types";
import { Alert, CopyButton, ErrorAlert, Field, Loading, PageHead, Spinner } from "../components/ui";
import { dateTime } from "../format";

interface SettingsView {
  notification_preferences: Record<string, boolean>;
  security: { require_two_factor: boolean; ip_allowlist: string[]; session_hours: number };
  two_factor_enabled: boolean;
  password_changed_at: string | null;
  last_login_at: string | null;
}

const NOTIFICATIONS: Record<string, string> = {
  application_updates: "Application and Go Live decisions",
  api_key_events: "API key created, rotated or revoked",
  webhook_failures: "Webhook deliveries failing",
  quota_warnings: "Quota above 80%",
  billing: "Invoices and plan changes",
};

function useSaver() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const run = async (action: () => Promise<unknown>, message: string) => {
    setBusy(true); setError(""); setDone("");
    try { await action(); setDone(message); } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
  };
  return { busy, error, done, run };
}

function LogoField({ partner, editable, onChange }: { partner: Partner; editable: boolean; onChange: (next: Partner) => void }) {
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);
  const send = async (picked: File | undefined) => {
    if (!picked) return;
    if (picked.size > 2 * 1024 * 1024) { setError("The logo must be 2 MB or smaller."); return; }
    setBusy(true); setError("");
    try {
      const form = new FormData();
      form.append("file", picked);
      onChange(await portalFetch<Partner>("/api/partner/profile/logo", { method: "PUT", form }));
    } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); if (file.current) file.current.value = ""; }
  };
  const remove = async () => {
    setBusy(true); setError("");
    try { onChange(await del<Partner>("/api/partner/profile/logo")); } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className={`p-logo-field ${over ? "over" : ""}`}
      onDragOver={(event) => { if (editable) { event.preventDefault(); setOver(true); } }} onDragLeave={() => setOver(false)}
      onDrop={(event) => { event.preventDefault(); setOver(false); if (editable) send(event.dataTransfer.files[0]); }}>
      <CompanyAvatar partner={partner} size={88} square />
      <div className="p-logo-field-text">
        <div className="p-label">Company logo</div>
        <p className="p-hint">PNG, JPEG, WebP or GIF up to 2 MB. Shown in the portal header and menu; resized to 256 px.</p>
        {error && <p className="p-small" style={{ color: "var(--p-danger)" }} role="alert">{error}</p>}
        {editable && (
          <div className="p-row" style={{ marginTop: 8 }}>
            <button className="p-btn pill" disabled={busy} onClick={() => file.current?.click()}>{busy ? <Spinner /> : <ImageUp size={15} />}{partner.logo_url ? "Change logo" : "Upload logo"}</button>
            {partner.logo_url && <button className="p-btn pill ghost" disabled={busy} onClick={remove}><Trash2 size={15} />Remove</button>}
          </div>
        )}
        <input ref={file} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={(event) => send(event.target.files?.[0])} />
      </div>
    </div>
  );
}

function ProfileCard() {
  const { can, refresh } = usePortal();
  const { data, error, loading, setData } = useAsync((signal) => get<Partner>("/api/partner/profile", undefined, signal), []);
  const [form, setForm] = useState({ company_name: "", website: "", contact_name: "", contact_phone: "", business_address: "" });
  const save = useSaver();
  useEffect(() => {
    if (data) setForm({ company_name: data.company_name, website: data.website ?? "", contact_name: data.contact_name, contact_phone: data.contact_phone, business_address: data.business_address });
    // Only on load: a logo change replaces data and must not discard unsaved field edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.id]);
  const editable = can("settings:manage");
  return (
    <div className="p-card">
      <div className="p-card-head"><div><h2>Company profile</h2><p>Registration number and country are fixed; contact support to change them.</p></div></div>
      <div className="p-card-pad p-stack">
        <ErrorAlert error={error || save.error} />
        {save.done && <Alert tone="success">{save.done}</Alert>}
        {loading ? <Loading /> : data && (
          <>
          <LogoField partner={data} editable={editable} onChange={async (next) => { setData(next); await refresh(); }} />
          <dl className="p-facts">
            <div><dt>Registration number</dt><dd>{data.registration_number}</dd></div>
            <div><dt>Country</dt><dd>{data.country}</dd></div>
            <div><dt>Company email</dt><dd>{data.company_email}</dd></div>
            <div><dt>Plan</dt><dd>{data.plan.replace(/_/g, " ").toLowerCase()}</dd></div>
          </dl>
          <div className="p-form-grid">
            {([["company_name", "Company name"], ["website", "Website"], ["contact_name", "Contact person"], ["contact_phone", "Contact phone"]] as const).map(([key, label]) => (
              <Field key={key} label={label}><input className="p-input" disabled={!editable} value={form[key]} onChange={(event) => setForm({ ...form, [key]: event.target.value })} /></Field>
            ))}
            <Field label="Business address" full><textarea className="p-textarea" disabled={!editable} value={form.business_address} onChange={(event) => setForm({ ...form, business_address: event.target.value })} /></Field>
          </div>
          </>
        )}
        {editable && <div><button className="p-btn primary" disabled={save.busy} onClick={() => save.run(async () => { await patch("/api/partner/profile", { ...form, website: form.website || null }); await refresh(); }, "Profile saved.")}>{save.busy && <Spinner />}Save profile</button></div>}
      </div>
    </div>
  );
}

function PasswordCard({ changedAt }: { changedAt: string | null }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const save = useSaver();
  return (
    <div className="p-card">
      <div className="p-card-head"><div><h2>Password</h2><p>Last changed {dateTime(changedAt)}. Changing it signs out your other sessions.</p></div></div>
      <div className="p-card-pad p-stack">
        <ErrorAlert error={save.error} />
        {save.done && <Alert tone="success">{save.done}</Alert>}
        <div className="p-form-grid">
          <Field label="Current password" full><input className="p-input" type="password" autoComplete="current-password" value={current} onChange={(event) => setCurrent(event.target.value)} /></Field>
          <Field label="New password" hint="12+ characters; three of lowercase, uppercase, digits, symbols"><input className="p-input" type="password" autoComplete="new-password" value={next} onChange={(event) => setNext(event.target.value)} /></Field>
          <Field label="Confirm new password" error={confirm && confirm !== next ? "Passwords do not match." : undefined}><input className="p-input" type="password" autoComplete="new-password" value={confirm} onChange={(event) => setConfirm(event.target.value)} /></Field>
        </div>
        <div><button className="p-btn primary" disabled={save.busy || !current || !next || next !== confirm} onClick={() => save.run(async () => {
          await post("/api/partner/settings/password", { current_password: current, new_password: next });
          setCurrent(""); setNext(""); setConfirm("");
        }, "Password changed.")}>{save.busy && <Spinner />}Change password</button></div>
      </div>
    </div>
  );
}

function TwoFactorCard({ enabled, onChange }: { enabled: boolean; onChange: () => void }) {
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const save = useSaver();
  return (
    <div className="p-card">
      <div className="p-card-head"><div><h2>Two-factor authentication</h2><p>Use an authenticator app (TOTP) for every sign-in.</p></div>{enabled && <span className="p-badge success"><ShieldCheck size={12} />On</span>}</div>
      <div className="p-card-pad p-stack">
        <ErrorAlert error={save.error} />
        {save.done && <Alert tone="success">{save.done}</Alert>}
        {!enabled && !setup && <div><button className="p-btn primary" disabled={save.busy} onClick={() => save.run(async () => setSetup(await post("/api/partner/settings/2fa/setup")), "")}>Set up two-factor authentication</button></div>}
        {!enabled && setup && (
          <>
            <Alert tone="info" title="Add this key to your authenticator app">It is shown only now. Scan the setup link or enter the key manually, then confirm with a code.</Alert>
            <div className="p-secret"><code>{setup.secret}</code><CopyButton value={setup.secret} /></div>
            <div className="p-row"><CopyButton value={setup.otpauth_uri} label="Copy setup link" /></div>
            <Field label="6-digit code"><input className="p-input mono" inputMode="numeric" maxLength={6} value={code} onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))} /></Field>
            <div><button className="p-btn primary" disabled={save.busy || code.length !== 6} onClick={() => save.run(async () => { await post("/api/partner/settings/2fa/enable", { code }); setSetup(null); setCode(""); onChange(); }, "Two-factor authentication is on.")}>Confirm and turn on</button></div>
          </>
        )}
        {enabled && (
          <div className="p-form-grid">
            <Field label="Password"><input className="p-input" type="password" value={password} onChange={(event) => setPassword(event.target.value)} /></Field>
            <Field label="Current code"><input className="p-input mono" inputMode="numeric" maxLength={6} value={code} onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))} /></Field>
            <div className="full"><button className="p-btn danger" disabled={save.busy || !password || code.length !== 6} onClick={() => save.run(async () => { await post("/api/partner/settings/2fa/disable", { code, password }); setCode(""); setPassword(""); onChange(); }, "Two-factor authentication is off.")}>Turn off</button></div>
          </div>
        )}
      </div>
    </div>
  );
}

function SecurityCard({ security, onChange }: { security: SettingsView["security"]; onChange: () => void }) {
  const { can } = usePortal();
  const [requireTwoFactor, setRequire] = useState(security.require_two_factor);
  const [allowlist, setAllowlist] = useState(security.ip_allowlist.join("\n"));
  const [hours, setHours] = useState(String(security.session_hours));
  const save = useSaver();
  const editable = can("settings:manage");
  return (
    <div className="p-card">
      <div className="p-card-head"><div><h2>API & account security</h2><p>Company-wide rules for every member and new API key.</p></div></div>
      <div className="p-card-pad p-stack">
        <ErrorAlert error={save.error} />
        {save.done && <Alert tone="success">{save.done}</Alert>}
        <label className="p-check"><input type="checkbox" disabled={!editable} checked={requireTwoFactor} onChange={(event) => setRequire(event.target.checked)} /><span>Require two-factor authentication for all team members</span></label>
        <Field label="Default IP allow-list for new API keys" hint="One CIDR or address per line. Empty allows any network. Each key can narrow this further.">
          <textarea className="p-textarea mono" disabled={!editable} value={allowlist} placeholder={"203.0.113.0/24\n198.51.100.7"} onChange={(event) => setAllowlist(event.target.value)} />
        </Field>
        <Field label="Portal session length (hours)"><input className="p-input" disabled={!editable} inputMode="numeric" value={hours} onChange={(event) => setHours(event.target.value.replace(/\D/g, ""))} /></Field>
        {editable && <div><button className="p-btn primary" disabled={save.busy} onClick={() => save.run(async () => {
          await put("/api/partner/settings/security", { require_two_factor: requireTwoFactor, ip_allowlist: allowlist.split(/[\s,]+/).filter(Boolean), session_hours: Number(hours) || 12 });
          onChange();
        }, "Security settings saved.")}>{save.busy && <Spinner />}Save security settings</button></div>}
      </div>
    </div>
  );
}

function NotificationsCard({ preferences }: { preferences: Record<string, boolean> }) {
  const [values, setValues] = useState(preferences);
  const save = useSaver();
  return (
    <div className="p-card">
      <div className="p-card-head"><div><h2>Notification preferences</h2><p>Which events you want to hear about.</p></div></div>
      <div className="p-card-pad p-stack">
        <ErrorAlert error={save.error} />
        {save.done && <Alert tone="success">{save.done}</Alert>}
        {Object.entries(NOTIFICATIONS).map(([key, label]) => (
          <label key={key} className="p-check"><input type="checkbox" checked={values[key] ?? true} onChange={(event) => setValues({ ...values, [key]: event.target.checked })} /><span>{label}</span></label>
        ))}
        <div><button className="p-btn primary" disabled={save.busy} onClick={() => save.run(() => put("/api/partner/settings/notifications", values), "Preferences saved.")}>Save preferences</button></div>
      </div>
    </div>
  );
}

/** Google Account style summary: one row per section, click to jump to its card. */
function SettingsOverview({ data }: { data: SettingsView }) {
  const { me } = usePortal();
  const enabled = Object.keys(NOTIFICATIONS).filter((key) => data.notification_preferences[key] ?? true).length;
  const allow = data.security.ip_allowlist.length;
  const rows: { id: string; icon: LucideIcon; title: string; sub: string }[] = [
    { id: "settings-profile", icon: Building2, title: "Company profile", sub: me?.partner.company_name ?? "" },
    { id: "settings-password", icon: KeyRound, title: "Password", sub: `Last changed ${dateTime(data.password_changed_at)}` },
    { id: "settings-2fa", icon: ShieldCheck, title: "Two-factor authentication", sub: data.two_factor_enabled ? "On" : "Off" },
    { id: "settings-security", icon: ShieldEllipsis, title: "API & account security", sub: `${allow ? `${allow} allow-listed network${allow === 1 ? "" : "s"}` : "Any network"} · ${data.security.session_hours} h sessions` },
    { id: "settings-notifications", icon: Bell, title: "Notifications", sub: `${enabled} of ${Object.keys(NOTIFICATIONS).length} on` },
  ];
  return (
    <ul className="p-list">
      {rows.map((row) => (
        <li key={row.id}>
          <button className="p-list-row" onClick={() => document.getElementById(row.id)?.scrollIntoView({ behavior: "smooth", block: "start" })}>
            <row.icon size={22} />
            <span className="p-list-text"><div className="p-list-title">{row.title}</div><div className="p-list-sub">{row.sub}</div></span>
            <ChevronRight size={18} className="p-list-end" />
          </button>
        </li>
      ))}
    </ul>
  );
}

export default function SettingsPage() {
  const { refresh } = usePortal();
  const { hash } = useLocation();
  const { data, error, loading, reload } = useAsync((signal) => get<SettingsView>("/api/partner/settings", undefined, signal), []);
  const ready = !!data;
  useEffect(() => {
    // Links such as /partner/settings#settings-profile (header search, account panel) land on their section.
    if (ready && hash) document.getElementById(hash.slice(1))?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [ready, hash]);
  const changed = async () => { await reload(); await refresh(); };
  return (
    <>
      <PageHead title="Settings" description="Company profile, account security and notifications." />
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <div className="p-card"><Loading rows={6} /></div> : data && (
        <div className="p-stack">
          <SettingsOverview data={data} />
          <div id="settings-profile" className="p-anchor"><ProfileCard /></div>
          <div className="p-grid p-grid-2" style={{ alignItems: "start" }}>
            <div id="settings-password" className="p-anchor"><PasswordCard changedAt={data.password_changed_at} /></div>
            <div id="settings-2fa" className="p-anchor"><TwoFactorCard enabled={data.two_factor_enabled} onChange={changed} /></div>
          </div>
          <div id="settings-security" className="p-anchor"><SecurityCard key={JSON.stringify(data.security)} security={data.security} onChange={changed} /></div>
          <div id="settings-notifications" className="p-anchor"><NotificationsCard preferences={data.notification_preferences} /></div>
        </div>
      )}
    </>
  );
}
