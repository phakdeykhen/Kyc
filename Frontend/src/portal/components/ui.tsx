import { useEffect, useState, type ReactNode } from "react";
import { AlertCircle, AlertTriangle, CheckCircle2, Check, Copy, Info, Inbox, X } from "lucide-react";
import type { Environment } from "../types";

export function Alert({ tone = "info", title, children }: { tone?: "info" | "danger" | "warning" | "success"; title?: string; children?: ReactNode }) {
  const Icon = tone === "danger" ? AlertCircle : tone === "warning" ? AlertTriangle : tone === "success" ? CheckCircle2 : Info;
  return (
    <div className={`p-alert ${tone}`} role={tone === "danger" ? "alert" : "status"}>
      <Icon size={16} />
      <div>{title && <strong style={{ display: "block", marginBottom: children ? 2 : 0 }}>{title}</strong>}{children}</div>
    </div>
  );
}

export function ErrorAlert({ error, onRetry }: { error: string; onRetry?: () => void }) {
  if (!error) return null;
  return (
    <Alert tone="danger" title="Something went wrong">
      <div className="p-row"><span>{error}</span>{onRetry && <button className="p-btn small" onClick={onRetry}>Try again</button>}</div>
    </Alert>
  );
}

export function Empty({ title, children, icon, action }: { title: string; children?: ReactNode; icon?: ReactNode; action?: ReactNode }) {
  return (
    <div className="p-empty">
      {icon ?? <Inbox size={32} />}
      <h3>{title}</h3>
      {children && <p style={{ maxWidth: 440, margin: "0 auto" }}>{children}</p>}
      {action && <div style={{ marginTop: 14 }}>{action}</div>}
    </div>
  );
}

export function Loading({ rows = 3, label = "Loading" }: { rows?: number; label?: string }) {
  return (
    <div className="p-stack" style={{ padding: 20, gap: 10 }} aria-busy="true" aria-label={label}>
      {Array.from({ length: rows }, (_, index) => <div key={index} className="p-skeleton" style={{ height: 14, width: `${90 - index * 12}%` }} />)}
    </div>
  );
}

export function Spinner() {
  return <span className="p-spinner" aria-hidden="true" />;
}

const TONES: Record<string, string> = {
  ACTIVE: "success", APPROVED: "success", OK: "success", UP: "success", CURRENT: "success", SIGNED_IN: "success", ADMIN_SIGNED_IN: "success",
  WARNING: "warning", LOGIN_FAILED: "warning", OPEN: "warning", INVESTIGATING: "warning", MEDIUM: "warning", DEGRADED: "warning", CUSTOMIZED: "accent", CONTAINED: "accent", INFO: "accent",
  CRITICAL: "danger", HIGH: "danger", OUTAGE: "danger", RESOLVED: "success",
  CREATED: "accent", IN_PROGRESS: "accent", NOT_DECIDED: "", CANCELLED: "", TECHNICAL_ERROR: "danger", REVIEW_OR_PASS: "warning", FAIL_OR_REVIEW: "warning", NOT_CONFIGURED: "warning",
  LIMIT_REACHED: "danger", DOWN: "danger", LOCKED: "danger", ACCOUNT_LOCKED: "danger", API_KEY_REVOKED_BY_ADMIN: "danger", PARTNER_SUSPENDED: "danger", READY: "success", NOT_READY: "warning", PASS: "success", DELIVERED: "success", COMPLETED: "success", PAID: "success", VERIFIED: "success",
  PENDING: "warning", MANUAL_REVIEW: "warning", SUBMITTED: "warning", UNDER_REVIEW: "warning", REVIEW: "warning", ISSUED: "warning", INVITED: "warning", DRAFT: "accent",
  MATCHED: "success", ENROLLED: "success", CONFIRMED: "success", NO_MATCH: "", NOT_ENROLLED: "", AMBIGUOUS: "warning", POOR_QUALITY: "warning",
  RESUBMISSION_REQUIRED: "warning", ON_HOLD: "warning", PROCESSING: "accent", NOT_REVIEWED: "", APPROVE: "success", REJECT: "danger", REQUEST_RECAPTURE: "warning",
  DELETION_REQUESTED: "warning", CAPTURED: "accent", LIVENESS_FAILED: "danger", DELETED: "danger",
  REJECTED: "danger", SUSPENDED: "danger", FAIL: "danger", FAILED: "danger", REVOKED: "danger", ABANDONED: "danger", EXPIRED: "danger", DISABLED: "danger", VOID: "danger",
};

export function StatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <span className="p-badge">—</span>;
  return <span className={`p-badge ${TONES[status] ?? ""}`}><span className="dot" />{status.replace(/_/g, " ").toLowerCase()}</span>;
}

export function EnvBadge({ environment }: { environment: Environment }) {
  return <span className={`p-badge p-env-badge ${environment === "SANDBOX" ? "warning" : "success"}`}><span className="dot" />{environment === "SANDBOX" ? "Sandbox" : "Live"}</span>;
}

export function SimulatedBadge({ label = "Simulated" }: { label?: string }) {
  return <span className="p-sim-banner" title="This result comes from a sandbox simulation, not a real check.">{label}</span>;
}

export function CopyButton({ value, label = "Copy", small = true }: { value: string; label?: string; small?: boolean }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch {
      window.prompt("Copy this value:", value);
    }
  };
  return (
    <button type="button" className={`p-btn ${small ? "small" : ""}`} onClick={copy} aria-label={copied ? "Copied" : label}>
      {copied ? <Check size={13} /> : <Copy size={13} />}{copied ? "Copied" : label}
    </button>
  );
}

export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="p-modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className={`p-modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="p-modal-head"><h2>{title}</h2><button className="p-btn ghost icon" onClick={onClose} aria-label="Close"><X size={16} /></button></div>
        <div className="p-modal-body">{children}</div>
        {footer && <div className="p-modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function StatTile({ label, value, hint, icon }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="p-card p-stat">
      <div className="p-stat-label">{icon}{label}</div>
      <div className="p-stat-value">{value}</div>
      {hint && <div className="p-stat-hint">{hint}</div>}
    </div>
  );
}

export function Pagination({ page, pages, total, onPage }: { page: number; pages: number; total: number; onPage: (page: number) => void }) {
  return (
    <div className="p-pagination">
      <span>{total.toLocaleString()} result{total === 1 ? "" : "s"}</span>
      <div className="p-row">
        <button className="p-btn small" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
        <span>Page {page} of {Math.max(pages, 1)}</span>
        <button className="p-btn small" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
      </div>
    </div>
  );
}

/**
 * A labelled form field. `required` adds a red asterisk; `optional` adds "(optional)".
 * Use `custom` for controls that are not native inputs (dropdowns): it renders a <div>, because a
 * wrapping <label> would forward clicks inside an open dropdown back to its button.
 */
export function Field({ label, hint, children, error, full, required, optional, custom }: {
  label: string; hint?: string; children: ReactNode; error?: string; full?: boolean; required?: boolean; optional?: boolean; custom?: boolean;
}) {
  const Wrapper = custom ? "div" : "label";
  return (
    <Wrapper className={`p-field ${full ? "full" : ""}`}>
      <span className="p-label">
        {label}
        {required && <span className="p-required" aria-hidden="true"> *</span>}
        {required && <span className="p-sr-only"> (required)</span>}
        {optional && <span className="p-optional"> (optional)</span>}
      </span>
      {children}
      {error ? <span className="p-small" role="alert" style={{ color: "var(--p-danger)" }}>{error}</span> : hint && <span className="p-hint">{hint}</span>}
    </Wrapper>
  );
}

export function PageHead({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="p-page-head">
      <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
      {actions && <div className="p-row">{actions}</div>}
    </div>
  );
}
