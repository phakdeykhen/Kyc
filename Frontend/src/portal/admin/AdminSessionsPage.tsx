import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CheckCircle2, Circle, Hourglass, ListChecks, UserCheck } from "lucide-react";
import { get } from "../api";
import { useAsync } from "../useAsync";
import type { Environment, Paged, Partner } from "../types";
import { Empty, EnvBadge, ErrorAlert, Loading, Modal, PageHead, Pagination, Spinner, StatTile, StatusBadge } from "../components/ui";
import { documentLabel, LEVELS } from "@/lib/catalog";
import { dateTime, humanize, number, relative } from "../format";

export interface AdminSession {
  id: string;
  partner: { id: string; company_name: string };
  environment: Environment;
  country: string;
  document_type: string;
  verification_level: string;
  status: string;
  created_at: string;
  updated_at: string;
  expires_at: string;
  erased: boolean;
}

type SessionPage = Paged<AdminSession> & { counts: { active: number; manual_review: number } };

const STATUS_FILTERS: [string, string][] = [
  ["", "All statuses"], ["ACTIVE", "In progress"], ["FINISHED", "Finished"], ["MANUAL_REVIEW", "Waiting for review"],
  ["VERIFIED", "Verified"], ["REJECTED", "Rejected"], ["EXPIRED", "Expired"],
];

// The same steps the staff console shows for a session (pages/sessions/page.tsx).
const PROGRESS = [
  { label: "Link opened, consent given", done: ["DOCUMENT_REQUIRED", "DOCUMENT_PROCESSING", "SELFIE_REQUIRED", "LIVENESS_REQUIRED", "NFC_REQUIRED", "PROCESSING"] },
  { label: "ID card photographed", done: ["SELFIE_REQUIRED", "LIVENESS_REQUIRED", "NFC_REQUIRED", "PROCESSING"] },
  { label: "Selfie taken", done: ["LIVENESS_REQUIRED", "NFC_REQUIRED", "PROCESSING"] },
  { label: "Live face check", done: ["PROCESSING"] },
];
const FINAL_TEXT: Record<string, string> = {
  VERIFIED: "Verified.",
  REJECTED: "Not verified.",
  MANUAL_REVIEW: "Finished. Waiting for the partner's reviewer.",
  EXPIRED: "The link expired before the person finished.",
};
const REFRESH_MS = 15000;
const STEPS_BY_LEVEL: Record<string, number> = { DOCUMENT_ONLY: 2, DOCUMENT_FACE: 3 };

const levelLabel = (level: string) => LEVELS.find((row) => row.id === level)?.label ?? humanize(level);
const stepsFor = (level: string) => PROGRESS.slice(0, STEPS_BY_LEVEL[level] ?? PROGRESS.length);

/** A session still open after its link expired is shown as expired; the server marks it on next access. */
function effectiveStatus(row: AdminSession): string {
  return !FINAL_TEXT[row.status] && new Date(row.expires_at).getTime() < Date.now() ? "EXPIRED" : row.status;
}

function stepIndex(status: string, steps = PROGRESS): number {
  const index = steps.findIndex((step) => !step.done.includes(status));
  return index === -1 ? steps.length : index;
}

function Progress({ status, level }: { status: string; level: string }) {
  const final = FINAL_TEXT[status];
  if (final) return <p className="p-small">{final}</p>;
  const steps = stepsFor(level);
  const current = stepIndex(status, steps);
  return (
    <ol style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 10 }}>
      {steps.map((step, index) => (
        <li key={step.label} style={{ display: "flex", alignItems: "center", gap: 10 }} className={index > current ? "p-faint" : ""}>
          {index < current ? <CheckCircle2 size={16} color="var(--p-success)" />
            : index === current ? <Spinner /> : <Circle size={16} />}
          <span className={index === current ? "" : "p-small"}>{step.label}</span>
        </li>
      ))}
    </ol>
  );
}

/** `status` preselects the filter: the manual review queue is this page opened on MANUAL_REVIEW. */
export default function AdminSessionsPage({ status: initialStatus = "" }: { status?: string }) {
  const [params, setParams] = useSearchParams();
  const partnerId = params.get("partner") ?? "";
  const [status, setStatus] = useState(initialStatus);
  const [environment, setEnvironment] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<AdminSession | null>(null);
  const partners = useAsync((signal) => get<Paged<Partner>>("/api/admin/partners", { page_size: 100 }, signal), []);
  const { data, error, loading, reload } = useAsync((signal) =>
    get<SessionPage>("/api/admin/sessions", { partner_id: partnerId, environment, status, page, page_size: 25 }, signal),
  [partnerId, environment, status, page]);

  // Sessions move while people verify: refresh quietly while the tab is visible.
  useEffect(() => {
    const timer = window.setInterval(() => { if (document.visibilityState === "visible") reload(); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [reload]);

  const close = useCallback(() => setSelected(null), []);
  const setPartner = (value: string) => {
    setParams(value ? { partner: value } : {}, { replace: true });
    setPage(1);
  };
  // Keep the open session in step with each refresh.
  const current = selected ? data?.items.find((row) => row.id === selected.id) ?? selected : null;

  return (
    <>
      <PageHead title="Verification sessions" description="Every partner's verification sessions and how far each person has got. Personal data and captures stay with the partner." />
      {data && (
        <div className="p-grid p-grid-3" style={{ marginBottom: 16 }}>
          <StatTile label="Matching sessions" icon={<ListChecks size={13} />} value={number(data.total)} />
          <StatTile label="In progress" icon={<Hourglass size={13} />} value={number(data.counts.active)} />
          <StatTile label="Waiting for review" icon={<UserCheck size={13} />} value={number(data.counts.manual_review)} />
        </div>
      )}
      <div className="p-card">
        <div className="p-filters">
          <select className="p-select" value={partnerId} onChange={(event) => setPartner(event.target.value)} aria-label="Partner">
            <option value="">All partners</option>
            {partners.data?.items.map((row) => <option key={row.id} value={row.id}>{row.company_name}</option>)}
          </select>
          <select className="p-select" value={environment} onChange={(event) => { setEnvironment(event.target.value); setPage(1); }} aria-label="Environment">
            <option value="">All environments</option><option value="SANDBOX">Sandbox</option><option value="PRODUCTION">Live</option>
          </select>
          <select className="p-select" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }} aria-label="Status">
            {STATUS_FILTERS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        <ErrorAlert error={error} onRetry={reload} />
        {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No sessions">Nothing matches this filter.</Empty> : (
          <>
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Session</th><th>Partner</th><th>Document</th><th>Status</th><th>Step</th><th>Created</th><th>Expires</th></tr></thead>
                <tbody>
                  {data.items.map((row) => {
                    const shown = effectiveStatus(row);
                    const steps = stepsFor(row.verification_level);
                    const step = stepIndex(shown, steps);
                    return (
                      <tr key={row.id} className="clickable" onClick={() => setSelected(row)}>
                        <td><code>{row.id.slice(0, 8)}</code></td>
                        <td><strong>{row.partner.company_name}</strong><div style={{ marginTop: 4 }}><EnvBadge environment={row.environment} /></div></td>
                        <td>{documentLabel(row.document_type)}<div className="p-small p-faint">{row.country} · {levelLabel(row.verification_level)}</div></td>
                        <td><StatusBadge status={shown} /></td>
                        <td className="p-small">{FINAL_TEXT[shown] ? "—" : step === steps.length ? "All steps done, checking" : `${step + 1} of ${steps.length}: ${steps[step].label}`}</td>
                        <td className="p-small" title={dateTime(row.created_at)}>{relative(row.created_at)}</td>
                        <td className="p-small">{dateTime(row.expires_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
          </>
        ))}
      </div>

      {current && (
        <Modal title={`Session ${current.id.slice(0, 8)}`} onClose={close}>
          <div style={{ display: "grid", gap: 16 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <strong>{documentLabel(current.document_type)}</strong><StatusBadge status={effectiveStatus(current)} /><EnvBadge environment={current.environment} />
            </div>
            <div className="p-small">
              <div><Link to={`/admin/partners/${current.partner.id}`}>{current.partner.company_name}</Link> · {current.country} · {levelLabel(current.verification_level)}</div>
              <div>Created {dateTime(current.created_at)} · Last change {dateTime(current.updated_at)} · Expires {dateTime(current.expires_at)}</div>
              <div className="p-faint"><code>{current.id}</code></div>
            </div>
            <div className="p-card" style={{ padding: 16 }}>
              <div style={{ fontWeight: 600, marginBottom: 10 }}>Progress</div>
              <Progress status={effectiveStatus(current)} level={current.verification_level} />
              {current.erased && <p className="p-small p-faint" style={{ marginTop: 10 }}>Personal data for this session was erased on request.</p>}
              <p className="p-small p-faint" style={{ marginTop: 10 }}>This view updates by itself.</p>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
