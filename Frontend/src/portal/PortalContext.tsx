import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, get, post } from "./api";
import { PortalContext, type Theme } from "./usePortal";
import type { Environment, Me } from "./types";

const ENV_KEY = "kyc-portal-environment";
const THEME_KEY = "kyc-portal-theme";

function initialTheme(): Theme {
  const saved = localStorage.getItem(THEME_KEY);
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

/** Session (cookie-based), selected environment and theme for the partner portal. */
export function PortalProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [mfaPending, setMfaPending] = useState(false);
  const [environment, setEnvironmentState] = useState<Environment>(() =>
    localStorage.getItem(ENV_KEY) === "PRODUCTION" ? "PRODUCTION" : "SANDBOX");
  const [theme, setThemeState] = useState<Theme>(initialTheme);

  const refresh = useCallback(async () => {
    try {
      const value = await get<Me>("/api/partner/auth/me");
      setMe(value);
      setMfaPending(false);
      return value;
    } catch (error) {
      setMe(null);
      setMfaPending(error instanceof ApiError && error.status === 401 && error.message.includes("two-factor"));
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  // Production is selectable only once a production environment exists.
  useEffect(() => {
    if (me && environment === "PRODUCTION" && !me.environments.PRODUCTION) setEnvironmentState("SANDBOX");
  }, [me, environment]);

  const setEnvironment = useCallback((value: Environment) => {
    localStorage.setItem(ENV_KEY, value);
    setEnvironmentState(value);
  }, []);

  const setTheme = useCallback((value: Theme) => {
    localStorage.setItem(THEME_KEY, value);
    setThemeState(value);
  }, []);

  const logout = useCallback(async () => {
    try { await post("/api/partner/auth/logout"); } catch { /* the cookie may already be gone */ }
    setMe(null);
  }, []);

  const can = useCallback((permission: string) => !!me?.user.permissions.includes(permission), [me]);

  const value = useMemo(() => ({ me, loading, mfaPending, refresh, logout, environment, setEnvironment, theme, setTheme, can }),
    [me, loading, mfaPending, refresh, logout, environment, setEnvironment, theme, setTheme, can]);
  return <PortalContext.Provider value={value}>{children}</PortalContext.Provider>;
}
