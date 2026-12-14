import { useEffect, useState } from "react";
import type { SessionStatus } from "@/api/types";

interface ProcessingStageProps {
  status: SessionStatus;
  checkedAt: number | null;
  onRefresh: () => void;
}

const SLOW_AFTER_MS = 90_000;

/** Waiting while the server works. The page polls the session on its own; this only reassures. */
export default function ProcessingStage({ status, onRefresh }: ProcessingStageProps) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setSlow(false);
    const timer = window.setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [status]);

  const reading = status === "DOCUMENT_PROCESSING";
  return (
    <div className="flex flex-col items-center gap-3 py-8 text-center" role="status" aria-live="polite">
      <i className="ri-loader-4-line animate-spin text-3xl leading-none text-primary-500" aria-hidden="true"></i>
      <h2 className="font-heading text-lg font-semibold text-foreground-950">
        {reading ? "Checking your ID card…" : "Finishing up…"}
      </h2>
      <p className="max-w-sm font-label text-sm text-foreground-600">
        {reading ? "This usually takes under a minute. Keep this page open." : "Almost done. Keep this page open."}
      </p>
      {slow && (
        <button type="button" onClick={onRefresh}
                className="mt-2 inline-flex items-center gap-1 font-label text-sm text-primary-700 hover:underline">
          <i className="ri-refresh-line text-sm leading-none"></i>Taking longer than usual? Check again
        </button>
      )}
    </div>
  );
}
