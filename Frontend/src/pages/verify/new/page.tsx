import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import QRCode from "qrcode";
import AppHeader from "@/components/feature/AppHeader";
import StaffFooter from "@/components/feature/StaffFooter";
import { reviewApi } from "@/api/review";
import { ApiError } from "@/api/http";
import type { DocumentTypeCode, KycSession, VerificationLevel } from "@/api/types";
import { useReviewer } from "@/auth/useStaffAuth";
import { documentLabel } from "@/lib/catalog";
import { applicantLink } from "@/pages/verify/applicantLink";
import { prefersPhoneHandoff } from "@/pages/verify/components/ContinueOnPhone";

// Staff verifications are always the same: Cambodian National ID, with selfie and live face (head movement).
const DOCUMENT_TYPE: DocumentTypeCode = "KH_NATIONAL_ID";
const LEVEL: VerificationLevel = "DOCUMENT_FACE_LIVENESS";

export default function NewVerification() {
  const { credential, profile, signOut } = useReviewer();
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<{ session: KycSession; link: string } | null>(null);
  // AUDITOR accounts only view cases; the server enforces this too.
  const canCreate = profile.role !== "AUDITOR";

  const create = async () => {
    if (!reference.trim()) {
      setError("Enter an employee ID or reference, so you can find this verification later.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await reviewApi.createLink(credential, {
        user_id: reference.trim(), country: "KH", expected_document_type: DOCUMENT_TYPE, verification_level: LEVEL,
      });
      setCreated({ session: result.session, link: applicantLink(result.session.session_id, credential.organizationId, result.client_token) });
    } catch (caught) {
      const failure = caught as ApiError;
      if (failure.status === 401) return signOut();
      setError(failure.status === 403 ? "Your account cannot create verifications. Ask an administrator."
        : failure.status === 404 || failure.status === 405 ? "The KYC server has not been updated for this yet. Deploy the latest version, then try again."
        : failure.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-background-50">
      <AppHeader />
      <main className="mx-auto w-full max-w-[720px] flex-1 px-4 py-6 md:py-10">
        <Link to="/console" className="inline-flex items-center gap-1 font-label text-sm text-foreground-600 hover:text-foreground-950">
          <i className="ri-arrow-left-line text-base leading-none"></i>Overview
        </Link>

        {created ? (
          <LinkReady session={created.session} link={created.link}
                     onAnother={() => { setCreated(null); setReference(""); }} />
        ) : (
          <>
            <h1 className="mt-3 font-heading text-2xl font-semibold tracking-tight text-foreground-950 md:text-3xl">New verification</h1>
            <p className="mt-1 font-label text-sm text-foreground-600">
              Create a link, then give it to the person. They finish on their own phone.
            </p>

            {!canCreate ? (
              <p className="mt-6 rounded-md border border-accent-200 bg-accent-50 px-4 py-3 font-label text-sm text-accent-800">
                Your account can view cases but cannot create verifications. Ask an administrator for a reviewer account.
              </p>
            ) : (
              <form className="mt-6 flex flex-col gap-6" onSubmit={(event) => { event.preventDefault(); create(); }}>
                <fieldset>
                  <legend className="font-heading text-sm font-semibold text-foreground-950">Employee ID or reference</legend>
                  <input type="text" value={reference} maxLength={128} autoFocus
                         onChange={(event) => { setReference(event.target.value); setError(""); }}
                         placeholder="e.g. EMP-0042"
                         className="mt-2 w-full rounded-md border border-background-300 bg-background-50 px-3 py-3 font-label text-base text-foreground-900 outline-none placeholder:text-foreground-400" />
                  <p className="mt-1.5 font-label text-xs text-foreground-500">Use an ID from your own system, not the person's name.</p>
                </fieldset>

                <div className="flex items-start gap-3 rounded-lg border border-background-200 p-4">
                  <i className="ri-bank-card-line mt-0.5 text-lg leading-none text-primary-600" aria-hidden="true"></i>
                  <div>
                    <div className="font-label text-sm font-medium text-foreground-950">Cambodia National ID · ID card + selfie + live face</div>
                    <div className="mt-0.5 font-label text-xs text-foreground-500">The person photographs both sides of the card, takes a selfie and turns their head. About 2 minutes.</div>
                  </div>
                </div>

                {error && <p role="alert" className="rounded-md border border-accent-200 bg-accent-50 px-4 py-3 font-label text-sm text-accent-800">{error}</p>}

                <button type="submit" disabled={busy}
                        className="button button-white w-full justify-center sm:w-auto sm:self-start">
                  <i className={`${busy ? "ri-loader-4-line animate-spin" : "ri-link"} text-base leading-none`}></i>
                  {busy ? "Creating link…" : "Create link"}
                </button>
                <p className="-mt-3 font-label text-xs text-foreground-500">
                  Another reviewer decides any case you create, so no one approves their own request.
                </p>
              </form>
            )}
          </>
        )}
      </main>
      <StaffFooter />
    </div>
  );
}

function LinkReady({ session, link, onAnother }: { session: KycSession; link: string; onAnother: () => void }) {
  const [qr, setQr] = useState("");
  const [copied, setCopied] = useState(false);
  // On a phone the person usually verifies right here; the QR is only for handing over to another phone.
  const [onPhone] = useState(() => !prefersPhoneHandoff());
  const [showQr, setShowQr] = useState(!onPhone);

  useEffect(() => {
    let live = true;
    QRCode.toDataURL(link, { margin: 1, width: 280, errorCorrectionLevel: "M" }).then((url) => live && setQr(url)).catch(() => live && setQr(""));
    return () => { live = false; };
  }, [link]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <section className="mt-4 flex flex-col items-center gap-5 rounded-xl border border-background-200 p-6 text-center">
      <div>
        <span className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-primary-500 text-background-50">
          <i className="ri-check-line text-xl leading-none"></i>
        </span>
        <h1 className="mt-3 font-heading text-xl font-semibold text-foreground-950">Link ready</h1>
        <p className="mt-1 font-label text-sm text-foreground-600">
          {documentLabel(session.expected_document_type)} · {session.user_id} · valid until {new Date(session.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
        </p>
      </div>

      {onPhone && (
        <a href={link} target="_blank" rel="noreferrer" className="button button-white w-full justify-center" data-testid="start-here">
          <i className="ri-shield-user-line text-base leading-none"></i>Start verification on this phone
        </a>
      )}

      {showQr ? (
        <>
          <div className="flex h-[232px] w-[232px] items-center justify-center rounded-lg bg-white p-3">
            {qr ? <img src={qr} alt="QR code of the verification link" className="h-full w-full" />
              : <i className="ri-loader-4-line animate-spin text-2xl leading-none text-foreground-400"></i>}
          </div>
          <p className="max-w-sm font-label text-sm text-foreground-700">
            {onPhone ? "Another phone can scan this to do the verification there." : "Ask the person to scan this with their phone camera, or send them the link."} It works for this person only.
          </p>
        </>
      ) : (
        <button type="button" onClick={() => setShowQr(true)} className="font-label text-sm text-foreground-600 underline">
          Show QR code for another phone
        </button>
      )}

      <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
        <button type="button" onClick={copy} className={`button ${onPhone ? "button-dark" : "button-white"} justify-center`}>
          <i className={`${copied ? "ri-check-line" : "ri-file-copy-line"} text-base leading-none`}></i>
          {copied ? "Copied" : "Copy link"}
        </button>
        <Link to={`/sessions/${session.session_id}`} className="button button-dark justify-center">
          <i className="ri-file-list-3-line text-base leading-none"></i>Follow progress
        </Link>
        <button type="button" onClick={onAnother} className="button button-dark justify-center">
          <i className="ri-add-line text-base leading-none"></i>New verification
        </button>
      </div>
    </section>
  );
}
