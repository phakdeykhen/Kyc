import { useState } from "react";
import { Link } from "react-router-dom";
import { get, post } from "../api";
import { useAsync } from "../useAsync";
import type { Application, Paged } from "../types";
import { Alert, Empty, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, StatusBadge } from "../components/ui";
import { dateTime, humanize, number } from "../format";

type Status = "PENDING" | "APPROVED" | "REJECTED" | "";

export default function AdminApplicationsPage() {
  const [status, setStatus] = useState<Status>("PENDING");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Application | null>(null);
  const [decision, setDecision] = useState<"approve" | "reject" | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const { data, error, loading, reload } = useAsync((signal) =>
    get<Paged<Application>>("/api/admin/applications", { status, page, page_size: 20 }, signal), [status, page]);

  const decide = async () => {
    if (!selected || !decision) return;
    setBusy(true);
    setActionError("");
    try {
      await post(`/api/admin/applications/${selected.id}/${decision}`, { note });
      setSelected(null); setDecision(null); setNote("");
      await reload();
    } catch (caught) {
      setActionError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHead title="Partner applications" description="Approve to provision an isolated sandbox with default quotas, or reject with a reason." />
      <div className="p-card">
        <div className="p-filters">
          <select className="p-select" value={status} onChange={(event) => { setStatus(event.target.value as Status); setPage(1); }} aria-label="Status">
            <option value="PENDING">Pending</option><option value="APPROVED">Approved</option><option value="REJECTED">Rejected</option><option value="">All</option>
          </select>
        </div>
        <ErrorAlert error={error} onRetry={reload} />
        {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No applications">Nothing matches this filter.</Empty> : (
          <>
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Company</th><th>Country</th><th>Type</th><th>Volume / month</th><th>Services</th><th>Submitted</th><th>Status</th><th /></tr></thead>
                <tbody>
                  {data.items.map((item) => (
                    <tr key={item.id}>
                      <td><Link to={`/admin/partners/${item.partner_id}`}>{item.partner?.company_name}</Link><div className="p-small p-faint">{item.partner?.company_email}</div></td>
                      <td>{item.partner?.country}</td>
                      <td>{humanize(item.partner?.business_type ?? "")}</td>
                      <td>{number(item.estimated_monthly_volume)}</td>
                      <td className="p-small">{item.requested_services.join(", ")}</td>
                      <td className="p-small">{dateTime(item.submitted_at)}</td>
                      <td><StatusBadge status={item.status} /></td>
                      <td>{item.status === "PENDING" && <button className="p-btn small" onClick={() => setSelected(item)}>Review</button>}</td>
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
        <Modal wide title={`Review ${selected.partner?.company_name}`} onClose={() => { setSelected(null); setDecision(null); }}
          footer={decision ? <>
            <button className="p-btn" onClick={() => setDecision(null)}>Back</button>
            <button className={`p-btn ${decision === "approve" ? "primary" : "danger"}`} disabled={busy || note.trim().length < 3} onClick={decide}>
              Confirm {decision === "approve" ? "approval" : "rejection"}
            </button>
          </> : <>
            <button className="p-btn danger" onClick={() => setDecision("reject")}>Reject</button>
            <button className="p-btn primary" onClick={() => setDecision("approve")}>Approve</button>
          </>}>
          {actionError && <Alert tone="danger">{actionError}</Alert>}
          <dl className="p-kv">
            <dt>Registration number</dt><dd>{selected.partner?.registration_number} ({selected.partner?.country})</dd>
            <dt>Website</dt><dd>{selected.partner?.website ?? "—"}</dd>
            <dt>Contact</dt><dd>{selected.partner?.contact_name} · {selected.partner?.contact_phone}</dd>
            <dt>Address</dt><dd>{selected.partner?.business_address}</dd>
            <dt>Use case</dt><dd>{selected.use_case}</dd>
            <dt>Services</dt><dd>{selected.requested_services.join(", ")}</dd>
            <dt>Estimated volume</dt><dd>{number(selected.estimated_monthly_volume)} per month</dd>
          </dl>
          {decision && <Field label={decision === "approve" ? "Approval note (what you checked)" : "Reason shown to the partner"}>
            <textarea className="p-textarea" value={note} onChange={(event) => setNote(event.target.value)} autoFocus />
          </Field>}
        </Modal>
      )}
    </>
  );
}
