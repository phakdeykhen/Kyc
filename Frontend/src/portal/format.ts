export function dateTime(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function dateOnly(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleDateString(undefined, { dateStyle: "medium" });
}

export function relative(value: string | null | undefined): string {
  if (!value) return "never";
  const seconds = Math.round((Date.now() - new Date(value).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}

export const number = (value: number | null | undefined) => (value ?? 0).toLocaleString();
export const percent = (value: number | null | undefined) => (value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`);
export const money = (cents: number, currency = "USD") =>
  (cents / 100).toLocaleString(undefined, { style: "currency", currency });
export const humanize = (value: string) => value.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());

export const LANGUAGE_LABELS: Record<string, string> = {
  curl: "cURL", javascript: "JavaScript", node: "Node.js", python: "Python", php: "PHP / Laravel",
};

const SERVICE_LABELS: Record<string, string> = {
  OCR: "OCR", MRZ: "MRZ", NFC: "NFC chip", FACE_MATCH: "Face match", LIVENESS: "Liveness", DOCUMENT: "Documents",
  DECISION: "Decision", SESSION: "Sessions", RESULTS: "Results", WEBHOOKS: "Webhooks", OTHER: "Reference data",
};
export const serviceLabel = (value: string) => SERVICE_LABELS[value] ?? humanize(value);
