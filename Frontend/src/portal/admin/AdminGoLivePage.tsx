import { useState } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, Circle } from "lucide-react";
import { get, post } from "../api";
import { useAsync } from "../useAsync";
import type { GoLiveRequest, Paged } from "../types";
import { Alert, Empty, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, StatusBadge } from "../components/ui";
import { dateTime, number } from "../format";

type Status = "SUBMITTED" | "APPROVED" | "REJECTED" | "";

/** Superadmin review of production access requests. Approval creates the partner's PRODUCTION environment. */
export default function AdminGoLivePage() {
  const [status, setStatus] = useState<Status>("SUBMITTED");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<GoLiveRequest | null>(null);
  const [decision, setDecision] = useState<"approve" | "reject" | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const { data, error, loading, reload } = useAsync((signal) =>
    get<Paged<GoLiveRequest>>("/api/admin/go-live", { status, page, page_size: 20 }, signal), [status, page]);

  const close = () => { setSelected(null); setDecision(null); setNote(""); setActionError(""); };
  const decide = async () => {
    if (!selected || !decision) return;
    setBusy(true);
    setActionError("");
    try {
      await post(`/api/admin/go-live/${selected.id}/${decision}`, { note });
      close();
      await reload();
    } catch (caught) {
      setActionError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHead title="Go Live requests" description="Approve to open the partner's production environment with production quotas, or reject with a reason they can act on." />
      <div className="p-card">
        <div className="p-filters">
          <select className="p-select" value={status} onChange={(event) => { setStatus(event.target.value as Status); setPage(1); }} aria-label="Status">
            <option value="SUBMITTED">Waiting</option><option value="APPROVED">Approved</option><option value="REJECTED">Rejected</option><option value="">All</option>
          </select>
        </div>
        <ErrorAlert error={error} onRetry={reload} />
        {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No Go Live requests">Nothing matches this filter.</Empty> : (
          <>
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Company</th><th>Volume / month</th><th>Sandbox</th><th>Submitted</th><th>Status</th><th /></tr></thead>
                <tbody>
                  {data.items.map((item) => (
                    <tr key={item.id}>
                      <td><Link to={`/admin/partners/${item.partner?.id}`}>{item.partner?.company_name}</Link><div className="p-small p-faint">{item.partner?.country}</div></td>
                      <td>{number(item.estimated_monthly_volume)}</td>
                      <td className="p-small">{item.readiness.checks.filter((check) => check.passed).length}/{item.readiness.checks.length} checks</td>
                      <td className="p-small">{dateTime(item.submitted_at)}</td>
                      <td><StatusBadge status={item.status} /></td>
                      <td><button className="p-btn small" onClick={() => setSelected(item)}>{item.status === "SUBMITTED" || item.status === "UNDER_REVIEW" ? "Review" : "View"}</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
          </>
        ))}
      </div>
      {selected && (
        <Modal wide title={`Go Live: ${selected.partner?.company_name ?? ""}`} onClose={close}
          footer={selected.status !== "SUBMITTED" && selected.status !== "UNDER_REVIEW" ? <button className="p-btn" onClick={close}>Close</button>
            : decision ? <>
              <button className="p-btn" onClick={() => setDecision(null)}>Back</button>
              <button className={`p-btn ${decision === "approve" ? "primary" : "danger"}`} disabled={busy || note.trim().length < 3} onClick={decide}>
                Confirm {decision === "approve" ? "approval" : "rejection"}
              </button>
            </> : <>
              <button className="p-btn danger" onClick={() => setDecision("reject")}>Reject</button>
              <button className="p-btn primary" onClick={() => setDecision("approve")}>Approve production</button>
            </>}>
          {actionError && <Alert tone="danger">{actionError}</Alert>}
          <dl className="p-kv">
            <dt>Use case</dt><dd>{selected.production_use_case}</dd>
            <dt>Monthly volume</dt><dd>{number(selected.estimated_monthly_volume)}</dd>
            <dt>Integration</dt><dd>{selected.integration_status === "COMPLETE" ? "Finished and tested" : "Almost finished"}</dd>
            <dt>Security contact</dt><dd>{selected.security_contact_name} · {selected.security_contact_email}</dd>
            <dt>Website</dt><dd>{selected.company_profile.production_website || selected.company_profile.website || "—"}</dd>
            <dt>Compliance</dt><dd>{Object.values(selected.compliance).every(Boolean) ? "All statements confirmed" : "Incomplete"}</dd>
            {selected.decision_note && <><dt>Decision note</dt><dd>{selected.decision_note}</dd></>}
          </dl>
          <h3 className="p-small" style={{ marginTop: 16 }}>Sandbox when submitted</h3>
          <ul style={{ listStyle: "none", padding: 0, display: "grid", gap: 6 }}>
            {selected.readiness.checks.map((check) => (
              <li key={check.code} className="p-row">
                {check.passed ? <CheckCircle2 color="var(--p-success)" size={16} /> : <Circle color="var(--p-faint)" size={16} />}
                <span>{check.label}{check.value !== null && <span className="p-muted"> · {number(check.value)}</span>}</span>
              </li>
            ))}
          </ul>
          {decision && <Field label={decision === "approve" ? "Approval note (what you checked)" : "Reason shown to the partner"}>
            <textarea className="p-textarea" value={note} onChange={(event) => setNote(event.target.value)} autoFocus />
          </Field>}
        </Modal>
      )}
    </>
  );
}
