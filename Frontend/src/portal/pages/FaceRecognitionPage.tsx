import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, CameraOff, Plus, RefreshCw, ScanFace, Sparkles, Trash2, UserCheck, Volume2, VolumeX } from "lucide-react";
import { ApiError, get, post, put, upload } from "../api";
import { usePortal } from "../usePortal";
import { useAsync } from "../useAsync";
import { Alert, Empty, EnvBadge, ErrorAlert, Field, Loading, Modal, PageHead, Pagination, SimulatedBadge, Spinner, StatusBadge } from "../components/ui";
import { dateTime, humanize } from "../format";
import { useCamera } from "@/lib/useCamera";
import { useFaceDetector, type FaceBox, type FaceFit } from "@/lib/useFaceDetector";
import NoCoveringIcons from "@/components/feature/NoCoveringIcons";
import type { Environment } from "../types";

const BASE = "/api/partner/face-recognition";
const VOICE_KEY = "kyc-face-recognition-voice";
const AUTO_KEY = "kyc-face-recognition-auto";
// Automatic (front desk) mode: how long a result stays up at least, and how long a person who stays in
// front of the camera keeps their result before they are checked again.
const AUTO_RESULT_MS = 4000;
const AUTO_STAY_MS = 30000;

export type ResultStatus = "MATCHED" | "NO_MATCH" | "AMBIGUOUS" | "LIVENESS_FAILED" | "POOR_QUALITY" | "MANUAL_REVIEW" | "TECHNICAL_ERROR";

interface Capabilities {
  environment: Environment; available: boolean; reason_codes: string[];
  provider: { id: string; label: string; description: string };
  liveness_required: boolean; liveness_moves: number; session_timeout_seconds: number; identity_fields: string[];
  voice: { default_enabled: boolean; khmer_preferred: boolean; fallback_language: string; neural?: boolean };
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
  created_at: string; completed_at: string | null; expires_at: string; check_mode?: "LIVENESS" | "QUICK";
}
interface Preview {
  state: "NO_FACE" | "MULTIPLE_FACES" | "POSITION_REQUIRED" | "QUALITY_INSUFFICIENT" | "FACE_DETECTED"; reason_codes: string[]; instructions: string[];
  movement?: { step: string; state: "DONE" | "HOLDING" | "KEEP_GOING" | "WRONG_DIRECTION" | "NOT_VISIBLE"; progress: number;
    baseline_pose?: number[] | null } | null;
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
  from_kyc?: boolean;
}

/** The camera states the page can be in, in the order a person meets them. */
type Phase = "not_connected" | "permission" | "ready" | "waiting" | "detecting" | "face_detected" | "position" | "quality" | "liveness"
  | "searching" | "result" | "error";
const PHASE_TEXT: Record<Phase, string> = {
  not_connected: "Camera not connected", permission: "Waiting for camera permission", ready: "Camera ready",
  waiting: "Waiting for the next person",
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
const FIT_HINT: Record<FaceFit, string> = {
  none: "", multiple: "Only one person may be in front of the camera.", far: "Move a little closer.",
  near: "Move back a little.", off_center: "Center your face in the oval.", good: "",
};
// A face held still this long in the browser is checked once by the server, then the check starts.
const STEADY_MS = 300;

/** Live boxes over the mirrored, object-fit: cover preview (same placement as the oval). */
function FaceBoxes({ faces, video, good }: { faces: FaceBox[]; video: HTMLVideoElement | null; good: boolean }) {
  if (!video?.videoWidth || faces.length === 0) return null;
  const box = video.getBoundingClientRect();
  const videoAspect = video.videoWidth / video.videoHeight, boxAspect = box.width / (box.height || 1);
  // Cover crops the longer side: map frame fractions to container fractions.
  const sx = videoAspect > boxAspect ? videoAspect / boxAspect : 1, sy = videoAspect > boxAspect ? 1 : boxAspect / videoAspect;
  return (
    <>
      {faces.map((face, i) => {
        const left = (1 - face.x - face.width - 0.5) * sx + 0.5, top = (face.y - 0.5) * sy + 0.5;
        return (
          <div key={i} aria-hidden="true" style={{ position: "absolute", left: `${left * 100}%`, top: `${top * 100}%`,
            width: `${face.width * sx * 100}%`, height: `${face.height * sy * 100}%`, borderRadius: 8, pointerEvents: "none",
            border: `2px solid ${good ? "var(--p-success)" : "var(--p-warning)"}`, boxShadow: "0 0 0 1px rgba(0,0,0,.25)",
            transition: "left 60ms linear, top 60ms linear, width 60ms linear, height 60ms linear" }} />
        );
      })}
    </>
  );
}

/** A tiny grey thumbnail of the current video frame, kept in the browser. Comparing two of them tells
 *  whether anything moved, so an empty room needs no server calls. */
function thumbnail(video: HTMLVideoElement | null, canvas: HTMLCanvasElement): Uint8Array | null {
  if (!video || video.readyState < 2 || !video.videoWidth) return null;
  canvas.width = 32;
  canvas.height = 24;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return null;
  context.drawImage(video, 0, 0, 32, 24);
  const { data } = context.getImageData(0, 0, 32, 24);
  const grey = new Uint8Array(32 * 24);
  for (let i = 0; i < grey.length; i += 1) grey[i] = (data[i * 4] * 3 + data[i * 4 + 1] * 6 + data[i * 4 + 2]) / 10;
  return grey;
}
/** Share of thumbnail pixels that changed noticeably (0 to 1). */
function changed(a: Uint8Array, b: Uint8Array): number {
  let count = 0;
  for (let i = 0; i < a.length; i += 1) if (Math.abs(a[i] - b[i]) > 18) count += 1;
  return count / a.length;
}
const errorText = (caught: unknown) => (caught as Error).message || "That did not work. Try again.";

let playing: HTMLAudioElement | null = null;
let chimeContext: AudioContext | null = null;

/** Stops any welcome that is still speaking. */
function silence() {
  window.speechSynthesis?.cancel();
  if (playing) { playing.pause(); playing = null; }
}

/** A soft two-note "ding-dong" before the welcome, like a shop door chime. Returns its length in ms. */
function chime(): number {
  try {
    const context = chimeContext ?? (chimeContext = new AudioContext());
    if (context.state === "suspended") void context.resume();
    const begin = context.currentTime + 0.02;
    [[1318.5, 0], [987.8, 0.28]].forEach(([frequency, offset]) => {
      const tone = context.createOscillator(), gain = context.createGain();
      tone.type = "sine";
      tone.frequency.value = frequency;
      gain.gain.setValueAtTime(0.0001, begin + offset);
      gain.gain.exponentialRampToValueAtTime(0.22, begin + offset + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, begin + offset + 0.9);
      tone.connect(gain).connect(context.destination);
      tone.start(begin + offset);
      tone.stop(begin + offset + 0.95);
    });
    return 650;
  } catch {
    return 0;
  }
}

/** The device voice (fallback when the server voice is not installed, does not answer, or for English). */
function speakOnDevice(line: NonNullable<RecognitionSession["announcement"]>) {
  if (!("speechSynthesis" in window)) return;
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
  utterance.rate = 0.95;
  synth.cancel();
  synth.speak(utterance);
}

/** The Khmer welcome spoken by the server's own voice model for this session, or null when it is not available. */
async function neuralWelcome(session: RecognitionSession): Promise<HTMLAudioElement | null> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 6000);
  try {
    const response = await fetch(`${BASE}/sessions/${session.id}/greeting?environment=${session.environment}`,
      { credentials: "same-origin", signal: controller.signal });
    if (!response.ok) return null;
    const audio = new Audio(URL.createObjectURL(await response.blob()));
    audio.addEventListener("ended", () => URL.revokeObjectURL(audio.src), { once: true });
    return audio;
  } catch {
    return null;
  } finally {
    window.clearTimeout(timer);
  }
}

/** Welcomes the person like a shop MC: a chime, then a warm line (time-of-day greeting, polite title,
 *  name, shop name) in the server's Khmer voice, or the device voice when that is not available. A matched
 *  (KYC-verified) person is welcomed by name; with `everyone` (automatic / shop mode) anyone else who
 *  is not found gets a plain shop welcome with no name. */
async function announce(session: RecognitionSession, voice: Capabilities["voice"], everyone: boolean) {
  const generic = everyone && session.result_status === "NO_MATCH"
    ? { text_en: "Welcome.", text_km: "សូមស្វាគមន៍", fallback_language: voice.fallback_language, khmer_preferred: voice.khmer_preferred }
    : null;
  const line = session.result_status === "MATCHED" ? session.announcement : generic;
  if (!line) return;
  silence();
  const audio = voice.neural ? neuralWelcome(session) : Promise.resolve(null);
  const chimed = chime();
  const [ready] = await Promise.all([audio, new Promise((resolve) => setTimeout(resolve, chimed))]);
  if (ready) {
    playing = ready;
    try {
      await ready.play();
      return;
    } catch {
      playing = null;
    }
  }
  speakOnDevice(line);
}

export function ResultCard({ session, onRetry, onAddPerson }: { session: RecognitionSession; onRetry?: () => void; onAddPerson?: () => void }) {
  const status = session.result_status;
  if (!status) return null;
  const identity = session.identity;
  return (
    <div className="p-card p-card-pad p-stack" style={{ gap: 12 }} aria-live="polite">
      <div className="p-between">
        <div className="p-row"><StatusBadge status={status} />{session.simulated && <SimulatedBadge label="Simulated scenario" />}
          {session.check_mode === "QUICK" && <span className="p-badge warning" title="No head movement was asked: greeting use only, not proof against a photo.">Quick check</span>}</div>
        <span className="p-small p-muted">Reference <strong>{session.reference_id}</strong></span>
      </div>
      <Alert tone={RESULT_TONE[status]} title={RESULT_TITLE[status]}>{session.message}</Alert>
      {status === "MATCHED" && identity && (
        <dl className="p-kv">
          <dt>Khmer name</dt><dd lang="km" style={{ fontSize: 18 }}>{identity.full_name_km ?? "—"}</dd>
          <dt>English name</dt><dd style={{ fontSize: 16, fontWeight: 600 }}>{identity.full_name_en ?? "—"}</dd>
          <dt>KYC reference</dt><dd>{identity.kyc_reference}</dd>
          <dt>KYC status</dt><dd><StatusBadge status={identity.kyc_status} /></dd>
          <dt>Match result</dt><dd>Face matched an authorized, consented enrollment{session.check_mode === "QUICK" ? " (quick check: for greeting only)" : ""}</dd>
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
      {(onRetry || (onAddPerson && status === "NO_MATCH")) && (
        <div className="p-row">
          {onAddPerson && status === "NO_MATCH" && <button className="p-btn primary" onClick={onAddPerson}><Plus size={14} />Add this person</button>}
          {onRetry && <button className="p-btn" onClick={onRetry}><RefreshCw size={14} />Start again</button>}
        </div>
      )}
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
  const autoRef = useRef(false);
  // Quick check (greeting only, no head movement): people are recognized while they walk past.
  const walkBy = !capabilities.liveness_required;
  const detector = useFaceDetector(camera.videoRef, camera.state === "live", walkBy);
  const detectorReady = useRef(false);
  detectorReady.current = detector.status === "ready";

  useEffect(() => {
    if (camera.state === "starting") setPhase("permission");
    else if (camera.state === "live") setPhase((current) => (current === "permission" || current === "not_connected" ? "ready" : current));
    else if (camera.state === "unavailable") setPhase("error");
    else if (camera.state === "idle") setPhase((current) => (current === "result" ? current : "not_connected"));
  }, [camera.state]);
  useEffect(() => () => { runRef.current += 1; silence(); }, []);

  const toggleVoice = () => {
    setVoice((current) => {
      localStorage.setItem(VOICE_KEY, current ? "off" : "on");
      if (current) silence();
      return !current;
    });
  };

  const finish = useCallback((session: RecognitionSession) => {
    setResult(session);
    setPhase("result");
    setStep(null);
    if (voice) void announce(session, capabilities.voice, autoRef.current);
  }, [voice, capabilities.voice]);

  /** A new recognition session; in automatic mode no claimed name is used. */
  const newSession = (withName: boolean) =>
    post<RecognitionSession>(`${BASE}/sessions`, { environment, claimed_name: withName ? claimedName.trim() || null : null });

  const previewFrame = async (sessionId: string, frame: Blob, extra?: (form: FormData) => void) => {
    const form = new FormData();
    form.append("frame", frame, "frame.jpg");
    extra?.(form);
    return upload<Preview>(`${BASE}/sessions/${sessionId}/preview?environment=${environment}`, form);
  };

  // While nobody is there the page only watches for movement, in the browser. A server check is made
  // when something moves, and every few seconds in case a person stands very still.
  const motionCanvas = useRef<HTMLCanvasElement | null>(null);
  const lastSent = useRef<Uint8Array | null>(null);
  const motion = async (alive: () => boolean) => {
    motionCanvas.current ??= document.createElement("canvas");
    const since = Date.now();
    while (alive()) {
      const now = thumbnail(camera.videoRef.current, motionCanvas.current);
      if (!now) { await sleep(300); continue; }
      const before = lastSent.current;
      if (!before || changed(before, now) > 0.04 || Date.now() - since > 5000) { lastSent.current = now; return true; }
      await sleep(250);
    }
    return false;
  };

  /** Waits until two frames in a row show one usable face. `waiting`: no time limit and a calm
   *  "waiting for the next person" state while nobody is there (automatic mode). */
  const position = async (session: RecognitionSession, alive: () => boolean, waiting: boolean) => {
    if (detectorReady.current) return positionLive(session, alive, waiting);
    let good = 0;
    const deadline = waiting ? Infinity : Date.now() + 45000;
    const expires = new Date(session.expires_at).getTime() - 15000;
    while (good < 2) {
      if (!alive()) return false;
      if (Date.now() > deadline) throw new Error("No usable face was found in time. Check the lighting and try again.");
      if (Date.now() > expires) return false;  // the session is about to expire: the caller starts a new one
      if (waiting && good === 0 && !(await motion(alive))) return false;
      const tick = Date.now();
      const frame = await camera.grab(640, 0.8);
      if (!frame) { await sleep(250); continue; }
      const preview = await previewFrame(session.id, frame);
      if (!alive()) return false;
      const instruction = preview.instructions[0] ?? preview.reason_codes[0];
      if (preview.state === "FACE_DETECTED") { good += 1; setPhase("face_detected"); setHint(""); }
      else {
        good = 0;
        setHint(preview.state === "NO_FACE" ? "" : preview.state === "MULTIPLE_FACES" ? "Only one person may be in front of the camera."
          : instruction ? STEP_HINT[instruction] ?? humanize(instruction) : "");
        setPhase(preview.state === "NO_FACE" ? (waiting ? "waiting" : "detecting")
          : preview.state === "QUALITY_INSUFFICIENT" ? "quality" : "position");
      }
      await sleep((waiting && preview.state === "NO_FACE" ? 400 : 250) - (Date.now() - tick));
    }
    return true;
  };

  /** Browser detection decides when one face is in place (no server calls while nobody is there);
   *  then one server preview confirms the quality before the check starts. */
  const positionLive = async (session: RecognitionSession, alive: () => boolean, waiting: boolean) => {
    const deadline = waiting ? Infinity : Date.now() + 45000;
    const expires = new Date(session.expires_at).getTime() - 15000;
    let lastFit: FaceFit | null = null;
    let serverHintUntil = 0;
    while (alive()) {
      if (Date.now() > deadline) throw new Error("No usable face was found in time. Check the lighting and try again.");
      if (Date.now() > expires) return false;
      const reading = detector.readingRef.current;
      // Walk-by: the first well-placed frame goes straight to recognition; the server checks its quality.
      if (walkBy && reading.fit === "good") return true;
      if (reading.fit !== lastFit && Date.now() > serverHintUntil) {
        lastFit = reading.fit;
        setHint(FIT_HINT[reading.fit]);
        setPhase(reading.fit === "none" ? (waiting ? "waiting" : "detecting") : reading.fit === "good" ? "face_detected" : "position");
      }
      if (reading.fit !== "good" || reading.steadyMs < STEADY_MS) { await sleep(40); continue; }
      const frame = await camera.grab(640, 0.8);
      if (!frame) { await sleep(100); continue; }
      const preview = await previewFrame(session.id, frame);
      if (!alive()) return false;
      if (preview.state === "FACE_DETECTED") { setHint(""); return true; }
      // Keep the server's reason on screen; the browser's "face in place" must not hide it.
      const instruction = preview.instructions[0] ?? preview.reason_codes[0];
      setHint(preview.state === "MULTIPLE_FACES" ? FIT_HINT.multiple : preview.state === "NO_FACE" ? "Face the camera directly."
        : instruction ? STEP_HINT[instruction] ?? humanize(instruction) : "Hold still in good light.");
      setPhase(preview.state === "QUALITY_INSUFFICIENT" ? "quality" : "position");
      serverHintUntil = Date.now() + 1500;
      lastFit = null;
      await sleep(250);
    }
    return false;
  };

  /** The head-movement challenge, capture and search for one positioned person. */
  const challenge = async (session: RecognitionSession, alive: () => boolean): Promise<RecognitionSession | null> => {
    setPhase("liveness");
    setHint("");
    const frames: { index: number; blob: Blob }[] = [];
    for (const [index, item] of session.challenge_steps.entries()) {
      if (!alive()) return null;
      setStep({ index, total: session.challenge_steps.length, text: STEP_HINT[item.step] ?? item.instruction });
      if (index === 0) {
        // The person is already centred (checked above): three frontal frames are the baseline.
        // Always wait between grabs: a missing new frame returns at once, and retrying without a
        // timer starves the page so no new frame is ever shown (the tab froze in walk-by mode).
        const baselineDeadline = Date.now() + 5000;
        for (let taken = 0; taken < 3;) {
          if (!alive()) return null;
          if (Date.now() > baselineDeadline) throw new Error("The camera stopped sending pictures. Restart the camera and try again.");
          const frame = await camera.grabFresh(960, 0.9);
          if (frame) { frames.push({ index, blob: frame.blob }); taken += 1; }
          await sleep(!frame ? 40 : session.challenge_steps.length > 1 ? 100 : 34);
        }
        continue;
      }
      // Movement steps: wait until the server sees the movement in two frames in a row, so the person
      // moves at their own pace. The baseline photos go up once; after that only their measured pose.
      const baseline = frames.filter((frame) => frame.index === 0).map((frame) => frame.blob);
      let neutral: number[] | null = null;
      let held: Blob[] = [];
      const stepDeadline = Date.now() + 20000;
      while (held.length < 2) {
        if (!alive()) return null;
        if (Date.now() > stepDeadline) throw new Error("The movement was not seen in time. Move your head slowly, keep your whole face visible, and try again.");
        const tick = Date.now();
        const frame = await camera.grabFresh(720, 0.85);
        if (!frame) { await sleep(150); continue; }
        const pose = neutral;
        const preview = await previewFrame(session.id, frame.blob, (form) => {
          form.append("step", String(index));
          if (pose) form.append("baseline_pose", JSON.stringify(pose));
          else baseline.forEach((blob, i) => form.append("baseline", blob, `baseline-${i}.jpg`));
        });
        if (!alive()) return null;
        const movement = preview.movement;
        if (movement?.baseline_pose) neutral = movement.baseline_pose;
        if (movement?.state === "DONE") {
          held = [...held, frame.blob];
          setHint(held.length < 2 ? "Movement seen. Hold it." : "");
        } else {
          held = [];
          setHint(movement?.state === "WRONG_DIRECTION" ? "Other way: follow the instruction."
            : movement?.state === "NOT_VISIBLE" ? humanize(preview.instructions[0] ?? preview.reason_codes[0] ?? "FACE_CAMERA")
            : movement && movement.progress > 0 ? "Keep going, slowly." : "");
        }
        await sleep(220 - (Date.now() - tick));
      }
      held.forEach((blob) => frames.push({ index, blob }));
    }
    if (!alive()) return null;
    setStep(null);
    const form = new FormData();
    frames.forEach((frame, i) => form.append("frames", frame.blob, `frame-${i}.jpg`));
    form.append("steps", frames.map((frame) => frame.index).join(","));
    const captured = await upload<RecognitionSession>(`${BASE}/sessions/${session.id}/capture?environment=${environment}`, form);
    if (!alive()) return null;
    if (captured.status === "COMPLETED") return captured;
    setPhase("searching");
    const decided = await post<RecognitionSession>(`${BASE}/sessions/${session.id}/verify?environment=${environment}`);
    return alive() ? decided : null;
  };

  /** Waits until nobody is in front of the camera (two empty frames), or until the same person has
   *  stayed AUTO_STAY_MS. Uses the next person's session, which is returned for reuse. */
  const awaitLeave = async (alive: () => boolean): Promise<RecognitionSession | null> => {
    let session = await newSession(false);
    let empty = 0;
    const until = Date.now() + AUTO_STAY_MS;
    if (detectorReady.current) {
      // Left: no face seen in the browser for most of a second.
      let since = Date.now();
      while (alive() && Date.now() < until) {
        if (detector.readingRef.current.fit !== "none") since = Date.now();
        else if (Date.now() - since > 700) break;
        await sleep(100);
      }
      if (alive() && Date.now() > new Date(session.expires_at).getTime() - 15000) session = await newSession(false);
      return alive() ? session : null;
    }
    while (alive() && empty < 2 && Date.now() < until) {
      if (Date.now() > new Date(session.expires_at).getTime() - 15000) session = await newSession(false);
      const tick = Date.now();
      const frame = await camera.grab(480, 0.75);
      if (frame) {
        const preview = await previewFrame(session.id, frame);
        empty = preview.state === "NO_FACE" ? empty + 1 : 0;
      }
      await sleep(500 - (Date.now() - tick));
    }
    return alive() ? session : null;
  };

  const run = async () => {
    const run = ++runRef.current;
    const alive = () => run === runRef.current;
    setError("");
    setResult(null);
    setAdded("");
    try {
      const session = await newSession(true);
      setPhase("detecting");
      if (!(await position(session, alive, false))) {
        if (alive()) throw new Error("The session expired. Try again.");
        return;
      }
      const decided = await challenge(session, alive);
      if (decided && alive()) finish(decided);
    } catch (caught) {
      if (!alive()) return;
      setStep(null);
      setPhase("error");
      setError(errorText(caught));
    }
  };

  /** Front desk: wait for a person, check and announce them, clear the result when they leave, repeat. */
  const runAuto = async () => {
    const run = ++runRef.current;
    const alive = () => run === runRef.current;
    let next: RecognitionSession | null = null;
    while (alive()) {
      try {
        setError("");
        setResult(null);
        setStep(null);
        setPhase("waiting");
        const session = next ?? await newSession(false);
        next = null;
        if (!(await position(session, alive, true))) continue;  // expired while nobody came: new session
        const decided = await challenge(session, alive);
        if (!decided || !alive()) continue;
        // Walk-by: a blurred frame of a moving person is retried at once with the next frames.
        if (walkBy && (decided.result_status === "POOR_QUALITY" || decided.result_status === "LIVENESS_FAILED")) continue;
        finish(decided);
        await sleep(AUTO_RESULT_MS);
        next = await awaitLeave(alive);
      } catch (caught) {
        if (!alive()) return;
        setStep(null);
        setPhase("error");
        setError(errorText(caught));
        await sleep(AUTO_RESULT_MS);
        next = null;
      }
    }
  };

  const reset = () => {
    runRef.current += 1;
    silence();
    setResult(null);
    setError("");
    setHint("");
    setStep(null);
    setPhase(camera.state === "live" ? "ready" : "not_connected");
  };

  const [auto, setAuto] = useState(() => localStorage.getItem(AUTO_KEY) !== "off");
  const { can } = usePortal();
  const canEnroll = can("face_recognition:enroll");
  const [adding, setAdding] = useState(false);
  const [added, setAdded] = useState("");
  autoRef.current = auto;
  const toggleAuto = () => {
    setAuto((current) => {
      localStorage.setItem(AUTO_KEY, current ? "off" : "on");
      return !current;
    });
  };
  const live = camera.state === "live";
  const runAutoRef = useRef(runAuto);
  runAutoRef.current = runAuto;
  useEffect(() => {
    if (!auto || !live || !capabilities.available) return;
    runAutoRef.current();
    return () => { runRef.current += 1; };
  }, [auto, live, capabilities.available]);

  const busy = !auto && ["detecting", "face_detected", "position", "quality", "liveness", "searching"].includes(phase);
  const working = ["waiting", "detecting", "face_detected", "position", "quality", "liveness", "searching"].includes(phase);
  return (
    <div className="p-grid p-grid-2" style={{ alignItems: "start" }}>
      <div className="p-card p-card-pad p-stack" style={{ gap: 12 }}>
        <div className="p-between">
          <strong>Camera</strong>
          <span className={`p-badge ${phase === "error" ? "danger" : phase === "result" || phase === "face_detected" ? "success" : working ? "accent" : ""}`}>
            <span className="dot" />{PHASE_TEXT[phase]}
          </span>
        </div>
        <NoCoveringIcons color="var(--p-accent)" labelColor="var(--p-muted)" size={48} />
        <div style={{ position: "relative", aspectRatio: "4 / 3", background: "var(--p-raised)", borderRadius: 12, overflow: "hidden" }}>
          <video ref={camera.videoRef} playsInline muted aria-label="Camera preview"
                 style={{ width: "100%", height: "100%", objectFit: "cover", transform: "scaleX(-1)", display: camera.state === "live" ? "block" : "none" }} />
          {camera.state !== "live" && (
            <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", color: "var(--p-muted)" }}>
              <div style={{ textAlign: "center" }}><CameraOff size={36} /><p className="p-small">{camera.state === "starting" ? "Allow camera access in your browser." : "The camera is off."}</p></div>
            </div>
          )}
          {camera.state === "live" && phase !== "result" && (
            <FaceBoxes faces={detector.reading.faces} video={camera.videoRef.current}
                       good={detector.reading.fit === "good" || phase === "liveness" || phase === "searching"} />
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
        {hint && working && <Alert tone="warning">{hint}</Alert>}
        {camera.error && <Alert tone="danger" title="Camera">{camera.error}</Alert>}
        {error && <ErrorAlert error={error} />}
        <Field label="Claimed name" optional hint="Compared with the matched record separately. A similar name is never proof of identity.">
          <input className="p-input" value={claimedName} maxLength={200} onChange={(event) => setClaimedName(event.target.value)} disabled={busy || auto} />
        </Field>
        <div className="p-row">
          {camera.state !== "live"
            ? <button className="p-btn primary" onClick={() => camera.start()} disabled={camera.state === "starting"}><Camera size={14} />Start camera</button>
            : <button className="p-btn" onClick={() => { reset(); camera.stop(); }}><CameraOff size={14} />Stop camera</button>}
          {!auto && (
            <button className="p-btn primary" disabled={camera.state !== "live" || busy || !capabilities.available} onClick={run}>
              {busy ? <Spinner /> : <ScanFace size={14} />}{busy ? "Working…" : "Recognize face"}
            </button>
          )}
          <button className={`p-btn${auto ? " primary" : ""}`} onClick={() => { reset(); toggleAuto(); }} aria-pressed={auto}
                  title="Front desk: recognize each person who comes to the camera, and clear the result when they leave">
            <UserCheck size={14} />Automatic {auto ? "on" : "off"}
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
        {adding && (
          <AddPersonModal grab={camera.grabFresh} onClose={() => setAdding(false)}
                          onDone={(name) => { setAdding(false); reset(); setAdded(`${name} was added. Select Recognize face to try again.`); }} />
        )}
        {added && !result && <Alert tone="success">{added}</Alert>}
        {result ? <ResultCard session={result} onRetry={auto ? undefined : reset}
                              onAddPerson={environment === "SANDBOX" && canEnroll && !auto && camera.state === "live" ? () => setAdding(true) : undefined} />
          : auto ? <Empty icon={<UserCheck size={32} />} title={live ? "Waiting for the next person" : "Start the camera"}>
              Automatic mode: when a person faces the camera they are {capabilities.liveness_required ? "checked with a short head movement" : "recognized straight away (quick check, greeting only)"}. A person who has done KYC is greeted by name; anyone else hears a plain welcome.
              The result clears when they leave.</Empty>
          : <Empty icon={<UserCheck size={32} />} title="No result yet">Start the camera, then select Recognize face. As soon as a face is steady the person follows a short head-movement check.</Empty>}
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

/** Sandbox: after "Not found", add the person in front of the camera as a test identity and enroll their face
 *  from the same camera, with their explicit consent, so they can be recognized on the next try. */
function AddPersonModal({ grab, onClose, onDone }: {
  grab: (maxWidth?: number, quality?: number) => Promise<{ blob: Blob } | null>; onClose: () => void; onDone: (name: string) => void;
}) {
  const [khmer, setKhmer] = useState("");
  const [english, setEnglish] = useState("");
  const [consent, setConsent] = useState(false);
  const [testData, setTestData] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const { notice_version: notice } = await get<{ notice_version: string }>(`${BASE}/identities`);
      const reference = `SBX-${Date.now().toString(36).toUpperCase()}`;
      const person = await post<MockIdentity>(`${BASE}/identities`, {
        kyc_reference: reference, full_name_km: khmer.trim(), full_name_en: english.trim() || null, name_variants: [],
        kyc_status: "VERIFIED", synthetic_data_confirmed: testData });
      const form = new FormData();
      for (let i = 0; i < 3; i++) {
        const frame = await grab(960, 0.9);
        if (frame) form.append("frames", frame.blob, `enroll-${i}.jpg`);
        await sleep(200);
      }
      if (!form.has("frames")) throw new Error("The camera did not provide a picture. Try again.");
      form.append("consent", String(consent));
      form.append("notice_version", notice);
      await upload(`${BASE}/identities/${person.id}/enroll`, form);
      onDone(english.trim() || khmer.trim());
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Add this person (sandbox)" onClose={onClose}
           footer={<><button className="p-btn" onClick={onClose}>Cancel</button>
             <button className="p-btn primary" disabled={!khmer.trim() || !consent || !testData || busy} onClick={save}>{busy && <Spinner />}Save and enroll face</button></>}>
      <div className="p-stack" style={{ gap: 12 }}>
        <Alert tone="info">The person stays in front of the camera, looking straight at it. Their face is taken from the camera when you save.</Alert>
        <Field label="Name in Khmer" required><input className="p-input" lang="km" value={khmer} maxLength={200} onChange={(event) => setKhmer(event.target.value)} /></Field>
        <Field label="Name in English" optional><input className="p-input" value={english} maxLength={200} onChange={(event) => setEnglish(event.target.value)} /></Field>
        <label className="p-check">
          <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
          <span>The person in front of the camera agrees that an encrypted face template is created for sandbox face recognition testing.
            They can withdraw at any time, which deletes it.</span>
        </label>
        <label className="p-check">
          <input type="checkbox" checked={testData} onChange={(event) => setTestData(event.target.checked)} />
          <span>This is a test record (the person is you or a colleague), not a real customer.</span>
        </label>
        {error && <ErrorAlert error={error} />}
      </div>
    </Modal>
  );
}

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
                  <td><strong>{row.kyc_reference}</strong>{row.from_kyc && <div><span className="p-badge success">From KYC selfie</span></div>}</td>
                  <td><div lang="km">{row.full_name_km}</div><div className="p-small p-muted">{row.full_name_en}</div></td>
                  <td><StatusBadge status={row.kyc_status} /></td>
                  <td><StatusBadge status={row.enrollment_status} />{row.enrolled_at && <div className="p-small p-muted">{dateTime(row.enrolled_at)}</div>}</td>
                  <td className="p-small">{row.consent.withdrawn_at ? `Withdrawn ${dateTime(row.consent.withdrawn_at)}` : row.consent.granted_at ? `Given ${dateTime(row.consent.granted_at)}` : "—"}</td>
                  <td>{manage && !["DELETION_REQUESTED", "DELETED"].includes(row.enrollment_status) && (
                    <div className="p-row" style={{ justifyContent: "flex-end" }}>
                      {!row.from_kyc && <button className="p-btn small" onClick={() => setEditing({ id: row.id, values: { kyc_reference: row.kyc_reference, full_name_km: row.full_name_km,
                        full_name_en: row.full_name_en ?? "", name_variants: row.name_variants.join(", "), kyc_status: row.kyc_status, synthetic_data_confirmed: true } })}>Edit</button>}
                      {row.kyc_status === "VERIFIED" && !row.from_kyc && <button className="p-btn small" onClick={() => setEnrolling(row)}><Camera size={13} />{row.has_template ? "Re-enroll" : "Enroll face"}</button>}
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
