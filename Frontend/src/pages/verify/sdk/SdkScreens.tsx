import { useEffect, useState } from "react";
import type { Client } from "@/api/client";
import { kycApi } from "@/api/client";
import { ApiError } from "@/api/http";
import type { DocumentTypeCode, SessionStatus } from "@/api/types";
import { countryFlag, countryName, documentLabel } from "@/lib/catalog";
import { rememberFaceConsent } from "@/lib/faceConsent";
import { SdkSheet } from "./SdkShell";
import { useSdkText } from "./sdkText";

// ---------------------------------------------------------------------------------------------------
// Welcome: where the person is from, and one tap to agree (document and, when asked, face consent).

interface WelcomeProps {
  credential: Client;
  sessionId: string;
  country: string;
  documentType: DocumentTypeCode;
  includesFace: boolean;
  onConsented: () => void;
  onSessionChanged: (status: SessionStatus) => void;
}

export function SdkWelcome({ credential, sessionId, country, documentType, includesFace, onConsented, onSessionChanged }: WelcomeProps) {
  const t = useSdkText();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [noticeOpen, setNoticeOpen] = useState(false);
  const code = (country || "").toUpperCase();

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await kycApi.consent(credential, sessionId);
      // The button text states both consents, so one tap records both.
      if (includesFace) rememberFaceConsent(sessionId);
      onConsented();
    } catch (caught) {
      const failure = caught as ApiError;
      if (failure.status === 409) return onSessionChanged("EXPIRED");
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <SdkSheet screenKey="welcome" footer={
      <>
        <button type="button" className="sdk-btn" disabled={busy} onClick={submit} data-testid="sdk-agree">
          {busy && <i className="ri-loader-4-line animate-spin text-lg leading-none" aria-hidden="true" />}
          {t.agree}
        </button>
        <p className="sdk-foot-note">{t.guided}</p>
      </>
    }>
      <h2 className="sdk-h1">{t.welcomeTitle}</h2>
      <div className="mt-8">
        <span className="sdk-label">{t.country}</span>
        {/* Set by the service that sent the link, so it is shown but not changed here. */}
        <div className="sdk-field" aria-readonly="true">
          <span className="sdk-flag" aria-hidden="true">{countryFlag(code)}</span>
          <span>{code ? countryName(code) : "—"}</span>
          <i className="ri-arrow-down-s-line text-xl" aria-hidden="true" />
        </div>
      </div>
      <div className="mt-4">
        <span className="sdk-label">{t.document}</span>
        <div className="sdk-field" aria-readonly="true">
          <i className="ri-id-card-line text-2xl leading-none text-[#6db3f8]" aria-hidden="true" />
          <span>{documentLabel(documentType)}</span>
          <i className="ri-check-line text-xl" aria-hidden="true" />
        </div>
      </div>
      <div className="sdk-legal mt-7">
        <p>{t.byClicking}</p>
        <p className="mt-2">
          {t.agreeDocument}{" "}
          <a href="#notice" onClick={(event) => { event.preventDefault(); setNoticeOpen((open) => !open); }} aria-expanded={noticeOpen}>{t.notice}</a>.
        </p>
        {includesFace && <p className="mt-2">{t.agreeFace}</p>}
      </div>
      {noticeOpen && (
        <div className="sdk-enter mt-4 rounded-xl bg-[var(--sdk-field)] p-4 text-sm leading-relaxed text-[#c3cad3]">
          We read your document and, if requested, compare your face with its photo, only to verify your identity for the
          service that sent you. Images are encrypted at rest, face templates are never shared through the API, and everything
          is deleted after the retention period. The service receives the decision and the document details it asked for.
        </div>
      )}
      {error && <p role="alert" className="mt-4 rounded-xl bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</p>}
    </SdkSheet>
  );
}

// ---------------------------------------------------------------------------------------------------
// Intros shown once before the camera opens.

const DOC_TIP_ICONS = ["ri-sun-line", "ri-contrast-drop-2-line", "ri-crop-line", "ri-flashlight-line"];
const FACE_TIP_ICONS = ["ri-lightbulb-flash-line", "ri-glasses-2-line", "ri-smartphone-line", "ri-user-line"];

function DocumentArt() {
  return (
    <div className="sdk-doc-art" aria-hidden="true">
      <div className="sdk-doc-card">
        <div className="sdk-doc-photo" />
        <div className="sdk-doc-lines"><span /><span /><span /><span /></div>
        <div className="sdk-scanline" />
      </div>
      <div className="sdk-corners"><span /><span /><span /><span /></div>
    </div>
  );
}

function FaceArt() {
  const ticks = Array.from({ length: 48 }, (_, index) => index);
  return (
    <div className="sdk-face-art" aria-hidden="true">
      <svg className="sdk-face-ticks" viewBox="0 0 200 200">
        {ticks.map((index) => (
          <line key={index} x1="100" y1="6" x2="100" y2={index % 12 < 4 ? 18 : 13} strokeWidth="3" strokeLinecap="round"
                className={index % 12 < 4 ? "lit" : undefined} transform={`rotate(${index * 7.5} 100 100)`} />
        ))}
      </svg>
      <div className="sdk-face-core">
        <svg viewBox="0 0 100 100" fill="none" stroke="#6b7d93" strokeWidth="2.4" strokeLinecap="round">
          <ellipse cx="50" cy="46" rx="20" ry="25" />
          <path d="M42 42h.01M58 42h.01" strokeWidth="5" />
          <path d="M44 56c3.5 3 8.5 3 12 0" />
          <path d="M22 98c2-15 13-22 28-22s26 7 28 22" />
        </svg>
        <div className="sdk-scanline" />
      </div>
    </div>
  );
}

export function SdkIntro({ kind, documentType, sideCount, onContinue }:
  { kind: "document" | "face"; documentType?: DocumentTypeCode; sideCount?: number; onContinue: () => void }) {
  const t = useSdkText();
  const doc = kind === "document";
  const tips = doc ? t.docTips : t.faceTips;
  const icons = doc ? DOC_TIP_ICONS : FACE_TIP_ICONS;
  return (
    <SdkSheet screenKey={`intro-${kind}`} footer={
      <button type="button" className="sdk-btn" onClick={onContinue} data-testid={`sdk-intro-${kind}`}>
        {t.continue}<i className="ri-arrow-right-line text-lg leading-none" aria-hidden="true" />
      </button>
    }>
      {doc ? <DocumentArt /> : <FaceArt />}
      <h2 className="sdk-h1 mt-7">{doc ? t.docTitle(documentLabel(documentType ?? "UNKNOWN")) : t.faceTitle}</h2>
      <p className="sdk-lead">{doc ? t.docSides(sideCount ?? 2) : t.faceText}</p>
      <div className="sdk-tips">
        {tips.map((tip, index) => (
          <div key={tip} className="sdk-tip sdk-enter" style={{ animationDelay: `${120 + index * 70}ms` }}>
            <i className={icons[index]} aria-hidden="true" />{tip}
          </div>
        ))}
      </div>
    </SdkSheet>
  );
}

// ---------------------------------------------------------------------------------------------------
// Waiting while the server works. The checklist is a reassurance timeline, not real per-check status.

const SLOW_AFTER_MS = 90_000;

export function SdkProcessing({ status, onRefresh }: { status: SessionStatus; onRefresh: () => void }) {
  const t = useSdkText();
  const reading = status === "DOCUMENT_PROCESSING";
  const items = reading ? t.checks.slice(0, 2) : t.checks;
  const [tick, setTick] = useState(0);
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setTick(0);
    setSlow(false);
    const step = window.setInterval(() => setTick((value) => value + 1), 1600);
    const late = window.setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    return () => { window.clearInterval(step); window.clearTimeout(late); };
  }, [status]);
  // The last item keeps spinning until the server moves the session on.
  const active = Math.min(tick, items.length - 1);

  return (
    <SdkSheet screenKey={`processing-${status}`}>
      <div role="status" aria-live="polite" className="py-4 text-center">
        <div className="sdk-proc" aria-hidden="true">
          <div className="sdk-proc-arc" />
          <div className="sdk-proc-core"><i className={reading ? "ri-id-card-line" : "ri-shield-user-line"} /></div>
        </div>
        <h2 className="sdk-h1 mt-7">{reading ? t.processingDoc : t.processingFinal}</h2>
        <p className="sdk-lead">{t.processingHint}</p>
        <div className="sdk-checks text-left">
          {items.map((item, index) => (
            <div key={item} className="sdk-check" data-state={index < active ? "done" : index === active ? "active" : "todo"}>
              <i className={index < active ? "ri-check-line" : ""} aria-hidden="true" />{item}
            </div>
          ))}
        </div>
        {slow && (
          <button type="button" onClick={onRefresh} className="mt-6 inline-flex items-center gap-1 text-sm text-[#6db3f8] hover:underline">
            <i className="ri-refresh-line" aria-hidden="true" />{t.slow}
          </button>
        )}
      </div>
    </SdkSheet>
  );
}

// ---------------------------------------------------------------------------------------------------
// Result.

export function SdkResultMark({ tone }: { tone: "ok" | "neutral" | "warn" }) {
  const color = tone === "ok" ? "#22c55e" : tone === "warn" ? "#f59e0b" : "#2b86e0";
  const path = tone === "ok" ? "M34 53l12 12 24-26" : tone === "warn" ? "M52 32v24M52 70v.5" : "M52 34v20l12 8";
  return (
    <svg className="sdk-result-mark" viewBox="0 0 104 104" fill="none" aria-hidden="true">
      <circle cx="52" cy="52" r="46" stroke={color} strokeWidth="5" opacity="0.9" transform="rotate(-90 52 52)" />
      <path d={path} stroke={color} strokeWidth="6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
