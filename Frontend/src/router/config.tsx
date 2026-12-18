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
import PartnerGoLive from "../portal/pages/GoLivePage";
import PartnerApplications from "../portal/pages/ApplicationsPage";
import PartnerVerifications from "../portal/pages/VerificationsPage";
import PartnerFaceRecognition from "../portal/pages/FaceRecognitionPage";
import AdminLayout from "../portal/admin/AdminLayout";
import AdminLogin from "../portal/admin/AdminLoginPage";
import AdminPartner from "../portal/admin/AdminPartnerPage";
import AdminEntry from "../portal/admin/AdminEntry";
import { ADMIN_ITEMS, ADMIN_REDIRECTS } from "../portal/admin/adminNav";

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
          { path: "/partner/go-live", element: <PartnerGoLive /> },
          { path: "/partner/applications", element: <PartnerApplications /> },
          { path: "/partner/verifications", element: <PartnerVerifications /> },
          { path: "/partner/face-recognition", element: <PartnerFaceRecognition /> },
        ],
      },
      { path: "/admin/login", element: <AdminLogin /> },
      {
        element: <AdminLayout />,
        children: [
          // Every menu entry gets a route: built pages by key, the rest the "not available yet" page.
          ...ADMIN_ITEMS.map((item) => ({ path: item.to, element: <AdminEntry key={item.to} page={item.page} /> })),
          { path: "/admin/partners/:partnerId", element: <AdminPartner /> },
          ...Object.entries(ADMIN_REDIRECTS).map(([from, to]) => ({ path: from, element: <Navigate to={to} replace /> })),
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
