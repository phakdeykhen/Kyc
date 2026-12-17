import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { EnvBadge, StatusBadge } from "../components/ui";
import { dateTime, humanize, money, number, relative } from "../format";
import type { Environment } from "../types";

// Console rows are plain JSON from /api/admin/console; each page's columns know their own shape.
 
export type Row = Record<string, any>;
export interface Tile { label: string; value: string | number | null; hint?: string | null; tone?: string | null }
export interface ConsoleResponse { items: Row[]; total: number; page: number; pages: number; page_size: number; summary?: Tile[]; window_days?: number }

export interface Column { label: string; cell: (row: Row) => ReactNode; width?: number }
export interface Filter { name: string; label: string; options: [string, string][]; initial?: string }
export interface ConsoleConfig {
  title: string;
  description: string;
  endpoint: string;
  columns: Column[];
  filters?: Filter[];
  search?: string;
  /** The endpoint pages its results (page / page_size). */
  paged?: boolean;
  empty: string;
  note?: ReactNode;
  action?: "revoke-key" | "edit-limits";
  /** A button above the table that opens a form, e.g. "New incident". */
  create?: FormSpec;
  /** Buttons on each row, e.g. "Edit" or "Withdraw". */
  rowActions?: FormSpec[];
}

export interface FormField {
  name: string;
  label: string;
  type?: "text" | "textarea" | "number" | "money" | "select" | "checkbox" | "partner";
  options?: [string, string][];
  required?: boolean;
  hint?: string;
  min?: number;
  max?: number;
  maxLength?: number;
  rows?: number;
  placeholder?: string;
  /** Hide the field unless this returns true for the current values. */
  when?: (values: Row) => boolean;
}

export interface FormSpec {
  button: string;
  title: string | ((row?: Row) => string);
  method: "post" | "put";
  endpoint: string | ((row?: Row) => string);
  fields: FormField[];
  /** Values the form opens with (row actions get the row). */
  initial?: (row?: Row) => Row;
  submitLabel?: string;
  /** A warning or explanation shown above the fields. */
  intro?: ReactNode | ((row?: Row) => ReactNode);
  danger?: boolean;
  show?: (row: Row) => boolean;
  success: string | ((values: Row, row?: Row) => string);
  /** Live preview under the fields (e.g. an email rendered with sample data). */
  preview?: (values: Row, row?: Row) => ReactNode;
}

// --- cells ---
export const text = (value: unknown): ReactNode => (value === null || value === undefined || value === "" ? <span className="p-faint">—</span> : String(value));
export const partner = (row: Row): ReactNode => row.partner
  ? <Link to={`/admin/partners/${row.partner.id}`}>{row.partner.company_name}</Link> : <span className="p-faint">Platform</span>;
export const env = (row: Row): ReactNode => (row.environment ? <EnvBadge environment={row.environment as Environment} /> : text(null));
export const badge = (value: unknown): ReactNode => <StatusBadge status={value ? String(value) : null} />;
export const when = (value: unknown): ReactNode => (value ? <span title={dateTime(String(value))}>{relative(String(value))}</span> : text(null));
export const count = (value: unknown): ReactNode => (typeof value === "number" ? number(value) : text(value));
export const rate = (value: unknown): ReactNode => (typeof value === "number" ? `${(value * 100).toFixed(1)}%` : text(null));
export const code = (value: unknown): ReactNode => (value ? <code className="p-small">{String(value)}</code> : text(null));
export const label = (value: unknown): ReactNode => (value ? humanize(String(value)) : text(null));
export const chips = (values: unknown, empty = "—"): ReactNode => {
  const list = Array.isArray(values) ? values.map(String) : [];
  if (!list.length) return <span className="p-faint">{empty}</span>;
  return <span className="p-tags">{list.map((value) => <span key={value} className="p-tag">{value}</span>)}</span>;
};
export const cents = (value: unknown, currency?: string | null): ReactNode =>
  (typeof value === "number" ? money(value, currency || "USD") : text(null));
export const meter = (used: number, limit: number | null, ratio: number | null): ReactNode => (
  <div className="p-meter-cell">
    <span>{number(used)} / {limit === null ? "∞" : number(limit)}</span>
    {ratio !== null && <span className="p-meter"><span style={{ width: `${Math.min(ratio, 1) * 100}%` }} className={ratio >= 1 ? "danger" : ratio >= 0.8 ? "warning" : ""} /></span>}
  </div>
);
export const details = (value: unknown): ReactNode => {
  const entries = value && typeof value === "object" ? Object.entries(value as Record<string, unknown>).filter(([, item]) => item !== null && item !== "") : [];
  if (!entries.length) return text(null);
  return <span className="p-small p-muted">{entries.map(([key, item]) => `${humanize(key)}: ${Array.isArray(item) ? item.join(", ") : String(item)}`).join(" · ")}</span>;
};

