import { useState } from "react";
import { Pencil } from "lucide-react";
import { get, put } from "../api";
import { useAsync } from "../useAsync";
import { Alert, ErrorAlert, Field, Loading, Modal, Spinner } from "../components/ui";
import { dateTime, humanize, number, serviceLabel } from "../format";
import type { PartnerDetail } from "./AdminPartnerPage";

interface Quota { monthly_quota: number; daily_limit: number; requests_per_minute: number; allowed_services: string[]; updated_at: string }
interface Meter { used: number; limit: number | null }
interface QuotaReport { environments: Record<string, { quota: Quota | null; consumption: { month: Meter; today: Meter } }> }

const SERVICES = ["OCR", "MRZ", "FACE_MATCH", "LIVENESS", "NFC", "FACE_RECOGNITION"];

function QuotaEditor({ partnerId, environment, quota, onClose, onSaved }: {
  partnerId: string; environment: string; quota: Quota; onClose: () => void; onSaved: () => void;
}) {
  const [values, setValues] = useState({ monthly_quota: String(quota.monthly_quota), daily_limit: String(quota.daily_limit), requests_per_minute: String(quota.requests_per_minute) });
  const [services, setServices] = useState<string[]>(quota.allowed_services);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const monthly = Number(values.monthly_quota), daily = Number(values.daily_limit), rpm = Number(values.requests_per_minute);
  const invalid = !Number.isInteger(monthly) || monthly < 0 || !Number.isInteger(daily) || daily < 0 || !Number.isInteger(rpm) || rpm < 1;
  const tooHigh = !invalid && daily > monthly;
  const save = async () => {
    setBusy(true); setError("");
    try {
      await put(`/api/admin/partners/${partnerId}/quotas/${environment}`, { monthly_quota: monthly, daily_limit: daily, requests_per_minute: rpm, allowed_services: services });
      onSaved();
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const set = (name: keyof typeof values) => (event: { target: { value: string } }) => setValues((current) => ({ ...current, [name]: event.target.value }));
  return (
    <Modal title={`${humanize(environment)} quota`} onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={busy || invalid || tooHigh} onClick={save}>{busy && <Spinner />}Save quota</button></>}>
      <div className="p-stack">
        <ErrorAlert error={error} />
        <Field label="Monthly quota (requests)"><input className="p-input" type="number" min={0} value={values.monthly_quota} onChange={set("monthly_quota")} /></Field>
        <Field label="Daily limit (requests)" error={tooHigh ? "Cannot exceed the monthly quota." : undefined}><input className="p-input" type="number" min={0} value={values.daily_limit} onChange={set("daily_limit")} /></Field>
        <Field label="Requests per minute (per key ceiling)"><input className="p-input" type="number" min={1} value={values.requests_per_minute} onChange={set("requests_per_minute")} /></Field>
        <div>
          <span className="p-label">Enabled services</span>
          <div className="p-row" style={{ flexWrap: "wrap", gap: 12, marginTop: 6 }}>
            {SERVICES.map((item) => (
              <label key={item} className="p-check"><input type="checkbox" checked={services.includes(item)}
                onChange={() => setServices((current) => current.includes(item) ? current.filter((value) => value !== item) : [...current, item])} />{serviceLabel(item)}</label>
            ))}
          </div>
        </div>
        <Alert tone="info">Applies from the partner's next API call and is recorded in their audit trail with the old and new values.</Alert>
      </div>
    </Modal>
  );
}

/** Superadmin controls on the partner page: quotas per environment (later phases add Go Live review and billing). */
export function AdminPartnerExtras({ partnerId, onChange }: { partnerId: string; detail: PartnerDetail; onChange: () => void }) {
  const report = useAsync((signal) => get<QuotaReport>(`/api/admin/partners/${partnerId}/quotas`, undefined, signal), [partnerId]);
  const [editing, setEditing] = useState<string | null>(null);
  const entries = Object.entries(report.data?.environments ?? {});
  return (
    <div className="p-card">
      <div className="p-card-head"><h2>Quotas and usage</h2></div>
      {report.loading && !report.data ? <Loading rows={2} /> : report.error ? <div className="p-card-pad"><ErrorAlert error={report.error} onRetry={report.reload} /></div> : !entries.length ? (
        <p className="p-card-pad p-muted">No environment provisioned yet.</p>
      ) : (
        <div className="p-table-wrap">
          <table className="p-table">
            <thead><tr><th>Environment</th><th>This month</th><th>Today</th><th>Per minute</th><th>Services</th><th>Changed</th><th /></tr></thead>
            <tbody>
              {entries.map(([environment, item]) => (
                <tr key={environment}>
                  <td>{humanize(environment)}</td>
                  <td>{number(item.consumption.month.used)} / {item.quota ? number(item.quota.monthly_quota) : "—"}</td>
                  <td>{number(item.consumption.today.used)} / {item.quota ? number(item.quota.daily_limit) : "—"}</td>
                  <td>{item.quota ? number(item.quota.requests_per_minute) : "—"}</td>
                  <td className="p-small">{item.quota?.allowed_services.map(serviceLabel).join(", ") || "None"}</td>
                  <td className="p-small">{item.quota ? dateTime(item.quota.updated_at) : "—"}</td>
                  <td>{item.quota && <button className="p-btn small" onClick={() => setEditing(environment)}><Pencil size={13} />Edit</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && report.data?.environments[editing]?.quota && (
        <QuotaEditor partnerId={partnerId} environment={editing} quota={report.data.environments[editing].quota as Quota}
          onClose={() => setEditing(null)} onSaved={() => { setEditing(null); report.reload(); onChange(); }} />
      )}
    </div>
  );
}
