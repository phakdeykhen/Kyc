import { useMemo, useState } from "react";
import { BookOpen, Search } from "lucide-react";
import { get } from "../api";
import { useAsync } from "../useAsync";
import CodeBlock from "../components/CodeBlock";
import { LANGUAGE_LABELS } from "../format";
import { Alert, Empty, ErrorAlert, Loading, PageHead } from "../components/ui";

interface FieldDoc { name: string; type: string; required: boolean; description: string; enum: string[] | null }
interface Parameter { name: string; in: string; required: boolean; description: string; schema: { type?: string; enum?: string[] } }
interface Endpoint {
  id: string; group: string; method: string; path: string; summary: string; description: string; scopes: string[]; client_token: boolean;
  parameters: Parameter[]; request_body: { content_type: string; fields: FieldDoc[] } | null;
  responses: { status: string; description: string; fields: FieldDoc[] }[]; samples: Record<string, string>;
}
interface Documentation {
  base_url: string; api_version: string; languages: string[];
  authentication: { headers: { name: string; description: string }[] };
  groups: string[]; endpoints: Endpoint[];
  guides: { id: string; title: string; body: string[] }[];
  errors: { status: number; meaning: string; detail: string }[];
  webhooks: { signature_header: string; tolerance_seconds: number; headers: string[]; format: string; retry_schedule_seconds: number[];
              events: { type: string; description: string }[]; rules: string[]; verify_samples: Record<string, string> };
  scopes: { scope: string }[];
}

const LANGUAGE_KEY = "kyc-portal-docs-language";
const slug = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const duration = (seconds: number) => seconds < 3600 ? `${Math.round(seconds / 60)} min` : `${Math.round(seconds / 3600)} h`;

function FieldTable({ rows }: { rows: FieldDoc[] }) {
  if (!rows.length) return null;
  return (
    <div className="p-table-wrap" style={{ border: "1px solid var(--p-border)", borderRadius: 8 }}>
      <table className="p-table">
        <thead><tr><th>Field</th><th>Type</th><th>Description</th></tr></thead>
        <tbody>{rows.map((row) => (
          <tr key={row.name}>
            <td><code>{row.name}</code>{row.required && <span className="p-badge danger" style={{ marginLeft: 6 }}>required</span>}</td>
            <td className="p-small">{row.type}{row.enum && <div className="p-muted">{row.enum.join(" | ")}</div>}</td>
            <td className="p-small">{row.description || "—"}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function EndpointSection({ endpoint, language }: { endpoint: Endpoint; language: string }) {
  const params = endpoint.parameters.filter((item) => item.in !== "header" || !["x-api-key", "x-organization-id", "authorization"].includes(item.name.toLowerCase()));
  return (
    <section id={endpoint.id} className="p-card p-card-pad p-stack">
      <div className="p-row" style={{ flexWrap: "wrap" }}>
        <span className={`p-method ${endpoint.method}`}>{endpoint.method}</span>
        <code style={{ fontSize: 14 }}>{endpoint.path}</code>
      </div>
      {endpoint.summary && <h3 style={{ margin: 0 }}>{endpoint.summary}</h3>}
      {endpoint.description && <p className="p-muted" style={{ margin: 0, whiteSpace: "pre-line" }}>{endpoint.description}</p>}
      <div className="p-row p-small" style={{ flexWrap: "wrap", gap: 6 }}>
        <span className="p-muted">Requires</span>
        {endpoint.scopes.map((scope) => <span key={scope} className="p-badge">{scope === "any" ? "any API key" : scope}</span>)}
        {endpoint.client_token && <span className="p-badge accent">or the session client token</span>}
      </div>
      {params.length > 0 && <>
        <strong className="p-small">Parameters</strong>
        <FieldTable rows={params.map((item) => ({ name: `${item.name} (${item.in})`, type: item.schema.type ?? "string", required: item.required, description: item.description, enum: item.schema.enum ?? null }))} />
      </>}
      {endpoint.request_body && <>
        <strong className="p-small">Request body <span className="p-muted">({endpoint.request_body.content_type})</span></strong>
        <FieldTable rows={endpoint.request_body.fields} />
      </>}
      <CodeBlock code={endpoint.samples[language] ?? endpoint.samples.curl} language={language} />
      <strong className="p-small">Responses</strong>
      <div className="p-stack" style={{ gap: 6 }}>
        {endpoint.responses.map((response) => (
          <div key={response.status} className="p-small">
            <span className={`p-badge ${response.status.startsWith("2") ? "success" : "warning"}`}>{response.status}</span> {response.description}
            {response.fields.length > 0 && <div style={{ marginTop: 6 }}><FieldTable rows={response.fields} /></div>}
          </div>
        ))}
      </div>
    </section>
  );
}

export default function DocsPage() {
  const { data, error, loading, reload } = useAsync((signal) => get<Documentation>("/api/partner/documentation", undefined, signal), []);
  const [query, setQuery] = useState("");
  const [language, setLanguage] = useState(() => localStorage.getItem(LANGUAGE_KEY) ?? "curl");
  const choose = (value: string) => { setLanguage(value); localStorage.setItem(LANGUAGE_KEY, value); };
  const endpoints = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!data) return [];
    if (!needle) return data.endpoints;
    return data.endpoints.filter((item) => `${item.method} ${item.path} ${item.summary} ${item.description} ${item.group}`.toLowerCase().includes(needle));
  }, [data, query]);
  const guides = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!data) return [];
    return needle ? data.guides.filter((item) => `${item.title} ${item.body.join(" ")}`.toLowerCase().includes(needle)) : data.guides;
  }, [data, query]);

  if (loading && !data) return <Loading rows={8} />;
  if (error || !data) return <ErrorAlert error={error || "Documentation is unavailable."} onRetry={reload} />;
  const groups = data.groups.filter((group) => endpoints.some((item) => item.group === group));
  const webhookVisible = !query || "webhook signature hmac replay retry".includes(query.trim().toLowerCase()) || data.webhooks.events.some((item) => item.type.includes(query.trim().toLowerCase()));

  return (
    <div className="p-stack" style={{ gap: 20 }}>
      <PageHead title="Developer documentation" description={<>API {data.api_version} at <code>{data.base_url}</code>. Generated from the running service: every endpoint listed here is implemented.</>} />
      <div className="p-row" style={{ flexWrap: "wrap", justifyContent: "space-between" }}>
        <div className="p-row" style={{ position: "relative", flex: "1 1 260px", maxWidth: 420 }}>
          <Search size={15} style={{ position: "absolute", left: 10, color: "var(--p-muted)" }} />
          <input className="p-input" style={{ paddingLeft: 32 }} placeholder="Search endpoints and guides" value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search documentation" />
        </div>
        <div className="p-segment" role="tablist" aria-label="Code language">
          {data.languages.map((item) => <button key={item} className={item === language ? "active" : ""} onClick={() => choose(item)}>{LANGUAGE_LABELS[item] ?? item}</button>)}
        </div>
      </div>
      <div className="p-docs">
        <nav className="p-docs-nav p-card p-card-pad" aria-label="Documentation sections">
          <div className="p-nav-label">Guides</div>
          {guides.map((item) => <a key={item.id} href={`#guide-${item.id}`}>{item.title}</a>)}
          <a href="#errors">Errors</a>
          {webhookVisible && <a href="#webhooks">Webhooks</a>}
          {groups.map((group) => (
            <div key={group}>
              <div className="p-nav-label" style={{ marginTop: 10 }}>{group}</div>
              {endpoints.filter((item) => item.group === group).map((item) => (
                <a key={item.id} href={`#${item.id}`}><span className={`p-method ${item.method}`} style={{ minWidth: 40, fontSize: 9 }}>{item.method}</span> {item.path.replace("/v1", "")}</a>
              ))}
            </div>
          ))}
        </nav>
        <div className="p-stack" style={{ gap: 16, minWidth: 0 }}>
          {!endpoints.length && !guides.length && <Empty title="Nothing matches" icon={<BookOpen size={32} />}>Try another word, such as “selfie” or “webhook”.</Empty>}
          {guides.map((guide) => (
            <section key={guide.id} id={`guide-${guide.id}`} className="p-card p-card-pad">
              <h2 style={{ marginTop: 0 }}>{guide.title}</h2>
              <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.7 }}>{guide.body.map((line) => <li key={line}>{line}</li>)}</ul>
              {guide.id === "authentication" && (
                <div className="p-stack" style={{ marginTop: 12 }}>
                  {data.authentication.headers.map((header) => <div key={header.name} className="p-small"><code>{header.name}</code> — {header.description}</div>)}
                </div>
              )}
            </section>
          ))}
          <section id="errors" className="p-card">
            <div className="p-card-head"><div><h2>Errors</h2><p>Errors return JSON with a <code>detail</code> message; some add a <code>reason_code</code>.</p></div></div>
            <div className="p-table-wrap"><table className="p-table">
              <thead><tr><th>Status</th><th>Meaning</th><th>When</th></tr></thead>
              <tbody>{data.errors.map((item) => <tr key={item.status}><td><code>{item.status}</code></td><td>{item.meaning}</td><td className="p-small">{item.detail}</td></tr>)}</tbody>
            </table></div>
          </section>
          {webhookVisible && (
            <section id="webhooks" className="p-card p-card-pad p-stack">
              <h2 style={{ margin: 0 }}>Webhooks</h2>
              <p className="p-muted" style={{ margin: 0 }}>Every delivery is signed: <code>{data.webhooks.format}</code></p>
              <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.7 }}>{data.webhooks.rules.map((rule) => <li key={rule}>{rule}</li>)}</ul>
              <p className="p-small p-muted" style={{ margin: 0 }}>
                Headers: {data.webhooks.headers.map((header) => <code key={header} style={{ marginRight: 6 }}>{header}</code>)}<br />
                Failed deliveries are retried after {data.webhooks.retry_schedule_seconds.map(duration).join(", ")}.
              </p>
              <div className="p-table-wrap" style={{ border: "1px solid var(--p-border)", borderRadius: 8 }}><table className="p-table">
                <thead><tr><th>Event</th><th>Sent when</th></tr></thead>
                <tbody>{data.webhooks.events.map((event) => <tr key={event.type}><td><code>{event.type}</code></td><td className="p-small">{event.description}</td></tr>)}</tbody>
              </table></div>
              {data.webhooks.verify_samples[language === "javascript" ? "node" : language]
                ? <CodeBlock code={data.webhooks.verify_samples[language === "javascript" ? "node" : language]} language={language === "javascript" ? "node" : language} title="Verify a signature" />
                : <Alert tone="info">Signature verification samples are available in Node.js, Python and PHP.</Alert>}
            </section>
          )}
          {groups.map((group) => (
            <div key={group} className="p-stack" style={{ gap: 12 }}>
              <h2 id={`group-${slug(group)}`} style={{ margin: "8px 0 0" }}>{group}</h2>
              {endpoints.filter((item) => item.group === group).map((item) => <EndpointSection key={item.id} endpoint={item} language={language} />)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
