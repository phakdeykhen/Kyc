import { Link } from "react-router-dom";
import type { ConsoleConfig, Filter, FormField, FormSpec, Row } from "./consoleCells";
import { badge, cents, chips, code, count, details, env, label, meter, partner, rate, text, when } from "./consoleCells";

const ENVIRONMENT: Filter = { name: "environment", label: "Environment", options: [["", "All environments"], ["SANDBOX", "Sandbox"], ["PRODUCTION", "Production"]] };
const DAYS: Filter = { name: "days", label: "Period", initial: "30", options: [["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["365", "Last year"]] };
const KEY_STATUS: Filter = { name: "status", label: "Status", options: [["", "Any status"], ["ACTIVE", "Active"], ["REVOKED", "Revoked"], ["EXPIRED", "Expired"]] };

const keyColumns: ConsoleConfig["columns"] = [
  { label: "Key", cell: (row) => <><strong>{row.name}</strong><div>{code(`${row.key_prefix}…`)}</div></> },
  { label: "Partner", cell: partner },
  { label: "Environment", cell: env },
  { label: "Type", cell: (row) => (row.kind === "APPLICATION" ? <span title={row.application}>App · {row.application}</span> : row.kind === "PORTAL" ? "API key" : label(row.kind)) },
  { label: "Scopes", cell: (row) => <span className="p-tag" title={(row.scopes as string[]).join("\n")}>{(row.scopes as string[]).length} scopes</span> },
  { label: "Status", cell: (row) => badge(row.status) },
  { label: "Last used", cell: (row) => (row.last_used_at ? when(row.last_used_at) : <span className="p-faint">Never</span>) },
  { label: "Created", cell: (row) => <span title={row.created_by ?? undefined}>{when(row.created_at)}</span> },
];

const usageColumns: ConsoleConfig["columns"] = [
  { label: "Partner", cell: partner },
  { label: "Environment", cell: env },
  { label: "This month", cell: (row) => meter(row.month_used, row.monthly_quota, row.month_ratio) },
  { label: "Today", cell: (row) => meter(row.today_used, row.daily_limit, row.day_ratio) },
  { label: "Per minute", cell: (row) => count(row.requests_per_minute) },
  { label: "State", cell: (row) => badge(row.level) },
];

const auditColumns: ConsoleConfig["columns"] = [
  { label: "When", cell: (row) => when(row.at) },
  { label: "Action", cell: (row) => badge(row.action) },
  { label: "By", cell: (row) => text(row.actor) },
  { label: "Partner", cell: partner },
  { label: "Details", cell: (row) => details(row.details) },
];

const settingColumns: ConsoleConfig["columns"] = [
  { label: "Setting", cell: (row) => code(row.name) },
  { label: "Value", cell: (row) => <strong>{row.value}</strong> },
  { label: "What it does", cell: (row) => <span className="p-small">{row.description}</span> },
];

const configNote = "Read-only. These values come from the deployment configuration; change them there and redeploy.";

const invoiceColumns: ConsoleConfig["columns"] = [
  { label: "Invoice", cell: (row) => code(row.number) },
  { label: "Partner", cell: partner },
  { label: "Period", cell: (row) => text(row.period) },
  { label: "Amount", cell: (row) => cents(row.total_cents, row.currency) },
  { label: "Status", cell: (row) => badge(row.status) },
  { label: "Issued", cell: (row) => when(row.issued_at) },
  { label: "Paid", cell: (row) => when(row.paid_at) },
];

// --- Operations: forms for the price list, incidents, partner announcements and email templates ---
const PLANS: [string, string][] = [["MONTHLY", "Monthly"], ["PAY_AS_YOU_GO", "Pay as you go"], ["ENTERPRISE", "Enterprise"], ["FREE_SANDBOX", "Free sandbox"]];
const priceFields: FormField[] = [
  { name: "plan", label: "Plan", type: "select", options: PLANS, required: true },
  { name: "interval", label: "Billed", type: "select", options: [["MONTH", "Every month"], ["YEAR", "Every year"]], required: true },
  { name: "currency", label: "Currency", maxLength: 3, required: true, hint: "Three letters, e.g. USD or KHR." },
  { name: "amount_cents", label: "Price", type: "money", required: true, hint: "For the whole billing period." },
  { name: "included_verifications", label: "Verifications included", type: "number", min: 0, hint: "Per billing period. 0 means none included." },
  { name: "overage_cents", label: "Price per extra verification", type: "money", hint: "Charged for each verification above the included amount." },
  { name: "active", label: "Active", type: "checkbox", hint: "Offer this price" },
];
const priceForm = (edit: boolean): FormSpec => ({
  button: edit ? "Edit" : "New price", title: edit ? "Edit price" : "New price", method: edit ? "put" : "post",
  endpoint: (row?: Row) => (edit ? `/api/admin/console/prices/${row!.id}` : "/api/admin/console/prices"), fields: priceFields,
  initial: (row?: Row) => (row ? { plan: row.plan, interval: row.interval, currency: row.currency, amount_cents: row.amount_cents,
    included_verifications: row.included_verifications, overage_cents: row.overage_cents, active: row.active }
    : { plan: "MONTHLY", interval: "MONTH", currency: "USD", amount_cents: null, included_verifications: 0, overage_cents: 0, active: true }),
  success: (values) => `Price for ${label(values.plan)} (${values.interval === "YEAR" ? "yearly" : "monthly"}) saved.`,
});

const SEVERITY: [string, string][] = [["LOW", "Low"], ["MEDIUM", "Medium"], ["HIGH", "High"], ["CRITICAL", "Critical"]];
const incidentCreate: FormSpec = {
  button: "Report incident", title: "Report a security incident", method: "post", endpoint: "/api/admin/console/incidents",
  intro: "Internal to the platform team: partners do not see incidents. Use Partner notifications to tell them.",
  fields: [
    { name: "title", label: "What happened", required: true, maxLength: 200, placeholder: "Credential stuffing against the partner portal" },
    { name: "severity", label: "Severity", type: "select", options: SEVERITY, required: true },
    { name: "partner_id", label: "Partner affected", type: "partner", hint: "Leave on All partners if it is platform-wide." },
    { name: "description", label: "Details", type: "textarea", required: true, maxLength: 4000, placeholder: "What was seen, when, and what was done so far." },
  ],
  initial: () => ({ severity: "MEDIUM", partner_id: "" }), success: (values) => `Incident "${values.title}" opened.`,
};
const incidentUpdate: FormSpec = {
  button: "Update", title: (row?: Row) => `Update · ${row!.title}`, method: "put", endpoint: (row?: Row) => `/api/admin/console/incidents/${row!.id}`,
  fields: [
    { name: "status", label: "Status", type: "select", required: true, options: [["OPEN", "Open"], ["INVESTIGATING", "Investigating"], ["CONTAINED", "Contained"], ["RESOLVED", "Resolved"]] },
    { name: "severity", label: "Severity", type: "select", options: SEVERITY, required: true },
    { name: "resolution", label: "How it was resolved", type: "textarea", maxLength: 2000, required: true, when: (values) => values.status === "RESOLVED" },
  ],
  initial: (row?: Row) => ({ status: row!.status, severity: row!.severity, resolution: row!.resolution ?? "" }),
  success: (values) => `Incident updated: ${label(values.status)}.`,
};

const KINDS: [string, string][] = [["GENERAL", "General"], ["MAINTENANCE", "Planned maintenance"], ["OUTAGE", "Outage"], ["SECURITY", "Security"], ["BILLING", "Billing"]];
const announcementFields: FormField[] = [
  { name: "partner_id", label: "Send to", type: "partner" },
  { name: "kind", label: "Type", type: "select", options: KINDS, required: true },
  { name: "severity", label: "Importance", type: "select", options: [["INFO", "Information"], ["WARNING", "Warning"], ["CRITICAL", "Critical"]], required: true },
  { name: "title", label: "Title", required: true, maxLength: 160 },
  { name: "body", label: "Message", type: "textarea", required: true, maxLength: 2000 },
  { name: "expires_in_days", label: "Show for (days)", type: "number", min: 1, max: 365, hint: "Leave empty to show until you withdraw it." },
];
const notice = (values: Row) => (
  <><div className="p-small p-muted" style={{ marginBottom: 6 }}>Partners see it at the top of their dashboard:</div>
    <div className={`p-alert ${values.severity === "CRITICAL" ? "danger" : values.severity === "WARNING" ? "warning" : "info"}`}>
      <div><strong>{values.title || "Title"}</strong><div style={{ whiteSpace: "pre-wrap" }}>{values.body || "Message"}</div></div>
    </div></>
);
const announce = (preset: Row, button: string, title: string): FormSpec => ({
  button, title, method: "post", endpoint: "/api/admin/console/announcements", fields: announcementFields,
  initial: () => ({ partner_id: "", kind: "GENERAL", severity: "INFO", title: "", body: "", expires_in_days: null, ...preset }),
  preview: notice, submitLabel: "Send to partners",
  success: (values) => (values.partner_id ? `"${values.title}" sent to the partner.` : `"${values.title}" sent to every partner.`),
});
const withdraw: FormSpec = {
  button: "Withdraw", title: (row?: Row) => `Withdraw "${row!.title}"`, method: "post", danger: true, submitLabel: "Withdraw",
  endpoint: (row?: Row) => `/api/admin/console/announcements/${row!.id}/withdraw`, fields: [],
  intro: "Partners stop seeing this notice straight away.", show: (row) => row.state === "ACTIVE", success: "Notice withdrawn.",
};

const fill = (text: string, values: Row) => text.replace(/{{\s*([a-z_]+)\s*}}/g, (match, name: string) => String(values.sample?.[name] ?? match));
const SAMPLE = { company_name: "Angkor Pay", contact_name: "Sokha", portal_url: "https://kyc.opssolution.tech/partner",
  reason: "The business registration document was not readable.", key_name: "Backend server", environment: "production", used_percent: "85" };
const templateEdit: FormSpec = {
  button: "Edit", title: (row?: Row) => `Edit · ${row!.name}`, method: "put", endpoint: (row?: Row) => `/api/admin/console/email-templates/${row!.key}`,
  intro: (row?: Row) => <>Placeholders you can use: {(row!.variables as string[]).map((name) => <code key={name} style={{ marginRight: 6 }}>{`{{${name}}}`}</code>)}</>,
  fields: [
    { name: "subject", label: "Subject", required: true, maxLength: 200 },
    { name: "body", label: "Message", type: "textarea", rows: 10, required: true, maxLength: 5000 },
  ],
  initial: (row?: Row) => ({ subject: row!.subject, body: row!.body }),
  preview: (values) => (
    <><div className="p-small p-muted" style={{ marginBottom: 6 }}>Preview with sample data</div>
      <div className="p-email-preview"><strong>{fill(String(values.subject ?? ""), { sample: SAMPLE })}</strong>
        <div style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>{fill(String(values.body ?? ""), { sample: SAMPLE })}</div></div></>
  ),
  success: "Template saved.",
};
const templateReset: FormSpec = {
  button: "Reset", title: (row?: Row) => `Reset · ${row!.name}`, method: "post", danger: true, submitLabel: "Reset to default",
  endpoint: (row?: Row) => `/api/admin/console/email-templates/${row!.key}/reset`, fields: [],
  intro: "Your changes are replaced by the built-in text.", show: (row) => row.customized, success: "Template reset to the default.",
};

const OPERATIONS = {
  pricing: {
    title: "Monthly / yearly pricing", description: "The price list for each plan, billed monthly or yearly.",
    endpoint: "/api/admin/console/prices", empty: "No prices yet. Add the monthly price of a plan, then its yearly price.",
    filters: [{ name: "interval", label: "Billed", options: [["", "Monthly and yearly"], ["MONTH", "Monthly"], ["YEAR", "Yearly"]] }],
    create: priceForm(false), rowActions: [priceForm(true)],
    note: "This list is for quotes and invoices. Partners are not charged automatically: each partner's plan is set in Plans & subscriptions.",
    columns: [
      { label: "Plan", cell: (row) => <strong>{label(row.plan)}</strong> },
      { label: "Billed", cell: (row) => (row.interval === "YEAR" ? "Yearly" : "Monthly") },
      { label: "Price", cell: (row) => <>{cents(row.amount_cents, row.currency)}{row.interval === "YEAR" && <div className="p-small p-muted">{cents(row.per_month_cents, row.currency)} / month</div>}</> },
      { label: "Yearly saving", cell: (row) => (row.yearly_saving === null ? text(null) : rate(row.yearly_saving)) },
      { label: "Included", cell: (row) => `${count(row.included_verifications)} verifications` },
      { label: "Extra verification", cell: (row) => cents(row.overage_cents, row.currency) },
      { label: "Status", cell: (row) => badge(row.status) },
      { label: "Updated", cell: (row) => <span title={row.updated_by ?? undefined}>{when(row.updated_at)}</span> },
    ],
  },
  incidents: {
    title: "Security incidents", description: "Security incidents from report to resolution. Internal to the platform team.",
    endpoint: "/api/admin/console/incidents", empty: "No incidents. Report one when something suspicious happens.",
    filters: [{ name: "view", label: "Show", initial: "OPEN", options: [["OPEN", "Open incidents"], ["RESOLVED", "Resolved"], ["ALL", "All incidents"]] }],
    create: incidentCreate, rowActions: [incidentUpdate],
    columns: [
      { label: "Incident", cell: (row) => <><strong>{row.title}</strong><div className="p-small p-muted" style={{ maxWidth: 380 }}>{row.description}</div></> },
      { label: "Severity", cell: (row) => badge(row.severity) },
      { label: "Status", cell: (row) => badge(row.status) },
      { label: "Partner", cell: partner },
      { label: "Opened", cell: (row) => <span title={row.opened_by ?? undefined}>{when(row.opened_at)}</span> },
      { label: "Resolution", cell: (row) => (row.resolution ? <span className="p-small">{row.resolution}</span> : text(null)) },
    ],
  },
  "partner-notifications": {
    title: "Partner notifications", description: "Notices shown at the top of partners' dashboards: to one partner or to all of them.",
    endpoint: "/api/admin/console/announcements", empty: "No notices showing. Send one with New notice.",
    filters: [{ name: "view", label: "Show", initial: "ACTIVE", options: [["ACTIVE", "Showing now"], ["ALL", "All notices"]] }],
    create: announce({}, "New notice", "New partner notice"), rowActions: [withdraw],
    columns: [
      { label: "Notice", cell: (row) => <><strong>{row.title}</strong><div className="p-small p-muted" style={{ maxWidth: 380, whiteSpace: "pre-wrap" }}>{row.body}</div></> },
      { label: "Sent to", cell: (row) => (row.partner ? partner(row) : <span className="p-tag">All partners</span>) },
      { label: "Type", cell: (row) => label(row.kind) },
      { label: "Importance", cell: (row) => badge(row.severity) },
      { label: "State", cell: (row) => badge(row.state) },
      { label: "Sent", cell: (row) => <span title={row.created_by ?? undefined}>{when(row.sent_at)}</span> },
      { label: "Until", cell: (row) => (row.withdrawn_at ? when(row.withdrawn_at) : row.expires_at ? when(row.expires_at) : <span className="p-faint">Withdrawn by hand</span>) },
    ],
  },
  alerts: {
    title: "System alerts", description: "What needs attention now, worked out from health, API errors, quotas, webhooks, sign-ins, incidents and the review queues.",
    endpoint: "/api/admin/console/alerts", empty: "All clear: nothing needs attention right now.",
    note: "Alerts are worked out each time this page loads; they clear by themselves when the cause is fixed.",
    columns: [
      { label: "Level", cell: (row) => badge(row.level) },
      { label: "Area", cell: (row) => row.area },
      { label: "Alert", cell: (row) => <><strong>{row.title}</strong>{row.detail && <div className="p-small p-muted">{row.detail}</div>}</> },
      { label: "Since", cell: (row) => when(row.since) },
      { label: "", cell: (row) => (row.link ? <Link className="p-btn small" to={row.link}>Open</Link> : null) },
    ],
  },
  outages: {
    title: "API outage alerts", description: "API health hour by hour. An hour is degraded at 2% server errors and an outage at 20%.",
    endpoint: "/api/admin/console/outages", empty: "No API traffic in this period.",
    filters: [
      { name: "hours", label: "Period", initial: "24", options: [["24", "Last 24 hours"], ["72", "Last 3 days"], ["168", "Last 7 days"], ["720", "Last 30 days"]] },
      { name: "view", label: "Show", initial: "ALL", options: [["ALL", "Every hour with traffic"], ["PROBLEMS", "Degraded and outage hours"]] },
    ],
    create: announce({ kind: "OUTAGE", severity: "CRITICAL", title: "API disruption", body: "Some API requests are failing. We are working on it and will post an update here." },
      "Notify partners", "Tell partners about an outage"),
    columns: [
      { label: "Hour (UTC)", cell: (row) => when(row.hour) },
      { label: "State", cell: (row) => badge(row.level) },
      { label: "Requests", cell: (row) => count(row.requests) },
      { label: "Server errors", cell: (row) => count(row.server_errors) },
      { label: "Error rate", cell: (row) => rate(row.error_rate) },
      { label: "Slow (≥ 5 s)", cell: (row) => count(row.slow) },
      { label: "Partners", cell: (row) => count(row.partners) },
    ],
  },
  "email-templates": {
    title: "Email templates", description: "The emails for partner decisions, suspensions, revoked keys and quota warnings.",
    endpoint: "/api/admin/console/email-templates", empty: "No templates.", rowActions: [templateEdit, templateReset],
    note: "No email provider is configured, so these emails are not sent yet. Partners see every decision in their portal today.",
    columns: [
      { label: "Email", cell: (row) => <><strong>{row.name}</strong><div>{code(row.key)}</div></> },
      { label: "Subject (sample)", cell: (row) => row.preview_subject },
      { label: "Status", cell: (row) => badge(row.status) },
      { label: "Updated", cell: (row) => (row.updated_at ? <span title={row.updated_by ?? undefined}>{when(row.updated_at)}</span> : text(null)) },
    ],
  },
} satisfies Record<string, ConsoleConfig>;

export const CONSOLE_PAGES = {
  ...OPERATIONS,
  // Partner management
  "partner-status": {
    title: "Suspend / activate", description: "Every suspension and reactivation, with the reason recorded. Suspend or reactivate from a partner's page.",
    endpoint: "/api/admin/console/partner-status", paged: true, empty: "No partner has been suspended.",
    columns: [
      { label: "When", cell: (row) => when(row.at) }, { label: "Partner", cell: partner },
      { label: "Action", cell: (row) => badge(row.action === "PARTNER_SUSPENDED" ? "SUSPENDED" : "ACTIVE") },
      { label: "Reason", cell: (row) => text(row.note) }, { label: "By", cell: (row) => text(row.by) },
      { label: "Status now", cell: (row) => badge(row.current_status) },
    ],
  },
  kyb: {
    title: "Business verification (KYB)", description: "The business details each partner registered with, and the review decision.",
    endpoint: "/api/admin/console/kyb", paged: true, empty: "No partners have registered yet.",
    note: "Company documents and beneficial owners are not collected yet: the review relies on these registration details.",
    columns: [
      { label: "Partner", cell: (row) => <>{partner(row)}<div className="p-small p-faint">{row.company_email}</div></> },
      { label: "Registration no.", cell: (row) => code(row.registration_number) },
      { label: "Country", cell: (row) => text(row.country) }, { label: "Business", cell: (row) => label(row.business_type) },
      { label: "Website", cell: (row) => (row.website ? <a href={row.website} target="_blank" rel="noreferrer noopener">{row.website}</a> : text(null)) },
      { label: "Review", cell: (row) => <>{badge(row.review_status)}<div className="p-small p-faint">{row.reviewed_by}</div></> },
      { label: "Missing", cell: (row) => chips(row.missing, "Complete") },
    ],
  },
  subscriptions: {
    title: "Plans & subscriptions", description: "Each partner's current plan and the prices on its subscription.",
    endpoint: "/api/admin/console/subscriptions", paged: true, empty: "No active partners yet.",
    columns: [
      { label: "Partner", cell: partner }, { label: "Plan", cell: (row) => label(row.plan) }, { label: "Status", cell: (row) => badge(row.status) },
      { label: "Monthly fee", cell: (row) => cents(row.monthly_fee_cents, row.currency) },
      { label: "Included", cell: (row) => count(row.included_verifications) },
      { label: "Per verification", cell: (row) => cents(row.price_per_verification_cents, row.currency) },
      { label: "Production", cell: (row) => badge(row.production_status) },
    ],
  },
  "partner-usage": {
    title: "Usage & quotas", description: "Each partner environment against its quota, closest to the limit first. Edit limits in Rate limits.",
    endpoint: "/api/admin/console/usage", paged: true, filters: [ENVIRONMENT], empty: "No quotas yet.", columns: usageColumns,
  },

  // Application management
  "app-list": {
    title: "Applications", description: "Every application partners have set up, in sandbox and production.",
    endpoint: "/api/admin/console/applications", paged: true, filters: [ENVIRONMENT], empty: "No partner has created an application yet.",
    columns: [
      { label: "Application", cell: (row) => <><strong>{row.name}</strong><div>{code(String(row.id).slice(0, 8))}</div></> },
      { label: "Partner", cell: partner }, { label: "Environment", cell: env }, { label: "Workflows", cell: (row) => chips(row.workflows) },
      { label: "Callback URLs", cell: (row) => count(row.return_urls) }, { label: "Credentials", cell: (row) => count(row.credentials) },
      { label: "Status", cell: (row) => badge(row.status) }, { label: "Created", cell: (row) => when(row.created_at) },
    ],
  },
  ownership: {
    title: "Ownership", description: "Which partner owns each application, its owners, and who created it.",
    endpoint: "/api/admin/console/applications", paged: true, filters: [ENVIRONMENT], empty: "No applications yet.",
    note: "An application belongs to the partner whose environment it lives in. Ownership moves with the partner's team: change owners from the partner's Team page.",
    columns: [
      { label: "Application", cell: (row) => <strong>{row.name}</strong> }, { label: "Partner", cell: partner }, { label: "Environment", cell: env },
      { label: "Partner owners", cell: (row) => chips(row.owners, "No owner") }, { label: "Created by", cell: (row) => text(row.created_by) },
      { label: "Created", cell: (row) => when(row.created_at) },
    ],
  },
  credentials: {
    title: "Credentials", description: "Application credentials in every environment. Revoke one at once if it leaks.",
    endpoint: "/api/admin/console/keys", paged: true, action: "revoke-key", empty: "No application credentials yet.",
    filters: [{ name: "kind", label: "Type", initial: "APPLICATION", options: [["APPLICATION", "Application credentials"], ["PORTAL", "API keys"], ["ALL", "All keys"]] }, ENVIRONMENT, KEY_STATUS],
    columns: keyColumns,
  },
  "app-permissions": {
    title: "Allowed API permissions", description: "What each partner environment may call: verification services enabled, and the scopes its active keys hold.",
    endpoint: "/api/admin/console/permissions", filters: [ENVIRONMENT], empty: "No partner environments yet.",
    note: "Change enabled services from a partner's page (quotas). Identity and erasure scopes in production need a partner owner or admin.",
    columns: [
      { label: "Partner", cell: partner }, { label: "Environment", cell: env },
      { label: "Services enabled", cell: (row) => chips(row.allowed_services, "None") },
      { label: "Scopes held", cell: (row) => chips((row.scopes as { scope: string; keys: number }[]).map((item) => `${item.scope} ×${item.keys}`), "No active keys") },
      { label: "Identity access", cell: (row) => count(row.identity_access) }, { label: "Erasure access", cell: (row) => count(row.erasure_access) },
    ],
  },

  // KYC management
  "kyc-documents": {
    title: "Document results", description: "Document check outcomes across every partner. Per-session document data stays inside the partner's environment.",
    endpoint: "/api/admin/console/kyc/documents", filters: [ENVIRONMENT, DAYS], empty: "No document checks in this period.",
    columns: [
      { label: "Check", cell: (row) => label(row.check) }, { label: "Total", cell: (row) => count(row.total) },
      { label: "Pass", cell: (row) => count(row.pass) }, { label: "Review", cell: (row) => count(row.review) },
      { label: "Fail", cell: (row) => count(row.fail) }, { label: "Other", cell: (row) => count(row.other) },
      { label: "Pass rate", cell: (row) => rate(row.pass_rate) },
    ],
  },
  "kyc-face": {
    title: "Face matching", description: "How face match scores are spread, against the thresholds in force.",
    endpoint: "/api/admin/console/kyc/face", filters: [ENVIRONMENT, DAYS], empty: "No face comparisons in this period.",
    columns: [
      { label: "Score", cell: (row) => code(row.range) }, { label: "Comparisons", cell: (row) => count(row.count) },
      { label: "Falls in", cell: (row) => badge(row.band) },
    ],
  },
  "kyc-liveness": {
    title: "Liveness", description: "Liveness results by method, and spoof attempts detected.",
    endpoint: "/api/admin/console/kyc/liveness", filters: [ENVIRONMENT, DAYS], empty: "No liveness checks in this period.",
    columns: [
      { label: "Method", cell: (row) => label(row.method) }, { label: "Result", cell: (row) => badge(row.result) },
      { label: "Checks", cell: (row) => count(row.count) }, { label: "Spoof attempts", cell: (row) => count(row.attacks) },
    ],
  },
  "kyc-ocr": {
    title: "OCR results", description: "How confidently each field is read. Values are encrypted and never shown here.",
    endpoint: "/api/admin/console/kyc/ocr", filters: [ENVIRONMENT, DAYS], empty: "No fields read in this period.",
    columns: [
      { label: "Field", cell: (row) => code(row.field) }, { label: "Read", cell: (row) => count(row.count) },
      { label: "Average confidence", cell: (row) => rate(row.average_confidence) },
      { label: "Low confidence", cell: (row) => count(row.low_confidence) }, { label: "Share low", cell: (row) => rate(row.low_ratio) },
    ],
  },
  "kyc-failures": {
    title: "Failure reasons", description: "Why verifications were rejected or sent to review, and the fraud signals raised, by volume.",
    endpoint: "/api/admin/console/kyc/failures", filters: [ENVIRONMENT, DAYS], empty: "No failed verifications in this period.",
    columns: [
      { label: "Reason", cell: (row) => code(row.code) }, { label: "Source", cell: (row) => label(row.source) },
      { label: "Severity", cell: (row) => (row.severity ? badge(row.severity) : text(null)) },
      { label: "Count", cell: (row) => count(row.count) }, { label: "Share of failures", cell: (row) => rate(row.share) },
    ],
  },
  "kyc-rules": {
    title: "Rules & thresholds", description: "The decision rules and score thresholds in force.",
    endpoint: "/api/admin/console/config/rules", empty: "No settings.", note: configNote, columns: settingColumns,
  },

  // API & developers
  "api-keys": {
    title: "API keys", description: "Every partner key and credential. Secrets are never stored: only the prefix is shown.",
    endpoint: "/api/admin/console/keys", paged: true, action: "revoke-key", empty: "No keys yet.",
    filters: [{ name: "kind", label: "Type", initial: "ALL", options: [["ALL", "All keys"], ["PORTAL", "API keys"], ["APPLICATION", "Application credentials"]] }, ENVIRONMENT, KEY_STATUS],
    columns: keyColumns,
  },
  scopes: {
    title: "Permissions & scopes", description: "The scopes the API offers, and how many active keys hold each.",
    endpoint: "/api/admin/console/scopes", empty: "No scopes.",
    columns: [
      { label: "Scope", cell: (row) => code(row.scope) }, { label: "What it allows", cell: (row) => <span className="p-small">{row.description}</span> },
      { label: "Partners can grant", cell: (row) => (row.partner_grantable ? "Yes" : "No") }, { label: "Active keys", cell: (row) => count(row.active_keys) },
    ],
  },
  "rate-limits": {
    title: "Rate limits", description: "Per-minute, daily and monthly limits of each partner environment.",
    endpoint: "/api/admin/console/rate-limits", filters: [ENVIRONMENT], action: "edit-limits", empty: "No partner environments yet.",
    columns: [
      { label: "Partner", cell: partner }, { label: "Environment", cell: env },
      { label: "Per minute", cell: (row) => count(row.requests_per_minute) }, { label: "Per day", cell: (row) => count(row.daily_limit) },
      { label: "Per month", cell: (row) => count(row.monthly_quota) },
      { label: "", cell: (row) => (row.custom ? <span className="p-badge accent">Custom</span> : <span className="p-faint">Default</span>) },
    ],
  },
  "api-versions": {
    title: "API versions", description: "API versions partners call, from the last 30 days of requests.",
    endpoint: "/api/admin/console/api-versions", empty: "No requests yet.",
    columns: [
      { label: "Version", cell: (row) => code(row.version) }, { label: "Status", cell: (row) => badge(row.status) },
      { label: "Requests", cell: (row) => count(row.requests) }, { label: "Partners", cell: (row) => count(row.partners) },
      { label: "Last called", cell: (row) => when(row.last_seen) },
    ],
  },
  "api-usage": {
    title: "Usage monitoring", description: "Daily request volume, error rate and response time across every partner.",
    endpoint: "/api/admin/console/api-usage", empty: "No API requests in this period.",
    filters: [ENVIRONMENT, { name: "days", label: "Period", initial: "14", options: [["7", "Last 7 days"], ["14", "Last 14 days"], ["30", "Last 30 days"], ["90", "Last 90 days"]] }],
    columns: [
      { label: "Day", cell: (row) => text(row.day) }, { label: "Requests", cell: (row) => count(row.requests) },
      { label: "Errors", cell: (row) => count(row.errors) }, { label: "Error rate", cell: (row) => rate(row.error_rate) },
      { label: "Server errors", cell: (row) => count(row.server_errors) },
      { label: "Average", cell: (row) => `${row.average_ms} ms` }, { label: "Slowest", cell: (row) => `${row.slowest_ms} ms` },
    ],
  },
  webhooks: {
    title: "Webhooks", description: "Partner webhook endpoints and their delivery health over the last 7 days.",
    endpoint: "/api/admin/console/webhooks", paged: true, empty: "No webhook endpoints.",
    filters: [ENVIRONMENT, { name: "failing_only", label: "Show", options: [["", "All endpoints"], ["true", "Failing only"]] }],
    columns: [
      { label: "Endpoint", cell: (row) => <><strong>{row.name || "Webhook"}</strong><div className="p-small p-faint">{row.url}</div></> },
      { label: "Partner", cell: partner }, { label: "Environment", cell: env }, { label: "Status", cell: (row) => badge(row.status) },
      { label: "Failing in a row", cell: (row) => count(row.consecutive_failures) },
      { label: "Delivered (7 d)", cell: (row) => count(row.delivered_7d) }, { label: "Failed (7 d)", cell: (row) => count(row.failed_7d) },
      { label: "Waiting", cell: (row) => count(row.pending) },
    ],
  },
  logs: {
    title: "Logs & errors", description: "API requests from every partner, newest first. Request and response bodies are never stored.",
    endpoint: "/api/admin/console/logs", paged: true, search: "Request ID, endpoint or error code", empty: "No requests match.",
    filters: [{ name: "outcome", label: "Outcome", initial: "ALL", options: [["ALL", "All requests"], ["ERRORS", "Errors"], ["CLIENT_ERRORS", "Client errors (4xx)"], ["SERVER_ERRORS", "Server errors (5xx)"]] }, ENVIRONMENT],
    columns: [
      { label: "When", cell: (row) => when(row.at) }, { label: "Partner", cell: partner }, { label: "Environment", cell: env },
      { label: "Request", cell: (row) => <>{code(`${row.method} ${row.endpoint}`)}<div className="p-small p-faint">{row.request_id}</div></> },
      { label: "Status", cell: (row) => <span className={`p-badge ${row.status_code >= 500 ? "danger" : row.status_code >= 400 ? "warning" : "success"}`}>{row.status_code}</span> },
      { label: "Error", cell: (row) => code(row.error_code) }, { label: "Time", cell: (row) => `${row.response_time_ms} ms` },
      { label: "Key", cell: (row) => code(row.key) },
    ],
  },

  // Billing
  "billing-plans": {
    title: "Subscription plans", description: "The plans partners are on, with the prices recorded on their subscriptions.",
    endpoint: "/api/admin/console/plans", empty: "No plans in use.",
    note: "Plan prices are set on each partner's subscription. A shared price list is not set up yet.",
    columns: [
      { label: "Plan", cell: (row) => <strong>{label(row.plan)}</strong> }, { label: "Partners", cell: (row) => count(row.partners) },
      { label: "Active", cell: (row) => count(row.active) },
      { label: "Monthly fees", cell: (row) => chips((row.monthly_fee_cents as number[]).map((value) => String(cents(value, row.currency))), "Not set") },
      { label: "Per verification", cell: (row) => chips((row.price_per_verification_cents as number[]).map((value) => String(cents(value, row.currency))), "Not set") },
    ],
  },
  invoices: {
    title: "Invoices", description: "Invoices issued to partners.", endpoint: "/api/admin/console/invoices", paged: true,
    empty: "No invoices have been issued yet.", columns: invoiceColumns,
  },
  payments: {
    title: "Payment history", description: "Invoices partners have paid.", endpoint: "/api/admin/console/invoices?view=PAID", paged: true,
    empty: "No payments recorded yet.",
    columns: [...invoiceColumns, { label: "Payment reference", cell: (row) => code(row.payment_reference) }],
  },
  "billable-usage": {
    title: "Usage-based billing", description: "Finished production verifications per partner this month, against each subscription.",
    endpoint: "/api/admin/console/billable-usage", empty: "No partner is in production yet.",
    note: "Sandbox use is free and never billed. The estimate is the monthly fee plus verifications beyond those included.",
    columns: [
      { label: "Partner", cell: partner }, { label: "Plan", cell: (row) => label(row.plan) },
      { label: "Sessions", cell: (row) => count(row.sessions) }, { label: "Billable", cell: (row) => count(row.billable) },
      { label: "Included", cell: (row) => count(row.included) }, { label: "Beyond included", cell: (row) => count(row.overage) },
      { label: "Estimate", cell: (row) => (row.estimate_cents === null ? <span className="p-faint">No price set</span> : cents(row.estimate_cents, row.currency)) },
    ],
  },
  outstanding: {
    title: "Outstanding payments", description: "Issued invoices not yet paid.", endpoint: "/api/admin/console/invoices?view=OUTSTANDING", paged: true,
    empty: "Nothing is outstanding.",
    columns: [...invoiceColumns.filter((column) => column.label !== "Paid"), { label: "Overdue", cell: (row) => (row.overdue_days ? `${row.overdue_days} days` : "Not yet") }],
  },
  "sandbox-limits": {
    title: "Free sandbox limits", description: "The free sandbox allowance every new partner gets, and partners with their own limits.",
    endpoint: "/api/admin/console/sandbox-limits", action: "edit-limits", empty: "No sandbox environments yet.",
    note: "The defaults come from the deployment configuration and apply to new partners. Edit a partner's own limits here.",
    columns: [...usageColumns.filter((column) => column.label !== "Environment" && column.label !== "State"),
      { label: "", cell: (row) => (row.custom ? <span className="p-badge accent">Custom</span> : <span className="p-faint">Default</span>) }],
  },

  // Security & compliance
  "admin-audit": {
    title: "Admin audit log", description: "Every superadmin action across the platform, newest first.",
    endpoint: "/api/admin/console/audit", paged: true, search: "Action, for example SUSPENDED", empty: "No admin actions match.", columns: auditColumns,
  },
  logins: {
    title: "Login history", description: "Superadmin and partner sign-ins.", endpoint: "/api/admin/console/logins", paged: true,
    filters: [{ name: "who", label: "Who", initial: "ALL", options: [["ALL", "Everyone"], ["ADMINS", "Superadmins"], ["PARTNERS", "Partner users"]] }],
    empty: "No sign-ins recorded.", columns: auditColumns,
  },
  "failed-logins": {
    title: "Failed logins", description: "Failed sign-in attempts and accounts locked after repeated failures. Passwords and typed emails are never recorded.",
    endpoint: "/api/admin/console/failed-logins", paged: true, empty: "No failed sign-ins recorded.", columns: auditColumns,
  },
  rbac: {
    title: "Access control", description: "Roles and what each may do (RBAC), with how many people hold each role.",
    endpoint: "/api/admin/console/rbac", empty: "No roles.",
    note: "Partner owners and admins assign roles to their team. Superadmins are created with scripts/manage_partners.py.",
    columns: [
      { label: "Role", cell: (row) => <><strong>{row.name}</strong><div className="p-small p-faint">{row.description}</div></> },
      { label: "People", cell: (row) => count(row.members) }, { label: "Permissions", cell: (row) => chips(row.permissions) },
    ],
  },
  "ip-allowlists": {
    title: "IP allowlists", description: "Company-wide allow-lists, and how many active keys are limited to particular networks.",
    endpoint: "/api/admin/console/ip-allowlists", empty: "No active partners.",
    columns: [
      { label: "Partner", cell: partner }, { label: "Company allow-list", cell: (row) => chips(row.company_allowlist, "Any network") },
      { label: "Keys limited", cell: (row) => count(row.restricted_keys) }, { label: "Keys open", cell: (row) => count(row.open_keys) },
      { label: "Two-factor required", cell: (row) => (row.two_factor_required ? "Yes" : "No") },
    ],
  },
  rotation: {
    title: "Credential rotation", description: "Active keys due for rotation: older than 90 days, expiring within 30 days, or never used.",
    endpoint: "/api/admin/console/rotation", action: "revoke-key", empty: "No key needs rotating.",
    columns: [...keyColumns.filter((column) => column.label !== "Scopes" && column.label !== "Status"),
      { label: "Age", cell: (row) => `${row.age_days} days` }, { label: "Why", cell: (row) => chips((row.reasons as string[]).map((value) => value.replace(/_/g, " ").toLowerCase())) }],
  },
  retention: {
    title: "Data retention", description: "How long data is kept before it is deleted.", endpoint: "/api/admin/console/config/retention",
    empty: "No settings.", note: configNote, columns: settingColumns,
  },

  // Notifications & system
  "quota-warnings": {
    title: "Quota warnings", description: "Partner environments over 80% of their daily or monthly quota.",
    endpoint: "/api/admin/console/usage?warnings_only=true", paged: true, filters: [ENVIRONMENT], empty: "No partner is close to a quota.",
    columns: usageColumns,
  },
  health: {
    title: "System health", description: "Status of the API's dependencies right now.", endpoint: "/api/admin/console/health", empty: "No dependencies.",
    columns: [
      { label: "Dependency", cell: (row) => code(row.name) }, { label: "Status", cell: (row) => badge(row.status) },
      { label: "Needed to serve", cell: (row) => (row.critical ? "Yes" : "No") }, { label: "Detail", cell: (row) => label(row.reason) },
    ],
  },
  jobs: {
    title: "Background jobs", description: "The webhook delivery queue per partner environment.", endpoint: "/api/admin/console/jobs",
    empty: "Nothing queued: no webhook deliveries yet.",
    columns: [
      { label: "Partner", cell: partner }, { label: "Environment", cell: env }, { label: "Waiting", cell: (row) => count(row.pending) },
      { label: "Oldest waiting", cell: (row) => (row.oldest_pending_minutes === null ? text(null) : `${row.oldest_pending_minutes} min`) },
      { label: "Delivered", cell: (row) => count(row.delivered) }, { label: "Gave up", cell: (row) => count(row.failed) },
    ],
  },

  // Platform settings
  admins: {
    title: "Admin users & roles", description: "Superadmins of this console.", endpoint: "/api/admin/console/admins", empty: "No superadmins.",
    note: "Superadmins are added and disabled with scripts/manage_partners.py on the server.",
    columns: [
      { label: "Superadmin", cell: (row) => <><strong>{row.full_name}</strong>{row.you && <span className="p-badge accent" style={{ marginLeft: 6 }}>You</span>}<div className="p-small p-faint">{row.email}</div></> },
      { label: "Status", cell: (row) => badge(row.locked ? "LOCKED" : row.status) },
      { label: "Two-factor", cell: (row) => (row.two_factor_enabled ? "On" : <span className="p-badge warning">Off</span>) },
      { label: "Last sign-in", cell: (row) => when(row.last_login_at) }, { label: "Added", cell: (row) => when(row.created_at) },
    ],
  },
  "config-kyc": { title: "KYC configuration", description: "Verification steps, attempts and time limits.", endpoint: "/api/admin/console/config/kyc", empty: "No settings.", note: configNote, columns: settingColumns },
  "config-countries": {
    title: "Supported countries", description: "Where people can be verified from.", endpoint: "/api/admin/console/config/countries", empty: "No countries.",
    columns: [{ label: "Country", cell: (row) => <strong>{row.name}</strong> }, { label: "Support", cell: (row) => text(row.value) }, { label: "Details", cell: (row) => <span className="p-small">{row.description}</span> }],
  },
  "config-documents": {
    title: "Supported documents", description: "Document types accepted, and whether they are read or only photographed.",
    endpoint: "/api/admin/console/config/documents", empty: "No document types.",
    columns: [{ label: "Document", cell: (row) => label(row.name) }, { label: "Processing", cell: (row) => text(row.value) }, { label: "Details", cell: (row) => <span className="p-small">{row.description}</span> }],
  },
  "config-ocr": { title: "OCR configuration", description: "How documents are read.", endpoint: "/api/admin/console/config/ocr", empty: "No settings.", note: configNote, columns: settingColumns },
  "config-face": { title: "Face matching configuration", description: "Face match model and thresholds.", endpoint: "/api/admin/console/config/face", empty: "No settings.", note: configNote, columns: settingColumns },
  "config-api": { title: "Global API configuration", description: "Platform-wide API limits and defaults.", endpoint: "/api/admin/console/config/api", empty: "No settings.", note: configNote, columns: settingColumns },
} satisfies Record<string, ConsoleConfig>;

export type ConsolePage = keyof typeof CONSOLE_PAGES;
