import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, CameraOff, Plus, RefreshCw, ScanFace, Sparkles, Trash2, UserCheck, Volume2, VolumeX } from "lucide-react";
import { ApiError, get, post, put, upload } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { Alert, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, SimulatedBadge, Spinner, StatusBadge } from "../components/ui";
import { dateTime, humanize } from "../format";
import { useCamera } from "@/lib/useCamera";
import type { Environment } from "../types";

const BASE = "/api/partner/face-recognition";
const VOICE_KEY = "kyc-face-recognition-voice";

export type ResultStatus = "MATCHED" | "NO_MATCH" | "AMBIGUOUS" | "LIVENESS_FAILED" | "POOR_QUALITY" | "MANUAL_REVIEW" | "TECHNICAL_ERROR";

interface Capabilities {
  environment: Environment; available: boolean; reason_codes: string[];
  provider: { id: string; label: string; description: string };
  liveness_required: boolean; liveness_moves: number; session_timeout_seconds: number; identity_fields: string[];
  voice: { default_enabled: boolean; khmer_preferred: boolean; fallback_language: string };
  scenarios: { scenario: string; label: string; result_status: ResultStatus | null }[];
  result_statuses: { status: ResultStatus; message: string }[];
}
interface RecognitionSession {
  id: string; reference_id: string; environment: Environment; source: string; status: string; result_status: ResultStatus | null;
  message: string | null; reason_codes: string[]; challenge_steps: { step: string; instruction: string }[];
  quality: { accepted?: boolean; reason_codes?: string[] }; liveness: { result?: string; reason_codes?: string[]; accepted_uncalibrated?: boolean };
  name_check: { result: string; similarity?: number; review_required?: boolean; note?: string };
  identity: { full_name_km: string | null; full_name_en: string | null; kyc_reference: string; kyc_status: string; synthetic: boolean } | null;
  identity_withheld: boolean; kyc_status: string | null;
  announcement: { text_en: string; text_km: string | null; fallback_language: string; khmer_preferred: boolean } | null;
  provider: string; simulated: boolean; scenario: string | null; processing_ms: number; error_code: string | null; review_status: string;
  created_at: string; completed_at: string | null; expires_at: string;
}
interface Preview {
  state: "NO_FACE" | "MULTIPLE_FACES" | "POSITION_REQUIRED" | "QUALITY_INSUFFICIENT" | "FACE_DETECTED"; reason_codes: string[]; instructions: string[];
  movement?: { step: string; state: "DONE" | "HOLDING" | "KEEP_GOING" | "WRONG_DIRECTION" | "NOT_VISIBLE"; progress: number } | null;
}
interface HistoryRow {
  id: string; reference_id: string; environment: Environment; source: string; status: string; result_status: ResultStatus | null;
  reason_codes: string[]; provider: string; simulated: boolean; scenario: string | null; processing_ms: number;
  error_code: string | null; review_status: string; created_at: string; completed_at: string | null;
}
interface MockIdentity {
  id: string; kyc_reference: string; full_name_km: string; full_name_en: string | null; name_variants: string[]; kyc_status: string;
  enrollment_status: string; has_template: boolean; consent: { granted_at: string | null; withdrawn_at: string | null; purpose: string | null; notice_version: string | null };
  enrolled_at: string | null; enrollment_expires_at: string | null; revoked_at: string | null; deletion_requested_at: string | null; created_at: string;
}

/** The camera states the page can be in, in the order a person meets them. */
type Phase = "not_connected" | "permission" | "ready" | "detecting" | "face_detected" | "position" | "quality" | "liveness"
  | "searching" | "result" | "error";
const PHASE_TEXT: Record<Phase, string> = {
  not_connected: "Camera not connected", permission: "Waiting for camera permission", ready: "Camera ready",
  detecting: "Detecting face…", face_detected: "Face detected — hold still", position: "Adjust your position",
  quality: "Image quality is not good enough", liveness: "Liveness check in progress", searching: "Searching authorized identities…",
  result: "Done", error: "Technical error",
};
const RESULT_TONE: Record<ResultStatus, "success" | "warning" | "danger" | "info"> = {
  MATCHED: "success", NO_MATCH: "info", AMBIGUOUS: "warning", LIVENESS_FAILED: "danger", POOR_QUALITY: "warning",
  MANUAL_REVIEW: "warning", TECHNICAL_ERROR: "danger",
};
const RESULT_TITLE: Record<ResultStatus, string> = {
  MATCHED: "Identity matched", NO_MATCH: "Not found", AMBIGUOUS: "Multiple possible matches", LIVENESS_FAILED: "Liveness failed",
  POOR_QUALITY: "Poor image quality", MANUAL_REVIEW: "Manual review required", TECHNICAL_ERROR: "Technical error",
};
const STEP_HINT: Record<string, string> = {
  LOOK_STRAIGHT: "Look straight at the camera", TURN_LEFT: "Slowly turn your head to your left", TURN_RIGHT: "Slowly turn your head to your right",
  LOOK_UP: "Slowly tilt your chin up", LOOK_DOWN: "Slowly tilt your chin down",
};
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const errorText = (caught: unknown) => (caught as Error).message || "That did not work. Try again.";

/** Speaks the welcome line on this device only; nothing is recorded or sent anywhere. */
function announce(session: RecognitionSession) {
  const line = session.announcement;
  if (!line || session.result_status !== "MATCHED" || !("speechSynthesis" in window)) return;
  const synth = window.speechSynthesis;
  const voices = synth.getVoices();
  const khmer = voices.find((voice) => voice.lang.toLowerCase().startsWith("km"));
  let utterance: SpeechSynthesisUtterance | null = null;
  if (line.khmer_preferred && khmer && line.text_km) {
    utterance = new SpeechSynthesisUtterance(line.text_km);
    utterance.voice = khmer;
    utterance.lang = khmer.lang;
  } else if (line.fallback_language !== "none") {
    utterance = new SpeechSynthesisUtterance(line.fallback_language.startsWith("km") && line.text_km ? line.text_km : line.text_en);
    utterance.lang = line.fallback_language;
    const fallback = voices.find((voice) => voice.lang === line.fallback_language);
    if (fallback) utterance.voice = fallback;
  }
  if (!utterance) return;
  synth.cancel();
  synth.speak(utterance);
}

export function ResultCard({ session, onRetry }: { session: RecognitionSession; onRetry?: () => void }) {
  const status = session.result_status;
  if (!status) return null;
  const identity = session.identity;
  return (
    <div className="p-card p-card-pad p-stack" style={{ gap: 12 }} aria-live="polite">
      <div className="p-between">
        <div className="p-row"><StatusBadge status={status} />{session.simulated && <SimulatedBadge label="Simulated scenario" />}</div>
        <span className="p-small p-muted">Reference <strong>{session.reference_id}</strong></span>
      </div>
      <Alert tone={RESULT_TONE[status]} title={RESULT_TITLE[status]}>{session.message}</Alert>
      {status === "MATCHED" && identity && (
        <dl className="p-kv">
          <dt>Khmer name</dt><dd lang="km" style={{ fontSize: 18 }}>{identity.full_name_km ?? "—"}</dd>
          <dt>English name</dt><dd style={{ fontSize: 16, fontWeight: 600 }}>{identity.full_name_en ?? "—"}</dd>
          <dt>KYC reference</dt><dd>{identity.kyc_reference}</dd>
          <dt>KYC status</dt><dd><StatusBadge status={identity.kyc_status} /></dd>
          <dt>Match result</dt><dd>Face matched an authorized, consented enrollment</dd>
          <dt>Time</dt><dd>{dateTime(session.completed_at ?? session.created_at)}</dd>
        </dl>
      )}
      {status === "MATCHED" && session.identity_withheld && (
        <Alert tone="info" title="Identity details hidden">Your role may confirm that a match exists but may not see who it is.</Alert>
      )}
      {session.name_check.result !== "NOT_PROVIDED" && (
        <Alert tone={session.name_check.review_required ? "warning" : "info"} title={`Name check: ${humanize(session.name_check.result)}`}>
          {session.name_check.note}
        </Alert>
      )}
      {session.reason_codes.length > 0 && (
        <div className="p-tags">{session.reason_codes.map((code) => <span key={code} className="p-tag">{humanize(code)}</span>)}</div>
      )}
      {onRetry && <div><button className="p-btn" onClick={onRetry}><RefreshCw size={14} />Start again</button></div>}
    </div>
  );
}

function RecognizeTab({ capabilities, environment }: { capabilities: Capabilities; environment: Environment }) {
  const camera = useCamera("user");
  const [phase, setPhase] = useState<Phase>("not_connected");
  const [hint, setHint] = useState("");
  const [step, setStep] = useState<{ index: number; total: number; text: string } | null>(null);
  const [result, setResult] = useState<RecognitionSession | null>(null);
  const [error, setError] = useState("");
  const [claimedName, setClaimedName] = useState("");
  const [voice, setVoice] = useState(() => {
    const stored = localStorage.getItem(VOICE_KEY);
    return stored === null ? capabilities.voice.default_enabled : stored === "on";
  });
  const runRef = useRef(0);

  useEffect(() => {
    if (camera.state === "starting") setPhase("permission");
    else if (camera.state === "live") setPhase((current) => (current === "permission" || current === "not_connected" ? "ready" : current));
    else if (camera.state === "unavailable") setPhase("error");
    else if (camera.state === "idle") setPhase((current) => (current === "result" ? current : "not_connected"));
  }, [camera.state]);
  useEffect(() => () => { runRef.current += 1; window.speechSynthesis?.cancel(); }, []);

  const toggleVoice = () => {
    setVoice((current) => {
      localStorage.setItem(VOICE_KEY, current ? "off" : "on");
      if (current) window.speechSynthesis?.cancel();
      return !current;
    });
  };

  const finish = useCallback((session: RecognitionSession) => {
    setResult(session);
    setPhase("result");
    setStep(null);
    if (voice) announce(session);
  }, [voice]);

  const run = async () => {
    const run = ++runRef.current;
    const alive = () => run === runRef.current;
    setError("");
    setResult(null);
    try {
      const session = await post<RecognitionSession>(`${BASE}/sessions`, { environment, claimed_name: claimedName.trim() || null });
      // 1. Positioning: preview frames until two consecutive frames show one usable face.
      setPhase("detecting");
      let good = 0;
      const deadline = Date.now() + 45000;
      while (good < 2) {
        if (!alive()) return;
        if (Date.now() > deadline) throw new Error("No usable face was found in time. Check the lighting and try again.");
        const frame = await camera.grab(720, 0.85);
        if (!frame) { await sleep(300); continue; }
        const form = new FormData();
        form.append("frame", frame, "preview.jpg");
        const preview = await upload<Preview>(`${BASE}/sessions/${session.id}/preview?environment=${environment}`, form);
        if (!alive()) return;
        const instruction = preview.instructions[0] ?? preview.reason_codes[0];
        setHint(instruction ? humanize(instruction) : "");
        if (preview.state === "FACE_DETECTED") { good += 1; setPhase("face_detected"); }
        else {
          good = 0;
          setPhase(preview.state === "NO_FACE" ? "detecting" : preview.state === "QUALITY_INSUFFICIENT" ? "quality" : "position");
          if (preview.state === "MULTIPLE_FACES") setHint("Only one person may be in front of the camera.");
        }
        await sleep(450);
      }
      // 2. Active liveness: a few fresh frames per challenge step.
      setPhase("liveness");
      setHint("");
      const frames: { index: number; blob: Blob }[] = [];
      for (const [index, item] of session.challenge_steps.entries()) {
        if (!alive()) return;
        setStep({ index, total: session.challenge_steps.length, text: STEP_HINT[item.step] ?? item.instruction });
        if (index === 0) {
          // The person is already centred (checked above): three frontal frames are the baseline.
          await sleep(300);
          for (let taken = 0; taken < 3;) {
            if (!alive()) return;
            const frame = await camera.grabFresh(960, 0.9);
            if (frame) { frames.push({ index, blob: frame.blob }); taken += 1; }
            await sleep(150);
          }
          continue;
        }
        // Movement steps: wait until the server sees the movement in two frames in a row, so the
        // person can move at their own pace instead of racing a timer.
        const baseline = frames.filter((frame) => frame.index === 0).map((frame) => frame.blob);
        let held: Blob[] = [];
        const stepDeadline = Date.now() + 20000;
        while (held.length < 2) {
          if (!alive()) return;
          if (Date.now() > stepDeadline) throw new Error("The movement was not seen in time. Move your head slowly, keep your whole face visible, and try again.");
          const tick = Date.now();
          const frame = await camera.grabFresh(960, 0.9);
          if (!frame) { await sleep(200); continue; }
          const form = new FormData();
          form.append("frame", frame.blob, "frame.jpg");
          form.append("step", String(index));
          baseline.forEach((blob, i) => form.append("baseline", blob, `baseline-${i}.jpg`));
          const preview = await upload<Preview>(`${BASE}/sessions/${session.id}/preview?environment=${environment}`, form);
          if (!alive()) return;
          const movement = preview.movement;
          if (movement?.state === "DONE") {
            held = [...held, frame.blob];
            setHint(held.length < 2 ? "Movement seen. Hold it." : "");
          } else {
            held = [];
            setHint(movement?.state === "WRONG_DIRECTION" ? "Other way: follow the instruction."
              : movement?.state === "NOT_VISIBLE" ? humanize(preview.instructions[0] ?? preview.reason_codes[0] ?? "FACE_CAMERA")
              : movement && movement.progress > 0 ? "Keep going, slowly." : "");
          }
          await sleep(350 - (Date.now() - tick));
        }
        held.forEach((blob) => frames.push({ index, blob }));
      }
      if (!alive()) return;
      setStep(null);
      const form = new FormData();
      frames.forEach((frame, i) => form.append("frames", frame.blob, `frame-${i}.jpg`));
      form.append("steps", frames.map((frame) => frame.index).join(","));
      const captured = await upload<RecognitionSession>(`${BASE}/sessions/${session.id}/capture?environment=${environment}`, form);
      if (!alive()) return;
      if (captured.status === "COMPLETED") { finish(captured); return; }
      // 3. Search authorized identities.
      setPhase("searching");
      const decided = await post<RecognitionSession>(`${BASE}/sessions/${session.id}/verify?environment=${environment}`);
      if (alive()) finish(decided);
    } catch (caught) {
      if (!alive()) return;
      setStep(null);
      setPhase("error");
      setError(errorText(caught));
    }
  };

  const reset = () => {
    runRef.current += 1;
    window.speechSynthesis?.cancel();
    setResult(null);
    setError("");
    setHint("");
    setPhase(camera.state === "live" ? "ready" : "not_connected");
  };

  const busy = ["detecting", "face_detected", "position", "quality", "liveness", "searching"].includes(phase);
  return (
    <div className="p-grid p-grid-2" style={{ alignItems: "start" }}>
      <div className="p-card p-card-pad p-stack" style={{ gap: 12 }}>
        <div className="p-between">
          <strong>Camera</strong>
          <span className={`p-badge ${phase === "error" ? "danger" : phase === "result" || phase === "face_detected" ? "success" : busy ? "accent" : ""}`}>
            <span className="dot" />{PHASE_TEXT[phase]}
          </span>
        </div>
        <div style={{ position: "relative", aspectRatio: "4 / 3", background: "var(--p-raised)", borderRadius: 12, overflow: "hidden" }}>
          <video ref={camera.videoRef} playsInline muted aria-label="Camera preview"
                 style={{ width: "100%", height: "100%", objectFit: "cover", transform: "scaleX(-1)", display: camera.state === "live" ? "block" : "none" }} />
          {camera.state !== "live" && (
            <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", color: "var(--p-muted)" }}>
              <div style={{ textAlign: "center" }}><CameraOff size={36} /><p className="p-small">{camera.state === "starting" ? "Allow camera access in your browser." : "The camera is off."}</p></div>
            </div>
          )}
          {camera.state === "live" && (
            <div aria-hidden="true" style={{ position: "absolute", left: "50%", top: "50%", width: "46%", height: "68%", transform: "translate(-50%, -50%)",
              borderRadius: "50%", border: `3px solid ${phase === "face_detected" || phase === "liveness" ? "var(--p-success)" : phase === "position" || phase === "quality" ? "var(--p-warning)" : "rgba(255,255,255,.7)"}` }} />
          )}
          {step && (
            <div style={{ position: "absolute", left: 0, right: 0, bottom: 0, padding: 12, background: "rgba(0,0,0,.6)", color: "#fff", textAlign: "center" }} role="status">
              <div className="p-small">Step {step.index + 1} of {step.total}</div><strong>{step.text}</strong>
            </div>
          )}
        </div>
        {hint && busy && <Alert tone="warning">{hint}</Alert>}
        {camera.error && <Alert tone="danger" title="Camera">{camera.error}</Alert>}
        {error && <ErrorAlert error={error} />}
        <Field label="Claimed name" optional hint="Compared with the matched record separately. A similar name is never proof of identity.">
          <input className="p-input" value={claimedName} maxLength={200} onChange={(event) => setClaimedName(event.target.value)} disabled={busy} />
        </Field>
        <div className="p-row">
          {camera.state !== "live"
            ? <button className="p-btn primary" onClick={() => camera.start()} disabled={camera.state === "starting"}><Camera size={14} />Start camera</button>
            : <button className="p-btn" onClick={() => { reset(); camera.stop(); }}><CameraOff size={14} />Stop camera</button>}
          <button className="p-btn primary" disabled={camera.state !== "live" || busy || !capabilities.available} onClick={run}>
            {busy ? <Spinner /> : <ScanFace size={14} />}{busy ? "Working…" : "Recognize face"}
          </button>
          <button className="p-btn ghost" onClick={toggleVoice} aria-pressed={voice} title="Speak a welcome after a verified match">
            {voice ? <Volume2 size={14} /> : <VolumeX size={14} />}Voice {voice ? "on" : "off"}
          </button>
        </div>
        <p className="p-small p-muted">
          Frames are processed in memory and discarded. No photo, video or audio is stored. Provider: {capabilities.provider.label}.
        </p>
      </div>
      <div className="p-stack" style={{ gap: 12 }}>
        {result ? <ResultCard session={result} onRetry={reset} />
          : <Empty icon={<UserCheck size={32} />} title="No result yet">Start the camera, then select Recognize face. The person follows a short head-movement check.</Empty>}
      </div>
    </div>
  );
}

/** Sandbox scenarios: labelled simulated outcomes for every result path (also on the Testing playground). */
export function ScenarioRunner() {
  const capabilities = useAsync((signal) => get<Capabilities>(`${BASE}/capabilities`, { environment: "SANDBOX" }, signal), []);
  const [scenario, setScenario] = useState("ENROLLED_MATCH");
  const [claimedName, setClaimedName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<RecognitionSession | null>(null);
  const run = async () => {
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const session = await post<RecognitionSession>(`${BASE}/sessions`, { environment: "SANDBOX", scenario, claimed_name: claimedName.trim() || null });
      setResult(await post<RecognitionSession>(`${BASE}/sessions/${session.id}/verify?environment=SANDBOX`));
    } catch (caught) {
      setError(caught instanceof ApiError && caught.reasonCode ? `${errorText(caught)} (${caught.reasonCode})` : errorText(caught));
    } finally {
      setBusy(false);
    }
  };
  if (capabilities.loading && !capabilities.data) return <Loading />;
  if (capabilities.error) return <ErrorAlert error={capabilities.error} onRetry={capabilities.reload} />;
  return (
    <div className="p-grid p-grid-2" style={{ alignItems: "start" }}>
      <div className="p-card p-card-pad p-stack" style={{ gap: 12 }}>
        <strong>Face recognition scenario</strong>
        <p className="p-small p-muted">Simulated results use your sandbox mock identities only. They never reach production biometric records.</p>
        <Field label="Scenario" custom>
          <select className="p-input" value={scenario} onChange={(event) => setScenario(event.target.value)}>
            {capabilities.data?.scenarios.map((item) => (
              <option key={item.scenario} value={item.scenario}>{item.label} → {item.result_status ? humanize(item.result_status) : "HTTP 403"}</option>
            ))}
          </select>
        </Field>
        <Field label="Claimed name" optional><input className="p-input" value={claimedName} onChange={(event) => setClaimedName(event.target.value)} /></Field>
        <div><button className="p-btn primary" onClick={run} disabled={busy}>{busy ? <Spinner /> : <Sparkles size={14} />}Run scenario</button></div>
        {error && <Alert tone="danger" title="Request refused">{error}</Alert>}
      </div>
      {result ? <ResultCard session={result} /> : <Empty title="Pick a scenario">Each scenario returns the same response shape as the live API.</Empty>}
    </div>
  );
}

/** Previous recognition sessions; also shown as a tab of Verifications. */
export function FaceRecognitionHistory({ environment }: { environment: Environment }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const list = useAsync((signal) => get<{ items: HistoryRow[]; total: number; pages: number }>(`${BASE}/history`, {
    environment, page, page_size: 25, result_status: status || undefined, search: query || undefined,
  }, signal), [environment, page, status, query]);
  return (
    <div className="p-card">
      <div className="p-filters p-card-pad">
        <input className="p-input" placeholder="Reference (FR-…)" value={search} onChange={(event) => setSearch(event.target.value)}
               onKeyDown={(event) => { if (event.key === "Enter") { setPage(1); setQuery(search.trim()); } }} />
        <select className="p-input" value={status} onChange={(event) => { setPage(1); setStatus(event.target.value); }} aria-label="Result">
          <option value="">Any result</option>
          {Object.keys(RESULT_TITLE).map((key) => <option key={key} value={key}>{humanize(key)}</option>)}
        </select>
        <button className="p-btn" onClick={() => { setPage(1); setQuery(search.trim()); }}>Search</button>
      </div>
      {list.error ? <ErrorAlert error={list.error} onRetry={list.reload} /> : !list.data ? <Loading /> : list.data.items.length === 0
        ? <Empty title="No face recognition requests yet">Requests from the camera page, the playground and the API appear here.</Empty> : (
          <>
            <div className="p-table-wrap"><table className="p-table">
              <thead><tr><th>Reference</th><th>Result</th><th>Source</th><th>Reasons</th><th>Duration</th><th>Review</th><th>Time</th></tr></thead>
              <tbody>{list.data.items.map((row) => (
                <tr key={row.id}>
                  <td><strong>{row.reference_id}</strong>{row.simulated && <> <SimulatedBadge /></>}</td>
                  <td><StatusBadge status={row.result_status ?? row.status} /></td>
                  <td>{humanize(row.source)}</td>
                  <td className="p-small">{row.reason_codes.slice(0, 3).map(humanize).join(", ") || "—"}</td>
                  <td>{row.processing_ms ? `${row.processing_ms} ms` : "—"}</td>
                  <td>{row.review_status === "NONE" ? "—" : <StatusBadge status={row.review_status} />}</td>
                  <td>{dateTime(row.created_at)}</td>
                </tr>
              ))}</tbody>
            </table></div>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} onPage={setPage} />
          </>
        )}
    </div>
  );
}

const EMPTY_IDENTITY = { kyc_reference: "", full_name_km: "", full_name_en: "", name_variants: "", kyc_status: "VERIFIED", synthetic_data_confirmed: false };

function EnrollModal({ identity, notice, onClose, onDone }: { identity: MockIdentity; notice: string; onClose: () => void; onDone: () => void }) {
  const camera = useCamera("user");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { camera.start(); }, [camera.start]); // eslint-disable-line react-hooks/exhaustive-deps
  const enroll = async () => {
    setBusy(true);
    setError("");
    try {
      const form = new FormData();
      for (let i = 0; i < 3; i++) {
        const frame = await camera.grabFresh(960, 0.9);
        if (frame) form.append("frames", frame.blob, `enroll-${i}.jpg`);
        await sleep(250);
      }
      if (!form.has("frames")) throw new Error("The camera did not provide a picture. Try again.");
      form.append("consent", String(consent));
      form.append("notice_version", notice);
      await upload(`${BASE}/identities/${identity.id}/enroll`, form);
      camera.stop();
      onDone();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={`Enroll test face for ${identity.full_name_en ?? identity.full_name_km}`} onClose={() => { camera.stop(); onClose(); }}
           footer={<><button className="p-btn" onClick={() => { camera.stop(); onClose(); }}>Cancel</button>
             <button className="p-btn primary" disabled={!consent || busy || camera.state !== "live"} onClick={enroll}>{busy && <Spinner />}Capture and enroll</button></>}>
      <div className="p-stack" style={{ gap: 12 }}>
        <Alert tone="warning" title="Sandbox test data">Enroll only your own face or a colleague who agreed to it. Never enroll a real customer in the sandbox.</Alert>
        <div style={{ aspectRatio: "4 / 3", background: "var(--p-raised)", borderRadius: 12, overflow: "hidden" }}>
          <video ref={camera.videoRef} playsInline muted style={{ width: "100%", height: "100%", objectFit: "cover", transform: "scaleX(-1)" }} />
        </div>
        {camera.error && <Alert tone="danger">{camera.error}</Alert>}
        <label className="p-check">
          <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
          <span>The person shown agrees that an encrypted face template is created and used only for sandbox face recognition testing.
            They can withdraw this at any time, which deletes the template. (Notice {notice})</span>
        </label>
        {error && <ErrorAlert error={error} />}
      </div>
    </Modal>
  );
}

function IdentitiesTab() {
  const { can } = usePortal();
  const list = useAsync((signal) => get<{ items: MockIdentity[]; notice_version: string }>(`${BASE}/identities`, undefined, signal), []);
  const [editing, setEditing] = useState<{ id?: string; values: typeof EMPTY_IDENTITY } | null>(null);
  const [enrolling, setEnrolling] = useState<MockIdentity | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const manage = can("face_recognition:enroll");
  const act = async (work: () => Promise<unknown>, done: string) => {
    setError("");
    try {
      await work();
      setNotice(done);
      list.reload();
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  const save = () => editing && act(async () => {
    const body = { ...editing.values, full_name_en: editing.values.full_name_en || null,
      name_variants: editing.values.name_variants.split(",").map((value) => value.trim()).filter(Boolean) };
    if (editing.id) await put(`${BASE}/identities/${editing.id}`, body);
    else await post(`${BASE}/identities`, body);
    setEditing(null);
  }, "Mock identity saved.");
  const field = (name: keyof typeof EMPTY_IDENTITY) => (event: { target: { value: string } }) =>
    setEditing((current) => current && { ...current, values: { ...current.values, [name]: event.target.value } });
  return (
    <div className="p-stack" style={{ gap: 12 }}>
      <Alert tone="info" title="Sandbox mock KYC identities">
        These fictional records stand in for verified KYC profiles. A face is searched only after it is enrolled with explicit consent, the
        KYC status is verified and the enrollment is not revoked. Production uses the platform's consented face enrollments, never these.
      </Alert>
      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <ErrorAlert error={error} />}
      {manage && (
        <div className="p-row">
          <button className="p-btn primary" onClick={() => setEditing({ values: { ...EMPTY_IDENTITY } })}><Plus size={14} />Add mock identity</button>
          <button className="p-btn" onClick={() => act(() => post(`${BASE}/identities/seed`), "Sample identities added.")}><Sparkles size={14} />Add sample identities</button>
        </div>
      )}
      <div className="p-card">
        {list.error ? <ErrorAlert error={list.error} onRetry={list.reload} /> : !list.data ? <Loading /> : list.data.items.length === 0
          ? <Empty title="No mock identities">Add sample identities such as Sok Dara (សុខ ដារា) to start testing.</Empty> : (
            <div className="p-table-wrap"><table className="p-table">
              <thead><tr><th>KYC reference</th><th>Name</th><th>KYC status</th><th>Enrollment</th><th>Consent</th><th /></tr></thead>
              <tbody>{list.data.items.map((row) => (
                <tr key={row.id}>
                  <td><strong>{row.kyc_reference}</strong></td>
                  <td><div lang="km">{row.full_name_km}</div><div className="p-small p-muted">{row.full_name_en}</div></td>
                  <td><StatusBadge status={row.kyc_status} /></td>
                  <td><StatusBadge status={row.enrollment_status} />{row.enrolled_at && <div className="p-small p-muted">{dateTime(row.enrolled_at)}</div>}</td>
                  <td className="p-small">{row.consent.withdrawn_at ? `Withdrawn ${dateTime(row.consent.withdrawn_at)}` : row.consent.granted_at ? `Given ${dateTime(row.consent.granted_at)}` : "—"}</td>
                  <td>{manage && !["DELETION_REQUESTED", "DELETED"].includes(row.enrollment_status) && (
                    <div className="p-row" style={{ justifyContent: "flex-end" }}>
                      <button className="p-btn small" onClick={() => setEditing({ id: row.id, values: { kyc_reference: row.kyc_reference, full_name_km: row.full_name_km,
                        full_name_en: row.full_name_en ?? "", name_variants: row.name_variants.join(", "), kyc_status: row.kyc_status, synthetic_data_confirmed: true } })}>Edit</button>
                      {row.kyc_status === "VERIFIED" && <button className="p-btn small" onClick={() => setEnrolling(row)}><Camera size={13} />{row.has_template ? "Re-enroll" : "Enroll face"}</button>}
                      {row.has_template && <button className="p-btn small" onClick={() => act(() => post(`${BASE}/identities/${row.id}/revoke`, { reason: "CONSENT_WITHDRAWN" }), "Enrollment revoked and template deleted.")}>Revoke</button>}
                      <button className="p-btn small danger" onClick={() => act(() => post(`${BASE}/identities/${row.id}/deletion-request`), "Deletion requested. The template was removed immediately.")}><Trash2 size={13} />Request deletion</button>
                    </div>
                  )}</td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
      </div>
      {editing && (
        <Modal title={editing.id ? "Edit mock identity" : "Add mock identity"} onClose={() => setEditing(null)}
               footer={<><button className="p-btn" onClick={() => setEditing(null)}>Cancel</button><button className="p-btn primary" onClick={save}>Save</button></>}>
          <div className="p-form-grid">
            <Field label="KYC reference" required><input className="p-input" value={editing.values.kyc_reference} onChange={field("kyc_reference")} /></Field>
            <Field label="KYC status" custom>
              <select className="p-input" value={editing.values.kyc_status} onChange={field("kyc_status")}>
                <option value="VERIFIED">Verified</option><option value="PENDING">Pending</option><option value="REJECTED">Rejected</option>
              </select>
            </Field>
            <Field label="Khmer name" required><input className="p-input" lang="km" value={editing.values.full_name_km} onChange={field("full_name_km")} /></Field>
            <Field label="English name" optional><input className="p-input" value={editing.values.full_name_en} onChange={field("full_name_en")} /></Field>
            <Field label="Other spellings" optional full hint="Comma separated, e.g. SOK DARA, Dara Sok"><input className="p-input" value={editing.values.name_variants} onChange={field("name_variants")} /></Field>
            <label className="p-check" style={{ gridColumn: "1 / -1" }}>
              <input type="checkbox" checked={editing.values.synthetic_data_confirmed}
                     onChange={(event) => setEditing((current) => current && { ...current, values: { ...current.values, synthetic_data_confirmed: event.target.checked } })} />
              <span>This is a fictional person, not a real customer.</span>
            </label>
          </div>
        </Modal>
      )}
      {enrolling && list.data && (
        <EnrollModal identity={enrolling} notice={list.data.notice_version} onClose={() => setEnrolling(null)}
                     onDone={() => { setEnrolling(null); setNotice("Face enrolled. The template is encrypted; no photo was kept."); list.reload(); }} />
      )}
    </div>
  );
}

export default function FaceRecognitionPage() {
  const { environment } = usePortal();
  type Tab = "recognize" | "identities" | "scenarios" | "history";
  const [tab, setTab] = useState<Tab>("recognize");
  const capabilities = useAsync((signal) => get<Capabilities>(`${BASE}/capabilities`, { environment }, signal), [environment]);
  const tabs: [Tab, string][] = [["recognize", "Recognize"], ["history", "History"],
    ...(environment === "SANDBOX" ? [["identities", "Mock identities"], ["scenarios", "Test scenarios"]] as [Tab, string][] : [])];
  return (
    <div className="p-stack" style={{ gap: 16 }}>
      <PageHead title="Face recognition" description={<>Identify a consenting person against authorized KYC records in the <EnvBadge environment={environment} /> environment.</>} />
      {capabilities.error && <ErrorAlert error={capabilities.error} onRetry={capabilities.reload} />}
      {capabilities.data && !capabilities.data.available && (
        <Alert tone="warning" title="Face recognition is not available here">
          {capabilities.data.reason_codes.map(humanize).join(", ") || "Not enabled."}
          {environment === "PRODUCTION" && " Production recognition needs platform approval; use the sandbox meanwhile."}
        </Alert>
      )}
      <div className="p-tabs" role="tablist">
        {tabs.map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>
      {!capabilities.data ? <Loading /> : tab === "recognize" ? <RecognizeTab key={environment} capabilities={capabilities.data} environment={environment} />
        : tab === "history" ? <FaceRecognitionHistory environment={environment} />
        : tab === "identities" && environment === "SANDBOX" ? <IdentitiesTab />
        : environment === "SANDBOX" ? <ScenarioRunner /> : null}
    </div>
  );
}
