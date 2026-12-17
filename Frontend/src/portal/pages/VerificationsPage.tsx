import { useState } from "react";
import { Download, Search, ShieldCheck } from "lucide-react";
import { get } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { CopyButton, Empty, EnvBadge, ErrorAlert, Loading, Modal, PageHead, Pagination, StatTile, StatusBadge } from "../components/ui";
import { dateTime, humanize, number } from "../format";
import { documentLabel } from "@/lib/catalog";

interface Verification {
  id: string; reference_id: string; environment: string; country: string; document_type: string; verification_level: string;
  status: string; final_result: string; decision: string | null; failure_reasons: string[]; created_at: string;
  updated_at: string; erased: boolean;
}
interface VerificationPage {
  total: number; page: number; page_size: number; pages: number; items: Verification[];
  summary: { total: number; verified: number; rejected: number; manual_review: number; expired: number; in_progress: number };
}
interface VerificationDetail extends Verification {
  identity_visible: boolean; expires_at: string;
  result: {
    checks?: Record<string, string>;
    identity?: Record<string, unknown> | null;
    identity_masked?: boolean;
    end_user_message?: string | null;
    check_results?: { check: string; result: string; reason_codes?: string[] }[];
    decision?: { result: string; reason_codes: string[] } | null;
  };
}

const PAGE_SIZE = 25;
const STATUSES = ["", "ACTIVE", "FINISHED", "VERIFIED", "REJECTED", "MANUAL_REVIEW", "EXPIRED", "DOCUMENT_REQUIRED", "SELFIE_REQUIRED", "LIVENESS_REQUIRED", "PROCESSING"];
const DOCUMENTS = ["", "KH_NATIONAL_ID", "KH_PASSPORT", "PASSPORT", "KH_NSSF", "NATIONAL_ID", "RESIDENCE_CARD", "DRIVING_LICENSE"];
const reason = (code: string) => humanize(code);

/** Verification sessions of the selected environment: search, filter, outcome and why. */
export default function VerificationsPage() {
  const { environment, can } = usePortal();
  const empty = { search: "", status: "", document_type: "", from: "", to: "" };
  const [filters, setFilters] = useState(empty);
  const [draft, setDraft] = useState(empty);
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState("");
  const list = useAsync((signal) => get<VerificationPage>("/api/partner/verifications", {
    environment, page, page_size: PAGE_SIZE, search: filters.search.trim() || undefined, status: filters.status || undefined,
    document_type: filters.document_type || undefined, from: filters.from || undefined, to: filters.to || undefined,
  }, signal), [environment, page, filters]);
  const detail = useAsync((signal) => open
    ? get<VerificationDetail>(`/api/partner/verifications/${open}`, { environment }, signal) : Promise.resolve(null), [open, environment]);
  const set = (name: keyof typeof draft) => (event: { target: { value: string } }) => setDraft((current) => ({ ...current, [name]: event.target.value }));
  const apply = () => { setPage(1); setFilters(draft); };
  const canReport = can("verifications:report");

  const download = async (id: string) => {
    setDownloading(true);
    setDownloadError("");
    try {
      const report = await get<unknown>(`/api/partner/verifications/${id}/report`, { environment });
      const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `verification-${id}.json`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (caught) {
      setDownloadError((caught as Error).message || "The report could not be downloaded.");
    } finally {
      setDownloading(false);
    }
  };

  const summary = list.data?.summary;
  const item = detail.data;
  return (
    <>
      <PageHead title="Verifications" description={<>Every verification in the <EnvBadge environment={environment} /> environment: its status, result and why it did not pass.</>} />
      {summary && (
        <div className="p-grid p-grid-4" style={{ marginBottom: 16 }}>
          <StatTile label="Verified" value={number(summary.verified)} hint={`of ${number(summary.total)}`} />
          <StatTile label="Rejected" value={number(summary.rejected)} />
          <StatTile label="In review" value={number(summary.manual_review)} />
          <StatTile label="In progress" value={number(summary.in_progress)} hint={`${number(summary.expired)} expired`} />
        </div>
      )}
      <div className="p-card">
        <div className="p-filters">
          <div className="p-row" style={{ flex: "1 1 260px" }}>
            <Search size={16} aria-hidden="true" />
            <input className="p-input" style={{ flex: 1, minWidth: 220 }} placeholder="Reference ID or session ID" value={draft.search} onChange={set("search")}
              onKeyDown={(event) => { if (event.key === "Enter") apply(); }} aria-label="Search by reference ID" />
          </div>
          <select className="p-select" value={draft.status} onChange={set("status")} aria-label="Status">
            {STATUSES.map((value) => <option key={value} value={value}>{value ? humanize(value) : "Any status"}</option>)}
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
                  <thead><tr><th>Reference ID</th><th>Document</th><th>Status</th><th>Result</th><th>Failure reason</th><th>Created</th><th /></tr></thead>
                  <tbody>
                    {list.data.items.map((row) => (
                      <tr key={row.id}>
                        <td><strong>{row.reference_id}</strong><div className="p-small p-faint">{row.id.slice(0, 8)}…</div></td>
                        <td>{documentLabel(row.document_type)}<div className="p-small p-faint">{row.country} · {humanize(row.verification_level)}</div></td>
                        <td><StatusBadge status={row.status} /></td>
                        <td>{row.decision ? <StatusBadge status={row.decision} /> : <span className="p-muted">{humanize(row.final_result)}</span>}</td>
                        <td className="p-small">{row.failure_reasons.length ? row.failure_reasons.slice(0, 2).map(reason).join(", ") + (row.failure_reasons.length > 2 ? "…" : "") : "—"}</td>
                        <td className="p-small">{dateTime(row.created_at)}</td>
                        <td><button className="p-btn small" onClick={() => setOpen(row.id)}>Details</button></td>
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
        <Modal wide title="Verification" onClose={() => { setOpen(null); setDownloadError(""); }}
          footer={canReport ? (
            <button className="p-btn primary" disabled={downloading || !item} onClick={() => download(open)}>
              <Download size={16} /> {downloading ? "Preparing…" : "Download report"}
            </button>
          ) : <span className="p-small p-muted">Reports with identity data are available to owners and admins.</span>}>
          <ErrorAlert error={detail.error} onRetry={detail.reload} />
          {downloadError && <ErrorAlert error={downloadError} />}
          {detail.loading && !item ? <Loading /> : item && (
            <>
              <dl className="p-kv">
                <dt>Reference ID</dt><dd>{item.reference_id}</dd>
                <dt>Session ID</dt><dd><code>{item.id}</code> <CopyButton value={item.id} /></dd>
                <dt>Status</dt><dd><StatusBadge status={item.status} /></dd>
                <dt>Result</dt><dd>{item.decision ? <StatusBadge status={item.decision} /> : humanize(item.final_result)}</dd>
                <dt>Document</dt><dd>{documentLabel(item.document_type)} · {item.country}</dd>
                <dt>Checks requested</dt><dd>{humanize(item.verification_level)}</dd>
                <dt>Created</dt><dd>{dateTime(item.created_at)}</dd>
                <dt>Last update</dt><dd>{dateTime(item.updated_at)}</dd>
                {item.failure_reasons.length > 0 && <><dt>Why it did not pass</dt><dd>{item.failure_reasons.map(reason).join(", ")}</dd></>}
                {item.erased && <><dt>Data</dt><dd>Erased on request</dd></>}
              </dl>
              {item.result.checks && Object.keys(item.result.checks).length > 0 && (
                <>
                  <h3 className="p-small" style={{ marginTop: 16 }}>Checks</h3>
                  <dl className="p-kv">
                    {Object.entries(item.result.checks).map(([name, value]) => (
                      <div key={name} style={{ display: "contents" }}><dt>{humanize(name)}</dt><dd><StatusBadge status={String(value)} /></dd></div>
                    ))}
                  </dl>
                </>
              )}
              {item.result.identity && (
                <>
                  <h3 className="p-small" style={{ marginTop: 16 }}>Identity {item.identity_visible ? "" : "(masked)"}</h3>
                  <dl className="p-kv">
                    {Object.entries(item.result.identity).filter(([, value]) => value !== null && typeof value !== "object").map(([name, value]) => (
                      <div key={name} style={{ display: "contents" }}><dt>{humanize(name)}</dt><dd>{String(value)}</dd></div>
                    ))}
                  </dl>
                </>
              )}
            </>
          )}
        </Modal>
      )}
    </>
  );
}
