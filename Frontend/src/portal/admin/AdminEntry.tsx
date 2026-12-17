import type { ReactElement } from "react";
import AdminApplications from "./AdminApplicationsPage";
import AdminGoLive from "./AdminGoLivePage";
import AdminNotifications from "./AdminNotificationsPage";
import AdminOverview from "./AdminOverviewPage";
import AdminPartners from "./AdminPartnersPage";
import AdminPlanned from "./AdminPlannedPage";
import AdminSessions from "./AdminSessionsPage";
import type { AdminPage } from "./adminNav";

const ADMIN_PAGES: Record<AdminPage, ReactElement> = {
  overview: <AdminOverview />,
  partners: <AdminPartners />,
  registrations: <AdminApplications />,
  golive: <AdminGoLive />,
  sessions: <AdminSessions />,
  review: <AdminSessions status="MANUAL_REVIEW" />,
  inbox: <AdminNotifications />,
};

/** A superadmin menu entry: its page, or the "not available yet" page when none is built. */
export default function AdminEntry({ page }: { page?: AdminPage }) {
  return page ? ADMIN_PAGES[page] : <AdminPlanned />;
}
