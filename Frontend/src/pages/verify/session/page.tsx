import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ApplicantMessage, ApplicantShell, IntegrationBanner } from "@/components/feature/ApplicantShell";
import Stepper, { type FlowStep } from "@/pages/verify/components/Stepper";
import ConsentStage from "@/pages/verify/components/ConsentStage";
import CaptureStage from "@/pages/verify/components/CaptureStage";
import SelfieStage from "@/pages/verify/components/SelfieStage";
import LivenessStage from "@/pages/verify/components/LivenessStage";
import NfcStage from "@/pages/verify/components/NfcStage";
import ProcessingStage from "@/pages/verify/components/ProcessingStage";
import ContinueOnPhone, { prefersPhoneHandoff } from "@/pages/verify/components/ContinueOnPhone";
import ApplicantGovernmentVerification from "@/pages/verify/components/ApplicantGovernmentVerification";
import { kycApi, type Client } from "@/api/client";
import { ApiError } from "@/api/http";
import type { KycSession, SessionStatus, VerificationLevel } from "@/api/types";
import { APPLICANT_FINISHED, SIDE_LABELS, documentLabel, requiredSides } from "@/lib/catalog";
import { readApplicantCredential, useIntegration } from "@/pages/verify/applicantLink";
import SdkShell, { type ProgressState } from "@/pages/verify/sdk/SdkShell";
import { SdkIntro, SdkProcessing, SdkWelcome } from "@/pages/verify/sdk/SdkScreens";

const POLL_MS = 2000;
const consentKey = (id: string) => `kyc-consent:${id}`;
const introKey = (id: string, kind: string) => `kyc-sdk-intro:${id}:${kind}`;

function readFlag(key: string): boolean {
  try {
    return sessionStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function stepsFor(level: VerificationLevel, sides: string[]): (FlowStep & { statuses: SessionStatus[] })[] {
  const steps: (FlowStep & { statuses: SessionStatus[] })[] = [
    { key: "document", label: `Document (${sides.map((side) => SIDE_LABELS[side as keyof typeof SIDE_LABELS]).join(" + ")})`,
      icon: "ri-id-card-line", statuses: ["CREATED", "DOCUMENT_REQUIRED", "DOCUMENT_PROCESSING"] },
  ];
  if (level !== "DOCUMENT_ONLY") steps.push({ key: "selfie", label: "Selfie", icon: "ri-user-smile-line", statuses: ["SELFIE_REQUIRED"] });
  if (level === "DOCUMENT_FACE_LIVENESS" || level === "DOCUMENT_FACE_LIVENESS_NFC")
    steps.push({ key: "liveness", label: "Movement check", icon: "ri-shield-user-line", statuses: ["LIVENESS_REQUIRED"] });
  if (level === "DOCUMENT_FACE_LIVENESS_NFC") steps.push({ key: "nfc", label: "Passport chip", icon: "ri-scan-line", statuses: ["NFC_REQUIRED"] });
  steps.push({ key: "decision", label: "Decision", icon: "ri-scales-3-line", statuses: ["PROCESSING"] });
  return steps;
}

export default function VerificationSession() {
  const { sessionId = "" } = useParams();
  const navigate = useNavigate();
  const [credential] = useState<Client | null>(() => readApplicantCredential(sessionId));
  const { context: integration, settled: integrationSettled } = useIntegration(credential, sessionId);
  // Sessions opened from a partner app get the hosted-SDK look; console sessions keep the staff look.
  const partner = integration !== null;
  const [introsSeen, setIntrosSeen] = useState(() => ({
    document: readFlag(introKey(sessionId, "document")),
    face: readFlag(introKey(sessionId, "face")),
  }));
  const seeIntro = (kind: "document" | "face") => {
    try {
      sessionStorage.setItem(introKey(sessionId, kind), "1");
    } catch {
      // ignore
    }
    setIntrosSeen((seen) => ({ ...seen, [kind]: true }));
  };
  const [session, setSession] = useState<KycSession | null>(null);
  const [error, setError] = useState("");
  const [checkedAt, setCheckedAt] = useState<number | null>(null);
  const [consented, setConsented] = useState(() => {
    try {
      return sessionStorage.getItem(consentKey(sessionId)) === "1";
    } catch {
      return false;
    }
  });
  const [now, setNow] = useState(Date.now());
  // Shown above the card capture when the selfie step sent the person back to retake the card.
  const [portraitRecapture, setPortraitRecapture] = useState(false);

  const refresh = useCallback(async () => {
    if (!credential) return;
    try {
      const current = await kycApi.getSession(credential, sessionId);
      setSession(current);
      setError("");
      if (APPLICANT_FINISHED.has(current.status)) navigate(`/verify/${encodeURIComponent(sessionId)}/done`, { replace: true });
    } catch (caught) {
      const failure = caught as ApiError;
      setError(failure.status === 401 ? "This link is no longer valid. It may have expired, or a newer link was sent to you."
        : failure.status === 404 || failure.status === 422 ? "This verification link is not valid."
        : failure.message);
    } finally {
      // Schedule the next poll after failed requests too, so a brief outage can recover.
      setCheckedAt(Date.now());
    }
  }, [credential, sessionId, navigate]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // The server works on its own in these statuses; keep checking until it moves on.
  const status = session?.status;
  useEffect(() => {
    if (status && status !== "CREATED" && status !== "DOCUMENT_REQUIRED") setPortraitRecapture(false);
  }, [status]);
  useEffect(() => {
    if (status !== "DOCUMENT_PROCESSING" && status !== "PROCESSING") return;
    const timer = window.setTimeout(refresh, POLL_MS);
    return () => window.clearTimeout(timer);
  }, [status, checkedAt, refresh]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 15000);
    return () => window.clearInterval(timer);
  }, []);

  const onSessionChanged = useCallback(() => { refresh(); }, [refresh]);
  const markConsented = () => {
    try {
      sessionStorage.setItem(consentKey(sessionId), "1");
    } catch {
      // ignore
    }
    setConsented(true);
  };
  const consentMissing = () => {
    try {
      sessionStorage.removeItem(consentKey(sessionId));
    } catch {
      // ignore
    }
    setConsented(false);
  };

  const sides = useMemo(() => (session ? requiredSides(session.expected_document_type) : []), [session]);
  const steps = useMemo(() => (session ? stepsFor(session.verification_level, sides) : []), [session, sides]);
  const current = session ? Math.max(0, steps.findIndex((step) => step.statuses.includes(session.status))) : 0;
  const minutesLeft = session ? Math.max(0, Math.round((Date.parse(session.expires_at) - now) / 60000)) : null;

  if (!credential) {
    return (
      <ApplicantShell>
        <ApplicantMessage icon="ri-link-unlink" title="Open the link you were sent"
                 text="This page needs the full verification link from the service that asked you to verify. Open that link again on this device." />
      </ApplicantShell>
    );
  }

  // Offered on computers before the card photos; phones already hold a better camera.
  const handoff = prefersPhoneHandoff();
  let stage = null;
  if (session) {
    const s = session.status;
    if ((s === "CREATED" || s === "DOCUMENT_REQUIRED") && !consented) {
      stage = <ConsentStage credential={credential} sessionId={sessionId} documentType={session.expected_document_type}
                            includesFace={session.verification_level !== "DOCUMENT_ONLY"}
                            onConsented={markConsented} onSessionChanged={onSessionChanged} />;
    } else if (s === "CREATED" || s === "DOCUMENT_REQUIRED") {
      stage = (
        <>
          {handoff && <ContinueOnPhone credential={credential} sessionId={sessionId} onPoll={refresh} />}
          {portraitRecapture && (
            <div role="alert" className="mb-4 flex gap-3 rounded-lg border border-accent-200 bg-accent-50 px-4 py-3">
              <i className="ri-error-warning-line mt-0.5 text-lg leading-none text-accent-700"></i>
              <div className="font-label text-sm text-accent-900">
                <p className="font-semibold">Please take your ID card photos again</p>
                <p className="mt-1">
                  We couldn't see the face photo on your card clearly enough to compare it with your selfie.
                  Lay the card flat in good light without reflections, tap the photo on the card to focus,
                  and hold the phone still while it takes the picture.
                </p>
              </div>
            </div>
          )}
          <CaptureStage key="document" credential={credential} sessionId={sessionId}
                        documentType={session.expected_document_type} sides={sides}
                        onSessionChanged={onSessionChanged} onConsentMissing={consentMissing} onUploaded={refresh} />
        </>
      );
    } else if (s === "SELFIE_REQUIRED") {
      stage = <SelfieStage credential={credential} sessionId={sessionId} onSessionChanged={onSessionChanged}
                           onDocumentRecapture={() => setPortraitRecapture(true)} />;
    } else if (s === "LIVENESS_REQUIRED") {
      stage = <LivenessStage credential={credential} sessionId={sessionId} onSessionChanged={onSessionChanged} />;
    } else if (s === "NFC_REQUIRED") {
      stage = <NfcStage credential={credential} sessionId={sessionId} onSessionChanged={onSessionChanged} onRefresh={refresh} />;
    } else if (s === "DOCUMENT_PROCESSING" || s === "PROCESSING") {
      stage = <ProcessingStage status={s} checkedAt={checkedAt} onRefresh={refresh} />;
    }
  }

  // Partner sessions: one widget, one screen at a time, with intros before each camera step.
  // Until we know whether a partner app sent this link, show only a spinner, so neither look flashes.
  if (!integrationSettled) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background-50" role="status">
        <i className="ri-loader-4-line animate-spin text-2xl leading-none text-foreground-500" aria-label="Loading" />
      </div>
    );
  }
  if (partner) {
    const loading = !session;
    let screen = null;
    let progress: ProgressState[] | undefined;
    if (session && !loading) {
      const s = session.status;
      const docStatus = s === "CREATED" || s === "DOCUMENT_REQUIRED";
      const includesFace = session.verification_level !== "DOCUMENT_ONLY";
      // The consent screen is step one; the capture steps follow.
      const position = docStatus && !consented ? 0 : current + 1;
      progress = [null, ...steps].map((_, index) => (index < position ? "done" : index === position ? "active" : "todo"));
      if (docStatus && !consented) {
        screen = <SdkWelcome credential={credential} sessionId={sessionId} country={session.country}
                             documentType={session.expected_document_type} includesFace={includesFace}
                             onConsented={markConsented} onSessionChanged={onSessionChanged} />;
      } else if (docStatus && !introsSeen.document && !portraitRecapture) {
        screen = <SdkIntro kind="document" documentType={session.expected_document_type} sideCount={sides.length}
                           onContinue={() => seeIntro("document")} />;
      } else if (s === "SELFIE_REQUIRED" && !introsSeen.face) {
        screen = <SdkIntro kind="face" onContinue={() => seeIntro("face")} />;
      } else if (s === "DOCUMENT_PROCESSING" || s === "PROCESSING") {
        screen = <SdkProcessing status={s} onRefresh={refresh} />;
      } else if (stage) {
        screen = <div className="sdk-enter sdk-sheet-body" key={s}>{stage}</div>;
      }
    }
    return (
      <SdkShell context={integration} progress={progress}>
        {error && (
          <div role="alert" className="mx-5 mt-5 flex items-center justify-between gap-3 rounded-xl bg-red-500/10 px-4 py-3 text-sm text-red-300">
            <span>{error}</span>
            <button type="button" onClick={refresh} className="shrink-0 underline">Try again</button>
          </div>
        )}
        {loading ? (
          !error && (
            <div className="flex items-center justify-center gap-2 py-24 text-sm text-[#8b95a3]">
              <i className="ri-loader-4-line animate-spin text-lg leading-none" aria-hidden="true" />Loading your verification…
            </div>
          )
        ) : screen}
        {session && !loading && ["SELFIE_REQUIRED", "LIVENESS_REQUIRED", "NFC_REQUIRED", "PROCESSING"].includes(session.status) && (
          <div className="px-5 pb-5">
            <ApplicantGovernmentVerification credential={credential} sessionId={sessionId} version={session.version} />
          </div>
        )}
      </SdkShell>
    );
  }

  return (
    <ApplicantShell>
      <IntegrationBanner context={integration} />
      {error && (
        <div role="alert" className="mb-4 flex items-center justify-between gap-3 rounded-md border border-accent-200 bg-accent-50 px-4 py-3 font-label text-sm text-accent-800">
          <span>{error}</span>
          <button type="button" onClick={refresh} className="shrink-0 underline">Try again</button>
        </div>
      )}
      {!session ? (
        !error && (
          <div className="flex items-center justify-center gap-2 py-16 font-label text-sm text-foreground-500">
            <i className="ri-loader-4-line animate-spin text-base leading-none"></i>Loading your verification…
          </div>
        )
      ) : (
        <>
          <div className="mb-4">
            <h1 className="font-heading text-xl font-semibold tracking-tight text-foreground-950 sm:text-2xl">Verify your identity</h1>
            <p className="mt-1 font-label text-sm text-foreground-600">
              {documentLabel(session.expected_document_type)}
              {minutesLeft !== null && ` · ${minutesLeft > 0 ? `about ${minutesLeft} min left` : "expiring now"}`}
            </p>
          </div>
          <div className="sm:rounded-lg sm:border sm:border-background-200 sm:bg-background-50 sm:p-5">
            <Stepper steps={steps} current={current} />
          </div>
          <div className="mt-4 rounded-lg border border-background-200 bg-background-50 p-4 sm:p-6">{stage}</div>
          {["SELFIE_REQUIRED", "LIVENESS_REQUIRED", "NFC_REQUIRED", "PROCESSING"].includes(session.status) && (
            <div className="mt-4">
              <ApplicantGovernmentVerification credential={credential} sessionId={sessionId} version={session.version} />
            </div>
          )}
          <p className="mt-4 flex items-start gap-2 font-label text-xs text-foreground-500">
            <i className="ri-shield-check-line mt-0.5 text-sm leading-none"></i>
            Your photos are encrypted and only used to verify you. Face data is never shared through the API and is deleted after the retention period.
          </p>
        </>
      )}
    </ApplicantShell>
  );
}
