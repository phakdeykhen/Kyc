import { createContext, useContext } from "react";
import type { Environment, Me } from "./types";

export type Theme = "light" | "dark";

export interface PortalState {
  me: Me | null;
  loading: boolean;
  mfaPending: boolean;
  refresh: () => Promise<Me | null>;
  logout: () => Promise<void>;
  environment: Environment;
  setEnvironment: (value: Environment) => void;
  theme: Theme;
  setTheme: (value: Theme) => void;
  can: (permission: string) => boolean;
}

export const PortalContext = createContext<PortalState | null>(null);

export function usePortal(): PortalState {
  const value = useContext(PortalContext);
  if (!value) throw new Error("usePortal must be used inside PortalProvider");
  return value;
}
