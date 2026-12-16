import type { RouteObject } from "react-router-dom";
import { Navigate } from "react-router-dom";
import RequireStaff from "@/auth/RequireStaff";
import LegacySessionRedirect from "./LegacySessionRedirect";
import NotFound from "../pages/NotFound";
import SignInPage from "../pages/signin/page";
import ConsoleHome from "../pages/console/page";
import NewVerification from "../pages/verify/new/page";
import VerificationSession from "../pages/verify/session/page";
import VerificationResult from "../pages/verify/result/page";
import ReviewQueue from "../pages/review/page";
import ReviewSession from "../pages/review/session/page";
import Developers from "../pages/developers/page";
import SessionDetail from "../pages/sessions/page";
import HomePage from "../pages/home/page";
import FaceIdentityPage from "../pages/face/page";
import DemoPage from "../pages/demo/page";
import PortalRoot from "../portal/PortalRoot";
import PortalLayout from "../portal/components/PortalLayout";
import PartnerLogin from "../portal/pages/LoginPage";
import PartnerRegister from "../portal/pages/RegisterPage";
import PartnerDashboard from "../portal/pages/DashboardPage";
import PartnerApplication from "../portal/pages/ApplicationPage";
import PartnerSettings from "../portal/pages/SettingsPage";
import PartnerApiKeys from "../portal/pages/ApiKeysPage";
import PartnerDocs from "../portal/pages/DocsPage";
import PartnerPlayground from "../portal/pages/PlaygroundPage";
import PartnerWebhooks from "../portal/pages/WebhooksPage";
import PartnerLogs from "../portal/pages/LogsPage";
import PartnerUsage from "../portal/pages/UsagePage";
import AdminLayout from "../portal/admin/AdminLayout";
import AdminLogin from "../portal/admin/AdminLoginPage";
import AdminApplications from "../portal/admin/AdminApplicationsPage";
import AdminPartners from "../portal/admin/AdminPartnersPage";
import AdminPartner from "../portal/admin/AdminPartnerPage";
import AdminNotifications from "../portal/admin/AdminNotificationsPage";
import AdminSessions from "../portal/admin/AdminSessionsPage";

// Routes are grouped by who uses them, because each group holds a different credential:
//   staff (reviewer token, signed in at /signin)   /console, /review, /sessions, /developers, /verify/new
//     (+ an optional API key, connected in the tab, for sessions, keys and webhooks)
//   applicant (session client token in the link)    /verify/:sessionId, /verify/:sessionId/done
//   partner portal (HttpOnly session cookie)          /partner/*  — developer & sandbox portal
//   superadmin (separate HttpOnly cookie)            /admin/*    — partner review and controls
// API keys never reach a browser in production: your server creates sessions and hands the
// applicant a /verify/:sessionId link.

const routes: RouteObject[] = [
  { path: "/", element: <HomePage /> },
  { path: "/signin", element: <SignInPage /> },
  { path: "/demo", element: <DemoPage /> },
  { path: "/face/enroll", element: <FaceIdentityPage /> },
  { path: "/face/scan", element: <FaceIdentityPage /> },
  { path: "/face/kiosk", element: <FaceIdentityPage /> },
  {
    element: <RequireStaff />,
    children: [
      { path: "/console", element: <ConsoleHome /> },
      { path: "/review", element: <ReviewQueue /> },
      { path: "/review/:sessionId", element: <ReviewSession /> },
      { path: "/sessions/:sessionId", element: <SessionDetail /> },
      { path: "/developers", element: <Developers /> },
      { path: "/verify/new", element: <NewVerification /> },
    ],
  },
  {
    element: <PortalRoot />,
    children: [
      { path: "/partner/login", element: <PartnerLogin /> },
      { path: "/partner/register", element: <PartnerRegister /> },
      {
        element: <PortalLayout />,
        children: [
          { path: "/partner", element: <PartnerDashboard /> },
          { path: "/partner/application", element: <PartnerApplication /> },
          { path: "/partner/settings", element: <PartnerSettings /> },
          { path: "/partner/settings/:section", element: <PartnerSettings /> },
          { path: "/partner/api-keys", element: <PartnerApiKeys /> },
          { path: "/partner/docs", element: <PartnerDocs /> },
          { path: "/partner/playground", element: <PartnerPlayground /> },
          { path: "/partner/webhooks", element: <PartnerWebhooks /> },
          { path: "/partner/logs", element: <PartnerLogs /> },
          { path: "/partner/usage", element: <PartnerUsage /> },
        ],
      },
      { path: "/admin/login", element: <AdminLogin /> },
      {
        element: <AdminLayout />,
        children: [
          { path: "/admin", element: <AdminApplications /> },
          { path: "/admin/partners", element: <AdminPartners /> },
          { path: "/admin/partners/:partnerId", element: <AdminPartner /> },
          { path: "/admin/sessions", element: <AdminSessions /> },
          { path: "/admin/notifications", element: <AdminNotifications /> },
        ],
      },
    ],
  },
  { path: "/verify/:sessionId", element: <VerificationSession /> },
  { path: "/verify/:sessionId/done", element: <VerificationResult /> },
  // Earlier paths, kept so old links keep working.
  { path: "/verify/session/:sessionId", element: <LegacySessionRedirect /> },
  { path: "/verify/result", element: <Navigate to="/console" replace /> },
  { path: "*", element: <NotFound /> },
];

export default routes;
