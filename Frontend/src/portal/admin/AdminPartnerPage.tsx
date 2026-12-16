import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { get, post } from "../api";
import { useAsync } from "../useAsync";
import type { Application, Partner } from "../types";
import { Alert, ErrorAlert, Field, Loading, Modal, PageHead, StatusBadge } from "../components/ui";
import { dateTime, humanize } from "../format";
import { AdminPartnerExtras } from "./AdminPartnerExtras";

export interface PartnerDetail {
  partner: Partner;
  application: Application | null;
  environments: { environment: string; status: string; organization_id: string }[];
  members: { id: string; email: string; full_name: string; role: string; status: string; two_factor_enabled: boolean }[];
  audit: { action: string; actor: string; environment: string | null; at: string }[];
}

export default function AdminPartnerPage() {
  const { partnerId = "" } = useParams();
  const { data, error, loading, reload } = useAsync((signal) => get<PartnerDetail>(`/api/admin/partners/${partnerId}`, undefined, signal), [partnerId]);
  const [action, setAction] = useState<"suspend" | "reactivate" | null>(null);
  const [note, setNote] = useState("");
  const [actionError, setActionError] = useState("");

  const run = async () => {
    if (!action) return;
    setActionError("");
    try {
      await post(`/api/admin/partners/${partnerId}/${action}`, { note });
      setAction(null); setNote("");
      await reload();
    } catch (caught) {
      setActionError((caught as Error).message);
    }
  };

  return (
    <>
      <p className="p-small" style={{ marginBottom: 8 }}><Link to="/admin/partners">← Partners</Link></p>
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <div className="p-card"><Loading rows={6} /></div> : data && (
        <div className="p-stack">
          <PageHead title={data.partner.company_name} description={`${humanize(data.partner.business_type)} · ${data.partner.country} · registered ${dateTime(data.partner.created_at)}`}
            actions={<>
              <StatusBadge status={data.partner.status} />
              {data.environments.length > 0 && <Link className="p-btn" to={`/admin/sessions?partner=${data.partner.id}`}>View sessions</Link>}
              {data.partner.status === "ACTIVE" && <button className="p-btn danger" onClick={() => setAction("suspend")}>Suspend</button>}
              {data.partner.status === "SUSPENDED" && <button className="p-btn" onClick={() => setAction("reactivate")}>Reactivate</button>}
            </>} />
          <div className="p-grid p-grid-2" style={{ alignItems: "start" }}>
            <div className="p-card">
              <div className="p-card-head"><h2>Company</h2></div>
              <dl className="p-kv p-card-pad">
                <dt>Registration</dt><dd>{data.partner.registration_number}</dd>
                <dt>Email</dt><dd>{data.partner.company_email}</dd>
                <dt>Contact</dt><dd>{data.partner.contact_name} · {data.partner.contact_phone}</dd>
                <dt>Website</dt><dd>{data.partner.website ?? "—"}</dd>
                <dt>Address</dt><dd>{data.partner.business_address}</dd>
                <dt>Production</dt><dd><StatusBadge status={data.partner.production_status} /></dd>
                <dt>Plan</dt><dd>{humanize(data.partner.plan)}</dd>
                {data.application && <><dt>Use case</dt><dd>{data.application.use_case}</dd></>}
              </dl>
            </div>
            <div className="p-stack">
              <div className="p-card">
                <div className="p-card-head"><h2>Environments</h2></div>
                <table className="p-table"><tbody>
                  {data.environments.length === 0 ? <tr><td className="p-muted">None provisioned.</td></tr> : data.environments.map((env) => (
                    <tr key={env.environment}><td>{env.environment}</td><td><StatusBadge status={env.status} /></td><td className="mono p-small p-faint">{env.organization_id}</td></tr>
                  ))}
                </tbody></table>
              </div>
              <div className="p-card">
                <div className="p-card-head"><h2>Team</h2></div>
                <table className="p-table"><tbody>
                  {data.members.map((member) => (
                    <tr key={member.id}><td>{member.full_name}<div className="p-small p-faint">{member.email}</div></td><td>{humanize(member.role)}</td><td><StatusBadge status={member.status} /></td><td className="p-small">{member.two_factor_enabled ? "2FA on" : "2FA off"}</td></tr>
                  ))}
                </tbody></table>
              </div>
            </div>
          </div>
          <AdminPartnerExtras partnerId={partnerId} detail={data} onChange={reload} />
          <div className="p-card">
            <div className="p-card-head"><h2>Audit trail</h2></div>
            <table className="p-table"><thead><tr><th>Action</th><th>Actor</th><th>Environment</th><th>When</th></tr></thead><tbody>
              {data.audit.map((row, index) => <tr key={index}><td>{humanize(row.action)}</td><td className="mono p-small">{row.actor}</td><td>{row.environment ?? "—"}</td><td className="p-small">{dateTime(row.at)}</td></tr>)}
            </tbody></table>
          </div>
        </div>
      )}
      {action && (
        <Modal title={action === "suspend" ? "Suspend partner" : "Reactivate partner"} onClose={() => setAction(null)}
          footer={<><button className="p-btn" onClick={() => setAction(null)}>Cancel</button><button className={`p-btn ${action === "suspend" ? "danger" : "primary"}`} disabled={note.trim().length < 3} onClick={run}>Confirm</button></>}>
          {action === "suspend" && <Alert tone="warning">All API keys in every environment stop working immediately and every team member is signed out.</Alert>}
          {actionError && <Alert tone="danger">{actionError}</Alert>}
          <Field label="Reason (audited)"><textarea className="p-textarea" value={note} onChange={(event) => setNote(event.target.value)} /></Field>
        </Modal>
      )}
    </>
  );
}
