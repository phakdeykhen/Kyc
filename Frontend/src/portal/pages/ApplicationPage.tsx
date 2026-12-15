import { CheckCircle2, Clock, XCircle } from "lucide-react";
import { get } from "../api";
import { useAsync } from "../useAsync";
import type { Application, Me } from "../types";
import { usePortal } from "../usePortal";
import { Alert, ErrorAlert, Loading, PageHead, StatusBadge } from "../components/ui";
import { dateTime, humanize, number } from "../format";

export default function ApplicationPage() {
  const { me, refresh } = usePortal();
  const { data, error, loading, reload } = useAsync((signal) => get<Application>("/api/partner/application", undefined, signal), []);
  const partner = (me as Me | null)?.partner;

  const steps = [
    { label: "Application submitted", done: true, at: data?.submitted_at },
    { label: "Platform review", done: data?.status !== "PENDING", at: data?.reviewed_at },
    { label: data?.status === "REJECTED" ? "Rejected" : "Sandbox access", done: data?.status === "APPROVED", at: data?.status === "APPROVED" ? data.reviewed_at : null },
  ];

  return (
    <>
      <PageHead title="Application status" description="Your company registration and its review."
        actions={<button className="p-btn" onClick={async () => { await reload(); await refresh(); }}>Refresh</button>} />
      <ErrorAlert error={error} onRetry={reload} />
      {loading && !data ? <div className="p-card"><Loading /></div> : data && partner && (
        <div className="p-stack">
          {data.status === "PENDING" && <Alert tone="warning" title="Under review">A platform administrator is reviewing your application. You will get sandbox access as soon as it is approved.</Alert>}
          {data.status === "APPROVED" && <Alert tone="success" title="Approved">Your sandbox is ready. Create a sandbox API key to start integrating.</Alert>}
          {data.status === "REJECTED" && <Alert tone="danger" title="Not approved">{data.decision_note ?? "Contact support for details."}</Alert>}
          <div className="p-card p-card-pad">
            <div className="p-grid p-grid-3">
              {steps.map((step) => (
                <div key={step.label} className="p-row" style={{ alignItems: "flex-start" }}>
                  {step.done ? (data.status === "REJECTED" && step.label === "Rejected" ? <XCircle color="var(--p-danger)" size={20} /> : <CheckCircle2 color="var(--p-success)" size={20} />) : <Clock color="var(--p-faint)" size={20} />}
                  <div><strong>{step.label}</strong><div className="p-small p-muted">{step.at ? dateTime(step.at) : "Waiting"}</div></div>
                </div>
              ))}
            </div>
          </div>
          <div className="p-grid p-grid-2">
            <div className="p-card">
              <div className="p-card-head"><h2>Company</h2><StatusBadge status={partner.status} /></div>
              <dl className="p-kv p-card-pad">
                <dt>Company</dt><dd>{partner.company_name}</dd>
                <dt>Registration number</dt><dd>{partner.registration_number}</dd>
                <dt>Country</dt><dd>{partner.country}</dd>
                <dt>Business type</dt><dd>{humanize(partner.business_type)}</dd>
                <dt>Website</dt><dd>{partner.website ?? "—"}</dd>
                <dt>Company email</dt><dd>{partner.company_email}</dd>
                <dt>Contact</dt><dd>{partner.contact_name} · {partner.contact_phone}</dd>
                <dt>Address</dt><dd>{partner.business_address}</dd>
              </dl>
            </div>
            <div className="p-card">
              <div className="p-card-head"><h2>Application</h2><StatusBadge status={data.status} /></div>
              <dl className="p-kv p-card-pad">
                <dt>Use case</dt><dd>{data.use_case}</dd>
                <dt>Monthly volume</dt><dd>{number(data.estimated_monthly_volume)}</dd>
                <dt>Services</dt><dd>{data.requested_services.map(humanize).join(", ")}</dd>
                <dt>Terms accepted</dt><dd>{data.terms_version}</dd>
                <dt>Submitted</dt><dd>{dateTime(data.submitted_at)}</dd>
                {data.decision_note && <><dt>Reviewer note</dt><dd>{data.decision_note}</dd></>}
              </dl>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
