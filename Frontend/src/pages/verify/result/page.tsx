import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApplicantMessage, ApplicantShell, IntegrationBanner } from "@/components/feature/ApplicantShell";
import { kycApi, type Client } from "@/api/client";
import { ApiError } from "@/api/http";
import type { KycSession } from "@/api/types";
import { readApplicantCredential, useIntegrationContext } from "@/pages/verify/applicantLink";
import ApplicantGovernmentVerification from "@/pages/verify/components/ApplicantGovernmentVerification";
import SdkShell, { SdkSheet } from "@/pages/verify/sdk/SdkShell";
import { SdkResultMark } from "@/pages/verify/sdk/SdkScreens";
import { sdkText, savedLang } from "@/pages/verify/sdk/sdkText";

// The person's view of the outcome. Reason codes, scores and reviewer notes stay with the
// integrating service (GET /result with an API key, and webhooks); none of them are shown here.

const OUTCOMES = {
  VERIFIED: { icon: "ri-verified-badge-line", tone: "ok", title: "Identity verified", text: "You are done. You can close this page." },
  MANUAL_REVIEW: { icon: "ri-time-line", tone: "neutral", title: "Your details are being reviewed",
    text: "A member of staff will check your verification. You can close this page; the service that sent you will be told the result." },
  REJECTED: { icon: "ri-close-circle-line", tone: "warn", title: "We could not verify your identity",
    text: "Contact the service that sent you if you think this is a mistake." },
  EXPIRED: { icon: "ri-timer-flash-line", tone: "warn", title: "This verification expired",
    text: "It was not completed in time. Ask the service that sent you for a new link." },
} as const;

const REVIEW_POLL_MS = 15000;

export default function VerificationResult() {
  const { sessionId = "" } = useParams();
  const [credential] = useState<Client | null>(() => readApplicantCredential(sessionId));
  const integration = useIntegrationContext(credential, sessionId);
  const [session, setSession] = useState<KycSession | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!credential) return;
    try {
      setSession(await kycApi.getSession(credential, sessionId));
      setError("");
    } catch (caught) {
      const failure = caught as ApiError;
      setError(failure.status === 401 ? "This link is no longer valid." : failure.message);
    }
  }, [credential, sessionId]);

  useEffect(() => {
    load();
  }, [load]);

  // A case in review can still change; keep the page current while it is open.
  useEffect(() => {
    if (session?.status !== "MANUAL_REVIEW") return;
    const timer = window.setInterval(load, REVIEW_POLL_MS);
    return () => window.clearInterval(timer);
  }, [session?.status, load]);

  if (!credential) {
    return (
      <ApplicantShell>
        <ApplicantMessage icon="ri-link-unlink" title="Open the link you were sent"
                          text="This page needs the full verification link from the service that asked you to verify." />
      </ApplicantShell>
    );
  }
  if (error) {
    return <ApplicantShell><ApplicantMessage icon="ri-error-warning-line" tone="warn" title="Something went wrong" text={error} /></ApplicantShell>;
  }
  if (!session) {
    return (
      <ApplicantShell>
        <div className="flex items-center justify-center gap-2 py-16 font-label text-sm text-foreground-500">
          <i className="ri-loader-4-line animate-spin text-base leading-none"></i>Loading…
        </div>
      </ApplicantShell>
    );
  }
  const outcome = OUTCOMES[session.status as keyof typeof OUTCOMES];
  if (!outcome) {
    return (
      <ApplicantShell>
        <ApplicantMessage icon="ri-arrow-go-back-line" title="Your verification is not finished" text="There are still steps to complete.">
          <Link to={`/verify/${encodeURIComponent(sessionId)}`}
                className="mt-2 inline-flex items-center gap-2 rounded-md bg-primary-500 px-5 py-2.5 font-label text-sm font-medium text-background-50 hover:bg-primary-600">
            Continue
          </Link>
        </ApplicantMessage>
      </ApplicantShell>
    );
  }
  if (integration) {
    const partnerName = integration.branding?.display_name || "the app";
    return (
      <SdkShell context={integration}>
        <SdkSheet screenKey={session.status} footer={integration.return_url ? (
          // Navigation only: the partner app reads the result from its own backend, never from this link.
          <a href={integration.return_url} className="sdk-btn">
            {sdkText(savedLang()).returnTo(partnerName)}<i className="ri-arrow-right-line text-lg leading-none" aria-hidden="true" />
          </a>
        ) : undefined}>
          <div className="py-4 text-center" role="status">
            <SdkResultMark tone={outcome.tone} />
            <h1 className="sdk-h1 mt-6">{outcome.title}</h1>
            <p className="sdk-lead mx-auto max-w-sm">{outcome.text}</p>
          </div>
          <ApplicantGovernmentVerification credential={credential} sessionId={sessionId} version={session.version} />
        </SdkSheet>
      </SdkShell>
    );
  }
  return (
    <ApplicantShell>
      <IntegrationBanner context={integration} />
      <ApplicantMessage icon={outcome.icon} tone={outcome.tone} title={outcome.title} text={outcome.text}>
        {integration?.return_url && (
          // Navigation only: the partner app reads the result from its own backend, never from this link.
          <a href={integration.return_url}
             className="mt-2 inline-flex min-h-11 items-center gap-2 rounded-md bg-primary-500 px-5 py-2.5 font-label text-sm font-medium text-background-50 hover:bg-primary-600">
            Return to {integration.branding?.display_name || "the app"}
            <i className="ri-arrow-right-line text-base leading-none"></i>
          </a>
        )}
      </ApplicantMessage>
      {session.status === "VERIFIED" && (
        <div className="mt-5 rounded-lg border border-background-300 p-5">
          <p className="mb-3 font-label text-sm">Optional: recognize yourself during future scans. Declining does not change your KYC result. Sign in to your own account to continue.</p>
          <Link to="/face/enroll" className="inline-flex min-h-11 items-center rounded-md bg-primary-500 px-5 py-3 font-label font-medium text-background-50">Enable Face Recognition</Link>
        </div>
      )}
      <div className="mt-4">
        <ApplicantGovernmentVerification credential={credential} sessionId={sessionId} version={session.version} />
      </div>
    </ApplicantShell>
  );
}
