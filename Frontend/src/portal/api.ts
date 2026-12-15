// Partner portal and superadmin API client. The session lives in an HttpOnly cookie the browser
// sends automatically (same origin), so no secret is held in JavaScript. Every request carries
// X-Portal-Request, which the server requires on mutations as CSRF protection.
import { ApiError } from "@/api/http";

export { ApiError };

const API_BASE = (import.meta.env.VITE_KYC_API_BASE as string | undefined) ?? "";
const TIMEOUT_MS = 90000;

type Query = Record<string, string | number | boolean | undefined | null>;

interface Options {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  query?: Query;
  json?: unknown;
  form?: FormData;
  signal?: AbortSignal;
}

function message(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { loc?: unknown[]; msg?: string };
    const field = (first.loc ?? []).filter((part) => part !== "body").join(".");
    const text = (first.msg ?? "Some values are not valid.").replace(/^Value error, /, "");
    return field ? `${field}: ${text}` : text;
  }
  if (status === 401) return "Your session has ended. Sign in again.";
  if (status === 403) return "You do not have permission to do this.";
  if (status === 429) return "Too many requests. Wait a moment and try again.";
  if (status >= 500) return "The service is temporarily unavailable. Try again shortly.";
  return `Request failed (${status}).`;
}

export async function portalFetch<T>(path: string, options: Options = {}): Promise<T> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const url = `${API_BASE}${path}${params.toString() ? `?${params}` : ""}`;
  const headers: Record<string, string> = { "X-Portal-Request": "1" };
  let body: FormData | string | undefined;
  if (options.form) body = options.form;
  else if (options.json !== undefined) {
    body = JSON.stringify(options.json);
    headers["Content-Type"] = "application/json";
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  options.signal?.addEventListener("abort", () => controller.abort(), { once: true });
  try {
    const response = await fetch(url, { method: options.method ?? "GET", headers, body, credentials: "same-origin", signal: controller.signal });
    const type = response.headers.get("content-type") ?? "";
    const data = type.includes("application/json") ? await response.json() : null;
    if (!response.ok) throw new ApiError(response.status, message(data?.detail, response.status), data?.reason_code ?? null, data);
    return data as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if ((error as Error).name === "AbortError" && !options.signal?.aborted) {
      throw new ApiError(0, "The request took too long. Try again.", "REQUEST_TIMEOUT", null);
    }
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "Could not reach the KYC service. Check your connection.", null, null);
  } finally {
    clearTimeout(timer);
  }
}

export const get = <T>(path: string, query?: Query, signal?: AbortSignal) => portalFetch<T>(path, { query, signal });
export const post = <T>(path: string, json?: unknown) => portalFetch<T>(path, { method: "POST", json: json ?? {} });
export const put = <T>(path: string, json: unknown) => portalFetch<T>(path, { method: "PUT", json });
export const patch = <T>(path: string, json: unknown) => portalFetch<T>(path, { method: "PATCH", json });
export const del = <T>(path: string) => portalFetch<T>(path, { method: "DELETE" });
export const upload = <T>(path: string, form: FormData) => portalFetch<T>(path, { method: "POST", form });
