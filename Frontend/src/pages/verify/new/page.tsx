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

// What staff actually send. Other document types stay available to partner systems through the API.
const DOCUMENTS: { type: DocumentTypeCode; country: string; label: string; note: string; icon: string }[] = [
  { type: "KH_NATIONAL_ID", country: "KH", label: "Cambodia National ID", note: "Front and back of the card", icon: "ri-bank-card-line" },
  { type: "KH_PASSPORT", country: "KH", label: "Cambodia Passport", note: "Photo page", icon: "ri-book-2-line" },
];

const CHECKS: { level: VerificationLevel; label: string; note: string }[] = [
  { level: "DOCUMENT_FACE_LIVENESS", label: "ID card + selfie + live face", note: "Recommended. About 2 minutes." },
  { level: "DOCUMENT_FACE", label: "ID card + selfie", note: "No head movement step." },
  { level: "DOCUMENT_ONLY", label: "ID card only", note: "No face check." },
];

const option = (active: boolean) =>
  `flex w-full items-start gap-3 rounded-lg border p-4 text-left transition-colors ${active ? "border-primary-400 bg-primary-50" : "border-background-200 hover:bg-background-100"}`;
const radio = (active: boolean) =>
  `mt-0.5 shrink-0 text-lg leading-none ${active ? "ri-radio-button-fill text-primary-600" : "ri-checkbox-blank-circle-line text-foreground-300"}`;

export default function NewVerification() {
  const { credential, profile, signOut } = useReviewer();
  const [documentType, setDocumentType] = useState<DocumentTypeCode>("KH_NATIONAL_ID");
  const [level, setLevel] = useState<VerificationLevel>("DOCUMENT_FACE_LIVENESS");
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
    const document = DOCUMENTS.find((item) => item.type === documentType)!;
    setBusy(true);
    setError("");
    try {
      const result = await reviewApi.createLink(credential, {
        user_id: reference.trim(), country: document.country, expected_document_type: document.type, verification_level: level,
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
                         className="mt-2 w-full rounded-md border border-background-300 bg-background-50 px-3 py-3 font-label text-base text-foreground-900 outline-none placeholder:text-foreground-400 focus:border-primary-400 focus:ring-2 focus:ring-primary-100" />
                  <p className="mt-1.5 font-label text-xs text-foreground-500">Use an ID from your own system, not the person's name.</p>
                </fieldset>

                <fieldset>
                  <legend className="font-heading text-sm font-semibold text-foreground-950">Document</legend>
                  <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {DOCUMENTS.map((item) => (
                      <button key={item.type} type="button" onClick={() => setDocumentType(item.type)} className={option(documentType === item.type)}
                              aria-pressed={documentType === item.type}>
                        <i className={radio(documentType === item.type)} aria-hidden="true"></i>
                        <span>
                          <span className="block font-label text-sm font-medium text-foreground-950">{item.label}</span>
                          <span className="block font-label text-xs text-foreground-500">{item.note}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </fieldset>

                <fieldset>
                  <legend className="font-heading text-sm font-semibold text-foreground-950">Checks</legend>
                  <div className="mt-2 flex flex-col gap-2">
                    {CHECKS.map((item) => (
                      <button key={item.level} type="button" onClick={() => setLevel(item.level)} className={option(level === item.level)}
                              aria-pressed={level === item.level}>
                        <i className={radio(level === item.level)} aria-hidden="true"></i>
                        <span>
                          <span className="block font-label text-sm font-medium text-foreground-950">{item.label}</span>
                          <span className="block font-label text-xs text-foreground-500">{item.note}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </fieldset>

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

      <div className="flex h-[232px] w-[232px] items-center justify-center rounded-lg bg-white p-3">
        {qr ? <img src={qr} alt="QR code of the verification link" className="h-full w-full" />
          : <i className="ri-loader-4-line animate-spin text-2xl leading-none text-foreground-400"></i>}
      </div>
      <p className="max-w-sm font-label text-sm text-foreground-700">
        Ask the person to scan this with their phone camera, or send them the link. It works for this person only.
      </p>

      <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
        <button type="button" onClick={copy} className="button button-white justify-center">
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
