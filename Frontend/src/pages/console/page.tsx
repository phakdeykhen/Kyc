import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Plus, RefreshCw } from "lucide-react";
import AppHeader from "@/components/feature/AppHeader";
import StaffFooter from "@/components/feature/StaffFooter";
import StatCard from "@/pages/console/components/StatCard";
import SessionsTable from "@/pages/console/components/SessionsTable";
import { ApiError } from "@/api/http";
import { reviewApi } from "@/api/review";
import type { QueueItem, SessionList, SessionStatus } from "@/api/types";
import { useReviewer } from "@/auth/useStaffAuth";
import { countryFlag, documentLabel } from "@/lib/catalog";
import { humanize } from "@/pages/review/format";

const IN_PROGRESS: SessionStatus[] = [
  "CREATED", "DOCUMENT_REQUIRED", "DOCUMENT_PROCESSING", "SELFIE_REQUIRED", "LIVENESS_REQUIRED", "NFC_REQUIRED", "PROCESSING",
];
const REFRESH_MS = 30000;

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

function waited(minutes: number): string {
  if (minutes < 60) return `${Math.max(1, Math.round(minutes))} min`;
  if (minutes < 60 * 24) return `${Math.round(minutes / 60)} h`;
  return `${Math.round(minutes / 60 / 24)} d`;
}

/** The staff home: what needs me now, then what is in flight. */
export default function ConsoleHome() {
  const { credential, profile, signOut } = useReviewer();
  const [sessions, setSessions] = useState<SessionList | null>(null);
  const [queue, setQueue] = useState<{ total: number; items: QueueItem[] } | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [sessionPage, queuePage] = await Promise.all([
        reviewApi.sessions(credential, { limit: 100 }),
        reviewApi.queue(credential, { limit: 100 }),
      ]);
      setSessions(sessionPage);
      setQueue({ total: queuePage.total, items: queuePage.items });
      setError("");
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) return signOut();
      setError((caught as Error).message);
    } finally {
      setLoading(false);
    }
  }, [credential, signOut]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const counts = sessions?.counts;
  const inProgress = counts ? IN_PROGRESS.reduce((sum, status) => sum + (counts[status] ?? 0), 0) : null;
  const canCreate = profile.role !== "AUDITOR";
  const waiting = queue?.items.slice(0, 5) ?? [];

  return (
    <div className="flex min-h-screen flex-col bg-background-50">
      <AppHeader />

      <main className="mx-auto w-full max-w-[1200px] flex-1 px-4 py-6 md:px-6 md:py-8">
        <section className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="font-heading text-2xl font-semibold tracking-tight text-foreground-950 md:text-3xl">
              {greeting()}, {profile.display_name}
            </h1>
            <p className="mt-1 font-label text-sm text-foreground-600">
              {queue === null ? "Loading…" : queue.total === 0 ? "Nothing is waiting for review."
                : `${queue.total} ${queue.total === 1 ? "case is" : "cases are"} waiting for review.`}
            </p>
          </div>
          <div className="flex gap-2">
            <button type="button" onClick={load} disabled={loading} aria-label="Refresh"
                    className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-background-300 text-foreground-700 transition-colors hover:bg-background-100">
              <RefreshCw size={15} className={loading ? "animate-spin" : ""} />
            </button>
            {canCreate && (
              <Link to="/verify/new" className="button button-white"><Plus size={16} />New verification</Link>
            )}
          </div>
        </section>

        {error && (
          <div role="alert" className="mt-4 flex items-center justify-between gap-3 rounded-md border border-accent-200 bg-accent-50 px-4 py-3 font-label text-sm text-accent-800">
            <span>{error}</span>
            <button type="button" onClick={load} className="underline">Try again</button>
          </div>
        )}

        <section className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-4 md:gap-4">
          <StatCard label="Needs review" value={queue?.total ?? null} note="waiting for a reviewer" icon="ri-eye-line" tone="accent" />
          <StatCard label="In progress" value={inProgress} note="person still completing steps" icon="ri-loader-4-line" tone="secondary" />
          <StatCard label="Verified" value={counts?.VERIFIED ?? null} icon="ri-verified-badge-line" tone="primary" />
          <StatCard label="Rejected" value={counts?.REJECTED ?? null} icon="ri-close-circle-line" tone="secondary" />
        </section>

        <section className="mt-6 rounded-lg border border-background-200 bg-background-50">
          <div className="flex items-center justify-between gap-3 border-b border-background-200 px-4 py-3.5 md:px-5">
            <h2 className="font-heading text-base font-semibold text-foreground-950">Needs your review</h2>
            <Link to="/review" className="inline-flex items-center gap-1 font-label text-sm text-foreground-600 hover:text-foreground-950">
              Open queue<ArrowRight size={14} />
            </Link>
          </div>
          {queue === null ? (
            <p className="px-5 py-6 font-label text-sm text-foreground-500">Loading…</p>
          ) : waiting.length === 0 ? (
            <div className="flex items-center gap-3 px-5 py-6 font-label text-sm text-foreground-600">
              <i className="ri-checkbox-circle-line text-xl leading-none text-primary-500" aria-hidden="true"></i>
              All caught up. New cases appear here automatically.
            </div>
          ) : (
            <ul className="divide-y divide-background-200">
              {waiting.map((item) => (
                <li key={item.session_id}>
                  <Link to={`/review/${item.session_id}`}
                        className="flex items-center gap-3 px-4 py-3.5 transition-colors hover:bg-background-100 md:px-5">
                    <span className="text-xl leading-none">{countryFlag(item.country)}</span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-label text-sm font-medium text-foreground-950">{documentLabel(item.expected_document_type)}</div>
                      <div className="mt-0.5 truncate font-label text-xs text-foreground-500">
                        {item.high_signals.length > 0 ? `${item.high_signals.length} high-risk signal${item.high_signals.length > 1 ? "s" : ""} · ` : ""}
                        {item.reason_codes.slice(0, 2).map(humanize).join(" · ") || "Needs a person to check"}
                      </div>
                    </div>
                    <span className="shrink-0 font-label text-xs text-foreground-500">waiting {waited(item.waiting_minutes)}</span>
                    <ArrowRight size={15} className="shrink-0 text-foreground-400" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="mt-6">
          <SessionsTable items={sessions ? sessions.items.slice(0, 10) : null} total={sessions?.total ?? null} />
        </section>
      </main>

      <StaffFooter />
    </div>
  );
}
