import { useEffect, useState } from "react";
import type { Client } from "@/api/client";
import { apiJson } from "@/api/http";

// The applicant link carries the organization and the session client token in the URL fragment,
// which browsers never send to a server. On arrival the page moves them into sessionStorage (this
// tab only, gone when it closes) so a reload mid-capture does not lose the session, and removes them
// from the address bar and history.

const storageKey = (sessionId: string) => `kyc-client:${sessionId}`;

export function applicantLink(sessionId: string, organizationId: string, clientToken: string): string {
  const base = new URL(import.meta.env.BASE_URL || "/", window.location.origin);
  const url = new URL(`verify/${encodeURIComponent(sessionId)}`, base);
  url.hash = new URLSearchParams({ org: organizationId, token: clientToken }).toString();
  return url.toString();
}

export function readApplicantCredential(sessionId: string): Client | null {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  // Console links use `org`; links from POST /v1/verification-sessions (partner apps) use `organization`.
  const org = fragment.get("org") ?? fragment.get("organization");
  const token = fragment.get("token");
  if (org && token) {
    try {
      sessionStorage.setItem(storageKey(sessionId), JSON.stringify({ org, token }));
    } catch {
      // Storage blocked: the credential still works for this page view.
    }
    window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
    return { kind: "client", organizationId: org, token };
  }
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey(sessionId)) ?? "null") as { org?: string; token?: string } | null;
    if (saved?.org && saved.token) return { kind: "client", organizationId: saved.org, token: saved.token };
  } catch {
    // ignore unreadable storage
  }
  return null;
}

export function forgetApplicantCredential(sessionId: string): void {
  try {
    sessionStorage.removeItem(storageKey(sessionId));
  } catch {
    // ignore
  }
}

/** Partner-app context for sessions created through POST /v1/verification-sessions; null for console sessions. */
export interface IntegrationContext {
  branding: { display_name?: string; color?: string } | null;
  sandbox: boolean;
  return_url: string | null;
}

const contextKey = (sessionId: string) => `kyc-context:${sessionId}`;

export function useIntegrationContext(credential: Client | null, sessionId: string): IntegrationContext | null {
  return useIntegration(credential, sessionId).context;
}

/** The partner context, and whether it is known yet (cached, loaded, or confirmed absent). */
export function useIntegration(credential: Client | null, sessionId: string): { context: IntegrationContext | null; settled: boolean } {
  const [context, setContext] = useState<IntegrationContext | null>(() => {
    try {
      return JSON.parse(sessionStorage.getItem(contextKey(sessionId)) ?? "null") as IntegrationContext | null;
    } catch {
      return null;
    }
  });
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    if (!credential) return;
    let cancelled = false;
    apiJson<IntegrationContext>(credential, `/v1/verification-sessions/${encodeURIComponent(sessionId)}/capture-context`)
      .then((value) => {
        if (cancelled) return;
        // Only follow an https return URL; the server already checks it against the app's allowlist.
        const safe = { ...value, return_url: value.return_url?.startsWith("https://") ? value.return_url : null };
        setContext(safe);
        try {
          sessionStorage.setItem(contextKey(sessionId), JSON.stringify(safe));
        } catch {
          // ignore
        }
      })
      .catch(() => {
        // Console sessions have no partner app context, and an expired token keeps the cached copy.
      })
      .finally(() => {
        if (!cancelled) setLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [credential, sessionId]);
  return { context, settled: loaded || context !== null || !credential };
}
