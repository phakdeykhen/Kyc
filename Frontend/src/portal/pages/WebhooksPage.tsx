import { useState } from "react";
import { Link } from "react-router-dom";
import { KeyRound, Pencil, Plus, RefreshCw, RotateCw, Send, Trash2, Webhook as WebhookIcon } from "lucide-react";
import { del, get, patch, post } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import type { EnvironmentInfo } from "../types";
import { Alert, CopyButton, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Spinner, StatusBadge } from "../components/ui";
import { dateTime, relative } from "../format";

interface Webhook {
  id: string;
  environment: string;
  name: string;
  url: string;
  description: string | null;
  event_types: string[];
  active: boolean;
  created_at: string;
  disabled_at: string | null;
  consecutive_failures: number;
  previous_secret_expires_at: string | null;
}
interface EventType { type: string; description: string }
interface Catalog { events: EventType[]; signature_header: string; tolerance_seconds: number }
interface Delivery {
  id: string; event_id: string; event_type: string; status: string; attempts: number; kind: "EVENT" | "TEST" | "RETRY";
  next_attempt_at: string | null; last_attempt_at: string | null; last_status_code: number | null; last_error: string | null;
  delivered_at: string | null; created_at: string;
}
interface Attempt { attempt_number: number; status_code: number | null; error: string | null; created_at: string }
interface Issued { webhook: Webhook; signing_secret: string; notice: string }

const OVERLAP_OPTIONS: [number, string][] = [[0, "Immediately"], [1, "After 1 hour"], [24, "After 24 hours"], [72, "After 3 days"], [168, "After 7 days"]];

function SecretModal({ issued, rotated, onClose }: { issued: Issued; rotated: boolean; onClose: () => void }) {
  const [stored, setStored] = useState(false);
  return (
    <Modal title={rotated ? "Signing secret rotated" : "Webhook added"} onClose={() => stored && onClose()}
      footer={<button className="p-btn primary" disabled={!stored} onClick={onClose}>Done</button>}>
      <div className="p-stack">
        <Alert tone="warning" title="Copy the signing secret now">{issued.notice}</Alert>
        <div className="p-secret"><code>{issued.signing_secret}</code><CopyButton value={issued.signing_secret} /></div>
        <p className="p-small p-muted">Use it to verify the <code>KYC-Signature</code> header on every delivery. The <Link to="/partner/docs">documentation</Link> has verification code for each language.</p>
        <label className="p-check"><input type="checkbox" checked={stored} onChange={(event) => setStored(event.target.checked)} />I have stored this secret somewhere safe.</label>
      </div>
    </Modal>
  );
}

function WebhookForm({ environment, events, existing, onClose, onSaved }: {
  environment: string; events: EventType[]; existing?: Webhook; onClose: () => void; onSaved: (issued?: Issued) => void;
}) {
  const [name, setName] = useState(existing?.name ?? "");
  const [url, setUrl] = useState(existing?.url ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [chosen, setChosen] = useState<string[]>(existing?.event_types ?? events.filter((item) => item.type.startsWith("kyc.")).map((item) => item.type));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toggle = (type: string) => setChosen((current) => current.includes(type) ? current.filter((item) => item !== type) : [...current, type]);
  const submit = async () => {
    setBusy(true); setError("");
    try {
      const body = { name, url, event_types: chosen, description: description.trim() || null };
      if (existing) {
        await patch(`/api/partner/webhooks/${existing.id}`, body);
        onSaved();
      } else {
        onSaved(await post<Issued>("/api/partner/webhooks", { ...body, environment }));
      }
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={existing ? `Edit “${existing.name}”` : "Add webhook endpoint"} onClose={onClose} wide
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button><button className="p-btn primary" disabled={busy || !name.trim() || !url.trim() || !chosen.length} onClick={submit}>{busy && <Spinner />}{existing ? "Save changes" : "Add endpoint"}</button></>}>
      <div className="p-stack">
        <ErrorAlert error={error} />
        <div className="p-form-grid">
          <Field label="Name"><input className="p-input" value={name} maxLength={120} onChange={(event) => setName(event.target.value)} autoFocus /></Field>
          <Field label="Endpoint URL" hint={environment === "PRODUCTION" ? "Must use HTTPS" : "Public HTTPS URL recommended"}><input className="p-input" placeholder="https://api.example.com/kyc/webhooks" value={url} onChange={(event) => setUrl(event.target.value)} /></Field>
          <Field label="Description" full><input className="p-input" value={description} maxLength={200} onChange={(event) => setDescription(event.target.value)} /></Field>
        </div>
        <div>
          <span className="p-label">Events</span>
          <div className="p-stack" style={{ gap: 8, marginTop: 6 }}>
            {events.map((item) => (
              <label key={item.type} className="p-check">
                <input type="checkbox" checked={chosen.includes(item.type)} onChange={() => toggle(item.type)} />
                <span><code>{item.type}</code> <span className="p-muted">{item.description}</span></span>
              </label>
            ))}
          </div>
        </div>
      </div>
    </Modal>
  );
}

function DeliveryLog({ webhook, manage }: { webhook: Webhook; manage: boolean }) {
  const [status, setStatus] = useState("");
  const deliveries = useAsync((signal) => get<{ items: Delivery[] }>(`/api/partner/webhooks/${webhook.id}/deliveries`, { status: status || undefined, limit: 50 }, signal), [webhook.id, status]);
  const [open, setOpen] = useState<Delivery | null>(null);
  const attempts = useAsync((signal) => open ? get<{ items: Attempt[] }>(`/api/partner/webhooks/${webhook.id}/deliveries/${open.id}/attempts`, undefined, signal) : Promise.resolve(null), [open?.id]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const retry = async (delivery: Delivery) => {
    setBusy(delivery.id); setError("");
    try { await post(`/api/partner/webhooks/${webhook.id}/deliveries/${delivery.id}/retry`); await deliveries.reload(); } catch (caught) { setError((caught as Error).message); } finally { setBusy(""); }
  };
  return (
    <div className="p-card">
      <div className="p-filters" style={{ alignItems: "center" }}>
        <strong style={{ marginRight: "auto" }}>Deliveries for “{webhook.name}”</strong>
        <select className="p-select" value={status} onChange={(event) => setStatus(event.target.value)} aria-label="Delivery status">
          <option value="">All statuses</option><option value="PENDING">Pending</option><option value="DELIVERED">Delivered</option><option value="ABANDONED">Failed</option>
        </select>
        <button className="p-btn small" onClick={deliveries.reload}><RefreshCw size={13} />Refresh</button>
      </div>
      {error && <div className="p-card-pad"><ErrorAlert error={error} /></div>}
      {deliveries.loading && !deliveries.data ? <Loading /> : deliveries.error ? <div className="p-card-pad"><ErrorAlert error={deliveries.error} onRetry={deliveries.reload} /></div> : !deliveries.data?.items.length ? (
        <Empty title="No deliveries yet">Send a test event, or run a verification in the playground, to see deliveries here.</Empty>
      ) : (
        <div className="p-table-wrap">
          <table className="p-table">
            <thead><tr><th>Event</th><th>Kind</th><th>Status</th><th>Attempts</th><th>Last response</th><th>Next attempt</th><th>Created</th><th /></tr></thead>
            <tbody>
              {deliveries.data.items.map((item) => (
                <tr key={item.id}>
                  <td><code>{item.event_type}</code><div className="p-small p-muted">{item.event_id}</div></td>
                  <td className="p-small">{item.kind === "EVENT" ? "Event" : item.kind === "TEST" ? "Test" : "Manual retry"}</td>
                  <td><StatusBadge status={item.status === "ABANDONED" ? "FAILED" : item.status} /></td>
                  <td>{item.attempts}</td>
                  <td className="p-small">{item.last_status_code ? `HTTP ${item.last_status_code}` : item.last_error ?? "—"}</td>
                  <td className="p-small">{item.status === "PENDING" && item.next_attempt_at ? relative(item.next_attempt_at) : "—"}</td>
                  <td className="p-small">{dateTime(item.created_at)}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button className="p-btn small" onClick={() => setOpen(item)}>Attempts</button>{" "}
                    {manage && item.status !== "PENDING" && <button className="p-btn small" disabled={busy === item.id} onClick={() => retry(item)}>{busy === item.id ? <Spinner /> : <RotateCw size={13} />}Retry</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && (
        <Modal title={`Attempts for ${open.event_type}`} onClose={() => setOpen(null)}>
          {attempts.loading ? <Loading rows={2} /> : attempts.error ? <ErrorAlert error={attempts.error} /> : !attempts.data?.items.length ? <p className="p-muted">No attempt has been made yet.</p> : (
            <table className="p-table">
              <thead><tr><th>#</th><th>Result</th><th>When</th></tr></thead>
              <tbody>{attempts.data.items.map((attempt) => (
                <tr key={`${attempt.attempt_number}-${attempt.created_at}`}>
                  <td>{attempt.attempt_number}</td>
                  <td>{attempt.status_code ? `HTTP ${attempt.status_code}` : ""}{attempt.error ? ` ${attempt.error}` : ""}</td>
                  <td className="p-small">{dateTime(attempt.created_at)}</td>
                </tr>
              ))}</tbody>
            </table>
          )}
        </Modal>
      )}
    </div>
  );
}

export default function WebhooksPage() {
  const { environment, can } = usePortal();
  const hooks = useAsync((signal) => get<{ items: Webhook[] }>("/api/partner/webhooks", { environment }, signal), [environment]);
  const meta = useAsync(async (signal) => {
    const [catalog, envs] = await Promise.all([
      get<Catalog>("/api/partner/webhooks/events", undefined, signal),
      get<{ environments: EnvironmentInfo[] }>("/api/partner/environments", undefined, signal),
    ]);
    return { catalog, envs: envs.environments };
  }, []);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Webhook | null>(null);
  const [issued, setIssued] = useState<{ value: Issued; rotated: boolean } | null>(null);
  const [rotating, setRotating] = useState<Webhook | null>(null);
  const [overlap, setOverlap] = useState(24);
  const [removing, setRemoving] = useState<Webhook | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [actionError, setActionError] = useState("");

  const available = Boolean(meta.data?.envs.find((item) => item.environment === environment)?.available);
  const manage = can("webhooks:manage") && (environment === "SANDBOX" || can("keys:manage_live"));
  const items = hooks.data?.items ?? [];
  const current = items.find((item) => item.id === selected) ?? items[0];

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true); setActionError(""); setNotice("");
    try { await action(); await hooks.reload(); } catch (caught) { setActionError((caught as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="p-stack" style={{ gap: 20 }}>
      <PageHead title="Webhooks" description={<>Signed event notifications for the <EnvBadge environment={environment} /> environment.</>}
        actions={manage && available && <button className="p-btn primary" disabled={!meta.data} onClick={() => setAdding(true)}><Plus size={15} />Add endpoint</button>} />
      <ErrorAlert error={meta.error || actionError} />
      {notice && <Alert tone="success">{notice}</Alert>}
      {environment === "PRODUCTION" && meta.data && !available && (
        <Alert tone="info" title="Production webhooks are locked">Production endpoints can be added after your Go Live request is approved.</Alert>
      )}
      {meta.data && (
        <div className="p-card p-card-pad p-small">
          Each delivery is a JSON POST with a <code>{meta.data.catalog.signature_header}</code> header (<code>t=timestamp,v1=HMAC-SHA256</code>).
          Reject deliveries older than {meta.data.catalog.tolerance_seconds / 60} minutes and de-duplicate on <code>KYC-Event-ID</code>.
          Failed deliveries are retried with backoff for up to a day; each attempt is listed below.
        </div>
      )}
      <div className="p-card">
        {hooks.loading && !hooks.data ? <Loading /> : hooks.error ? <div className="p-card-pad"><ErrorAlert error={hooks.error} onRetry={hooks.reload} /></div> : !items.length ? (
          <Empty title="No webhook endpoints" icon={<WebhookIcon size={32} />}
            action={manage && available ? <button className="p-btn primary" onClick={() => setAdding(true)}><Plus size={15} />Add your first endpoint</button> : undefined}>
            Receive <code>kyc.verified</code>, <code>kyc.rejected</code> and other events as they happen.
          </Empty>
        ) : (
          <div className="p-table-wrap">
            <table className="p-table">
              <thead><tr><th>Name</th><th>URL</th><th>Events</th><th>Status</th><th>Created</th>{manage && <th />}</tr></thead>
              <tbody>
                {items.map((hook) => (
                  <tr key={hook.id} className={current?.id === hook.id ? "selected" : ""} onClick={() => setSelected(hook.id)} style={{ cursor: "pointer" }}>
                    <td><strong>{hook.name}</strong>{hook.description && <div className="p-small p-muted">{hook.description}</div>}
                      {hook.previous_secret_expires_at && <div className="p-small p-muted"><KeyRound size={11} /> Previous secret valid until {dateTime(hook.previous_secret_expires_at)}</div>}</td>
                    <td className="p-small"><code>{hook.url}</code></td>
                    <td className="p-small">{hook.event_types.join(", ")}</td>
                    <td><StatusBadge status={hook.active ? "ACTIVE" : "DISABLED"} />{hook.consecutive_failures > 0 && <div className="p-small p-muted">{hook.consecutive_failures} failures in a row</div>}</td>
                    <td className="p-small">{dateTime(hook.created_at)}</td>
                    {manage && (
                      <td style={{ whiteSpace: "nowrap" }} onClick={(event) => event.stopPropagation()}>
                        <button className="p-btn small" disabled={busy} onClick={() => act(async () => {
                          await post(`/api/partner/webhooks/${hook.id}/test`);
                          setSelected(hook.id); setNotice(`Test event queued for “${hook.name}”. It appears in the delivery log below.`);
                        })}><Send size={13} />Test</button>{" "}
                        <button className="p-btn small" onClick={() => setEditing(hook)}><Pencil size={13} />Edit</button>{" "}
                        <button className="p-btn small" onClick={() => setRotating(hook)}><RotateCw size={13} />Secret</button>{" "}
                        <button className="p-btn small danger" onClick={() => setRemoving(hook)}><Trash2 size={13} />Delete</button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {current && <DeliveryLog key={current.id} webhook={current} manage={manage} />}

      {adding && meta.data && (
        <WebhookForm environment={environment} events={meta.data.catalog.events} onClose={() => setAdding(false)}
          onSaved={(value) => { setAdding(false); if (value) { setIssued({ value, rotated: false }); setSelected(value.webhook.id); } hooks.reload(); }} />
      )}
      {editing && meta.data && (
        <WebhookForm environment={environment} events={meta.data.catalog.events} existing={editing} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); hooks.reload(); }} />
      )}
      {issued && <SecretModal issued={issued.value} rotated={issued.rotated} onClose={() => setIssued(null)} />}
      {rotating && (
        <Modal title={`Rotate signing secret for “${rotating.name}”`} onClose={() => setRotating(null)}
          footer={<><button className="p-btn" onClick={() => setRotating(null)}>Cancel</button>
            <button className="p-btn primary" disabled={busy} onClick={() => act(async () => {
              const result = await post<Issued>(`/api/partner/webhooks/${rotating.id}/rotate-secret`, { overlap_hours: overlap });
              setRotating(null); setIssued({ value: result, rotated: true });
            })}>{busy && <Spinner />}Rotate secret</button></>}>
          <div className="p-stack">
            <p>A new secret signs every delivery from now on. During the overlap, deliveries carry a signature for the old secret too, so you can deploy the new one without dropping events.</p>
            <Field label="Old secret stops signing"><select className="p-select" value={overlap} onChange={(event) => setOverlap(Number(event.target.value))}>{OVERLAP_OPTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
          </div>
        </Modal>
      )}
      {removing && (
        <Modal title="Delete webhook endpoint" onClose={() => setRemoving(null)}
          footer={<><button className="p-btn" onClick={() => setRemoving(null)}>Cancel</button>
            <button className="p-btn danger" disabled={busy} onClick={() => act(async () => { await del(`/api/partner/webhooks/${removing.id}`); setRemoving(null); setSelected(null); })}>{busy && <Spinner />}Delete</button></>}>
          <Alert tone="danger" title={`“${removing.name}” stops receiving events now`}>Pending deliveries are not sent. The deletion is recorded in your audit trail.</Alert>
        </Modal>
      )}
    </div>
  );
}
