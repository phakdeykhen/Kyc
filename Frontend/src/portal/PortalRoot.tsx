import { Outlet } from "react-router-dom";
import { PortalProvider } from "./PortalContext";
import "./portal.css";

/** Route wrapper: session, environment and theme state for every partner and admin page. */
export default function PortalRoot() {
  return <PortalProvider><Outlet /></PortalProvider>;
}
