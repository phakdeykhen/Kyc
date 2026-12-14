import { useEffect, useState } from "react";
import QRCode from "qrcode";
import type { Client } from "@/api/client";
import { applicantLink } from "@/pages/verify/applicantLink";

interface ContinueOnPhoneProps {
  credential: Client;
  sessionId: string;
  /** Called every few seconds while the QR is open, so this page follows the phone's progress. */
  onPoll: () => void;
}

const POLL_MS = 4000;

/** True on computers (mouse or trackpad); phones and tablets already have a good camera in hand. */
export function prefersPhoneHandoff(): boolean {
  try {
    return window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  } catch {
    return false;
  }
}

/**
 * The same verification link as a QR code, drawn in the browser (nothing is sent anywhere).
 * It carries this session's capture token, exactly like the link the person was sent.
 */
export default function ContinueOnPhone({ credential, sessionId, onPoll }: ContinueOnPhoneProps) {
  const [open, setOpen] = useState(false);
  const [image, setImage] = useState("");

  useEffect(() => {
    if (!open || credential.kind !== "client") return;
    const link = applicantLink(sessionId, credential.organizationId, credential.token);
    let cancelled = false;
    QRCode.toDataURL(link, { margin: 1, width: 240, errorCorrectionLevel: "M" })
      .then((url) => { if (!cancelled) setImage(url); })
      .catch(() => { if (!cancelled) setImage(""); });
    const timer = window.setInterval(onPoll, POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [open, credential, sessionId, onPoll]);

  if (credential.kind !== "client") return null;

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} data-testid="continue-on-phone"
              className="mb-4 flex w-full items-center gap-3 rounded-lg border border-background-200 bg-background-50 px-4 py-3 text-left transition-colors hover:bg-background-100">
        <i className="ri-qr-code-line text-2xl leading-none text-primary-600" aria-hidden="true"></i>
        <span className="flex-1">
          <span className="block font-label text-sm font-medium text-foreground-950">Continue on your phone</span>
          <span className="block font-label text-xs text-foreground-600">A phone camera takes sharper ID card photos. Scan a QR code to switch.</span>
        </span>
        <i className="ri-arrow-right-s-line text-lg leading-none text-foreground-400" aria-hidden="true"></i>
      </button>
    );
  }

  return (
    <div className="mb-4 flex flex-col items-center gap-3 rounded-lg border border-background-200 bg-background-50 p-5 text-center sm:flex-row sm:text-left"
         data-testid="continue-on-phone-qr">
      <div className="flex h-[184px] w-[184px] shrink-0 items-center justify-center rounded-md bg-white p-2">
        {image ? <img src={image} alt="QR code to continue this verification on your phone" className="h-full w-full" />
          : <i className="ri-loader-4-line animate-spin text-2xl leading-none text-foreground-400"></i>}
      </div>
      <div className="flex flex-col gap-2">
        <p className="font-heading text-base font-semibold text-foreground-950">Scan with your phone camera</p>
        <ol className="list-decimal space-y-1 pl-5 text-left font-label text-sm text-foreground-700">
          <li>Open the camera app and point it at the code.</li>
          <li>Tap the link and finish the steps on your phone.</li>
          <li>This page updates by itself when you are done.</li>
        </ol>
        <p className="font-label text-xs text-foreground-500">Do not share this code: it opens your verification.</p>
        <button type="button" onClick={() => setOpen(false)}
                className="self-center font-label text-sm text-primary-700 hover:underline sm:self-start">
          Use this computer instead
        </button>
      </div>
    </div>
  );
}
