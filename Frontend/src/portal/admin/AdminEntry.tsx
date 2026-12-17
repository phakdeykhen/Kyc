import type { ReactElement } from "react";
import AdminApplications from "./AdminApplicationsPage";
import AdminConsolePage from "./AdminConsolePage";
import AdminGoLive from "./AdminGoLivePage";
import AdminNotifications from "./AdminNotificationsPage";
import AdminOverview from "./AdminOverviewPage";
import AdminPartners from "./AdminPartnersPage";
import AdminPlanned from "./AdminPlannedPage";
import AdminSessions from "./AdminSessionsPage";
import type { AdminPage } from "./adminNav";
import { CONSOLE_PAGES, type ConsolePage } from "./consolePages";

const ADMIN_PAGES: Partial<Record<AdminPage, ReactElement>> = {
  overview: <AdminOverview />,
  partners: <AdminPartners />,
  registrations: <AdminApplications />,
  golive: <AdminGoLive />,
  sessions: <AdminSessions />,
  review: <AdminSessions status="MANUAL_REVIEW" />,
  inbox: <AdminNotifications />,
};

const isConsole = (page: AdminPage): page is ConsolePage => page in CONSOLE_PAGES;

/** A superadmin menu entry: its page, a console view, or the "not available yet" page when none is built. */
export default function AdminEntry({ page }: { page?: AdminPage }) {
  if (!page) return <AdminPlanned />;
  // `key` resets filters and paging when moving between two console views.
  if (isConsole(page)) return <AdminConsolePage key={page} config={CONSOLE_PAGES[page]} />;
  return ADMIN_PAGES[page] ?? <AdminPlanned />;
}
