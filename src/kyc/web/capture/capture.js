"use strict";
const HOSTED = typeof location !== "undefined" && location.pathname.startsWith("/verify/");
let hostedContext = null;

// Development capture client. Live hints are advisory only; the API's quality gate decides.
const TEXT = {
  MOVE_CLOSER: "Move closer so the document fills the frame.",
  MOVE_BACK: "Move back so all four corners are visible.",
  CENTER_DOCUMENT: "Center the document inside the frame.",
  HOLD_STILL: "Hold still, the photo is blurry.",
  REDUCE_GLARE: "Tilt slightly or move away from direct light to remove glare.",
  MORE_LIGHT: "Find more light.",
  LESS_LIGHT: "Too bright. Move out of direct light.",
  AVOID_SHADOW: "Remove the shadow across the document.",
  ALIGN_DOCUMENT: "Hold the phone parallel to the document.",
  ONE_DOCUMENT_ONLY: "Show only one document.",
  USE_CONTRASTING_BACKGROUND: "Place the document on a plain, darker surface.",
  USE_HIGHER_RESOLUTION: "Use a higher-resolution camera or photo.",
  CAPTURE_OTHER_SIDE: "That image was already used for another side. Turn the document over.",
  RETAKE_PHOTO: "Please take the photo again.",
  CENTER_FACE: "Center your face inside the oval.",
  REMOVE_OCCLUSION: "Remove anything covering your face and keep both eyes visible.",
  FACE_CAMERA: "Look straight at the camera with your head upright.",
  ONE_FACE_ONLY: "Only your face should be visible in the photo.",
  SHOW_FACE: "Make sure your whole face is visible in the photo.",
  RETAKE_SELFIE: "Please take another selfie.",
  RECAPTURE_DOCUMENT: "Retake your document photo so its portrait is clear and unobstructed.",
  RECAPTURE_DOCUMENT_WITH_CLEAR_PORTRAIT: "Retake your document photo so its portrait is clear and unobstructed.",
  REDUCE_LIGHT: "Move out of direct bright light.",
  EVEN_LIGHTING: "Use even light across your face and avoid strong shadows.",
  FOLLOW_EACH_INSTRUCTION: "Follow each instruction as it appears: move your head clearly, then hold still.",
  ONLY_YOU_IN_FRAME: "Make sure only your face is in view.",
  LOOK_STRAIGHT: "Start by looking straight at the camera.",
};
const SCORE_LABELS = {
  blur_score: "Sharpness", glare_score: "No glare", brightness_score: "Exposure", shadow_score: "Even light",
  document_coverage: "Coverage", perspective_score: "Alignment", resolution_score: "Resolution", overall_quality: "Overall",
};
const state = { apiKey: "", orgId: "", session: null, sides: [], current: null, stream: null, busy: false,
  documentConsentRecorded: false, mode: "setup", introDone: false, thumbs: {}, lastBlob: null, cameraVersion: 0, pollTimer: null, polling: false, live: null,
  // Guided liveness timing: one server check per interval (≈90 a minute, inside the client-token rate limit),
  // a stronger hint after nudgeAfterMs without progress, and a help card after helpAfterMs.
  guideIntervalMs: 650, nudgeAfterMs: 5000, helpAfterMs: 15000 };
const $ = (id) => document.getElementById(id);
const CAMERA_PREFIX = { selfie: "selfie-", liveness: "liveness-" };
const cameraElement = (id) => $(`${CAMERA_PREFIX[state.mode] || ""}${id}`);
const frontCamera = () => state.mode === "selfie" || state.mode === "liveness";
const wait = (ms) => (ms > 0 ? new Promise((resolve) => setTimeout(resolve, ms)) : Promise.resolve());

function headers() {
  if (HOSTED) return { Authorization: `Bearer ${state.captureToken}`, "X-Organization-ID": state.orgId };
  return { "X-API-Key": state.apiKey, "X-Organization-ID": state.orgId };
}

async function api(path, options = {}) {
  if (HOSTED && state.session && path === `/v1/kyc/${state.session.session_id}`) {
    path = `/v1/verification-sessions/${state.session.session_id}/capture-status`;
  }
  try {
    const response = await fetch(path, { ...options, headers: { ...headers(), ...(options.headers || {}) } });
    let body = null;
    try { body = await response.json(); } catch (error) { body = null; }
    return { ok: response.ok, status: response.status, body };
  } catch (error) {
    return { ok: false, status: 0, body: { detail: "Connection failed. Check your connection and try again." } };
  }
}

function updateButtons() {
  const mayCaptureDocument = !state.busy && state.mode === "document" && !!state.current && $("document-consent").checked;
  $("shoot").disabled = !mayCaptureDocument || !state.stream;
  $("file").disabled = !mayCaptureDocument;
  const maySubmitSelfie = !state.busy && state.mode === "selfie" && $("biometric-consent").checked;
  $("selfie-shoot").disabled = !maySubmitSelfie || !state.stream;
  $("selfie-file").disabled = !maySubmitSelfie;
  $("liveness-start").disabled = state.busy || state.mode !== "liveness" || !state.stream;
  $("liveness-start").hidden = !!state.live;
  $("liveness-cancel").hidden = !state.live;
  if (!HOSTED) {
    $("resume-session").disabled = state.busy || state.polling;
    $("session-form").querySelector('button[type="submit"]').disabled = state.busy || state.polling;
  }
  $("refresh-session").disabled = state.polling || state.busy;
}

function stopCamera() {
  state.cameraVersion++;
  if (state.stream) state.stream.getTracks().forEach((track) => track.stop());
  state.stream = null;
  $("video").srcObject = null;
  $("selfie-video").srcObject = null;
  $("liveness-video").srcObject = null;
  updateButtons();
}

function stopPolling() {
  if (state.pollTimer) clearTimeout(state.pollTimer);
  state.pollTimer = null;
}

function setMode(mode) {
  state.mode = mode;
  $("capture").hidden = mode !== "document";
  $("selfie").hidden = mode !== "selfie";
  $("liveness").hidden = mode !== "liveness";
  $("processing").hidden = mode !== "processing";
  if (HOSTED) {
    $("intro").hidden = mode !== "intro";
    $("handoff").hidden = mode !== "handoff";
    if (mode !== "setup") $("setup").hidden = true;
    renderStepbar();
  }
  updateButtons();
}

// --- Hosted page: step bar, document screen, side rows, face ring, finish screen ---
const DOCUMENT_NAMES = { PASSPORT: "Passport", KH_PASSPORT: "Cambodian passport", KH_NSSF: "NSSF card",
  KH_NATIONAL_ID: "Cambodian ID card", NATIONAL_ID: "National ID card", RESIDENCE_CARD: "Residence card",
  ID_CARD: "ID card", DRIVING_LICENSE: "Driving licence", DRIVERS_LICENSE: "Driving licence", RESIDENCE_PERMIT: "Residence permit" };
const SIDE_NAMES = { FRONT: "Front side", BACK: "Back side", DATA_PAGE: "Photo page" };
const sideName = (side) => SIDE_NAMES[side] || side.replace("_", " ").toLowerCase();
function documentName(type) {
  if (DOCUMENT_NAMES[type]) return DOCUMENT_NAMES[type];
  const words = String(type || "ID card").toLowerCase().replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}
function hostedSteps() {
  const level = (hostedContext && hostedContext.verification_level) || "DOCUMENT_FACE_LIVENESS";
  const steps = [{ mode: "document", name: "Document" }];
  if (level.includes("FACE")) steps.push({ mode: "selfie", name: "Selfie" });
  if (level.includes("LIVENESS")) steps.push({ mode: "liveness", name: "Movement check" });
  return steps;
}
function renderStepbar() {
  const steps = hostedSteps();
  const mode = state.mode === "intro" ? "document" : state.mode;
  const index = steps.findIndex((step) => step.mode === mode);
  const finished = mode === "processing" || mode === "done";
  $("stepbar").hidden = index < 0 && !finished;
  if ($("stepbar").hidden) return;
  const number = finished ? steps.length : index + 1;
  $("step-num").textContent = `${number}/${steps.length}`;
  $("step-ring").style.setProperty("--p", String(finished ? 1 : number / steps.length));
  $("step-name").textContent = finished ? "Checking" : steps[index].name;
}
// The documents this verification accepts (the partner's workflow may allow e.g. a passport besides the ID card).
function documentChoices() {
  const choices = hostedContext.document_choices;
  return choices && choices.length ? choices
    : [{ document_type: hostedContext.expected_document_type, required_sides: hostedContext.required_sides || [] }];
}
function showIntro() {
  setMode("intro");
  const choices = documentChoices();
  if (!choices.some((choice) => choice.document_type === state.chosenDocument)) state.chosenDocument = hostedContext.expected_document_type;
  $("intro-choices").replaceChildren(...choices.map((choice) => {
    const on = choice.document_type === state.chosenDocument;
    const row = document.createElement("button");
    row.type = "button";
    row.className = "choice-row";
    row.setAttribute("role", "radio");
    row.setAttribute("aria-checked", String(on));
    const icon = document.createElement("span");
    icon.className = choice.required_sides.includes("DATA_PAGE") ? "doc-icon passport" : "doc-icon";
    icon.setAttribute("aria-hidden", "true");
    const name = document.createElement("span");
    name.textContent = documentName(choice.document_type);
    const radio = document.createElement("span");
    radio.className = `radio${on ? " on" : ""}`;
    radio.setAttribute("aria-hidden", "true");
    row.append(icon, name, radio);
    row.addEventListener("click", () => { state.chosenDocument = choice.document_type; showIntro(); });
    return row;
  }));
  const chosen = choices.find((choice) => choice.document_type === state.chosenDocument) || choices[0];
  const sides = chosen.required_sides || [];
  const items = [sides.length > 1 ? `Photos of the ${sides.map((side) => sideName(side).toLowerCase()).join(" and ")}`
    : sides[0] === "DATA_PAGE" ? "A photo of the passport photo page" : "A photo of your document"];
  hostedSteps().slice(1).forEach((step) => items.push(step.mode === "selfie" ? "A selfie" : "A short movement check: turn your head when asked"));
  $("intro-steps").replaceChildren(...items.map((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
}
const RING_TICKS = 72;
function buildRing(stage) {
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 200 200");
  svg.setAttribute("class", "ring");
  svg.setAttribute("aria-hidden", "true");
  for (let index = 0; index < RING_TICKS; index++) {
    const angle = (index / RING_TICKS) * Math.PI * 2 - Math.PI / 2;
    const line = document.createElementNS(svgNS, "line");
    line.setAttribute("x1", String(100 + Math.cos(angle) * 88)); line.setAttribute("y1", String(100 + Math.sin(angle) * 88));
    line.setAttribute("x2", String(100 + Math.cos(angle) * 97)); line.setAttribute("y2", String(100 + Math.sin(angle) * 97));
    svg.append(line);
  }
  stage.append(svg);
  return svg;
}
function setRing(stage, fraction) {
  const svg = stage && stage.querySelector("svg.ring");
  if (!svg) return;
  const lit = Math.round(Math.max(0, Math.min(1, fraction || 0)) * RING_TICKS);
  svg.querySelectorAll("line").forEach((line, index) => line.classList.toggle("on", index < lit));
}
if (HOSTED) document.querySelectorAll(".selfie-stage").forEach(buildRing);

function readCredentials() {
  if (!$("api-key").reportValidity() || !$("org-id").reportValidity()) return false;
  state.apiKey = $("api-key").value.trim();
  state.orgId = $("org-id").value.trim();
  return true;
}

function resetSession() {
  stopPolling();
  stopCamera();
  state.current = null;
  state.session = null;
  state.documentConsentRecorded = false;
  $("document-consent").checked = false;
  $("biometric-consent").checked = false;
  $("result").hidden = true;
  setMode("setup");
}

function sessionInfo() {
  if (HOSTED) return;
  $("session-info").hidden = false;
  $("session-info").textContent = `Session ${state.session.session_id} · expires ${new Date(state.session.expires_at).toLocaleTimeString()}`;
}

// Final outcomes for the person. Reason codes stay with the integrating service, never on this page.
const OUTCOMES = {
  TECHNICAL_ERROR: { css: "retry", text: "Verification could not be completed", next: "A technical problem interrupted verification. Contact the service for a new link." },
  EXPIRED: { css: "retry", text: "Session expired", next: "Ask the service for a new verification link." },
  VERIFIED: { css: "ok", text: "Identity verified", next: "You are done. You can close this page." },
  MANUAL_REVIEW: { css: "retry", text: "Your details are being reviewed",
    next: "A member of staff will check your verification. You can close this page." },
  REJECTED: { css: "retry", text: "We could not verify your identity",
    next: "Contact the service that sent you here if you think this is a mistake." },
};

function comparisonVerdict(comparison) {
  if (comparison && comparison.result === "PASS") return "Selfie accepted · face comparison passed";
  if (comparison && comparison.result === "FAIL") return "Selfie accepted · face comparison did not pass";
  return "Selfie accepted · comparison needs review";
}

function renderSides(progress) {
  if (HOSTED) return renderSideRows(progress);
  const list = $("sides");
  list.replaceChildren(...state.sides.map((side) => {
    const item = document.createElement("li");
    item.textContent = side.replace("_", " ");
    if (progress && progress[side] === "ACCEPTED") item.className = "done";
    else if (side === state.current) item.className = "current";
    return item;
  }));
  $("side-label").textContent = state.current ? state.current.replace("_", " ") : "complete";
}

function renderSideRows(progress) {
  $("sides").replaceChildren(...state.sides.map((side) => {
    const done = progress ? progress[side] === "ACCEPTED" : !!state.thumbs[side];
    const item = document.createElement("li");
    item.className = `side-row${done ? " done" : side === state.current ? " current" : ""}`;
    const thumb = document.createElement("span");
    thumb.className = "thumb";
    if (done && state.thumbs[side]) thumb.style.backgroundImage = `url("${state.thumbs[side]}")`;
    const text = document.createElement("span");
    text.className = "side-text";
    const name = document.createElement("strong");
    name.textContent = sideName(side);
    const status = document.createElement("small");
    status.textContent = done ? "Uploaded" : side === state.current ? "Now" : "Next";
    text.append(name, status);
    item.append(thumb, text);
    return item;
  }));
  $("side-label").textContent = state.current ? sideName(state.current) : "complete";
  $("capture-title").firstChild.textContent = "";
  $("capture-title").querySelector("#side-label").textContent = state.current ? `Photograph the ${sideName(state.current).toLowerCase()}` : "Document captured";
}

async function startSession(event) {
  event.preventDefault();
  if (state.busy || state.polling || !readCredentials()) return;
  resetSession();
  state.busy = true;
  updateButtons();
  const documentType = $("doc-type").value;
  const created = await api("/v1/kyc/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: $("user-ref").value.trim(), country: $("country").value.trim().toUpperCase(),
                           expected_document_type: documentType, verification_level: "DOCUMENT_FACE_LIVENESS" }),
  });
  state.busy = false;
  updateButtons();
  if (!created.ok) return showError(created);
  state.session = created.body;
  sessionInfo();
  await prepareDocument(documentType);
}

async function prepareDocument(documentType = state.session.expected_document_type) {
  const session = state.session;
  const types = HOSTED ? { ok: false } : await api("/v1/document-types");
  if (session !== state.session) return;
  const entry = types.ok && types.body.document_types.find((item) => item.type === documentType);
  state.sides = HOSTED ? hostedContext.required_sides : entry ? entry.required_sides : (documentType.includes("PASSPORT") ? ["DATA_PAGE"] : ["FRONT", "BACK"]);
  state.current = state.sides[0];
  $("frame").style.setProperty("--doc-ratio", state.sides[0] === "DATA_PAGE" ? "1.42" : "1.586");
  setMode("document");
  renderSides(null);
  await startCamera();
}

async function resumeSession() {
  if (state.busy || state.polling || !readCredentials()) return;
  const id = $("existing-session-id").value.trim();
  if (!id || !$("existing-session-id").reportValidity()) {
    return showError({ status: 0, body: { detail: "Enter the existing session ID to continue." } });
  }
  resetSession();
  state.busy = true;
  updateButtons();
  const result = await api(`/v1/kyc/${encodeURIComponent(id)}`);
  state.busy = false;
  updateButtons();
  if (!result.ok) return showError(result);
  state.session = result.body;
  sessionInfo();
  await followSession();
}

async function followSession() {
  const session = state.session;
  const status = state.session.status;
  if (status === "SELFIE_REQUIRED") {
    stopPolling();
    if (state.mode !== "selfie") {
      stopCamera();
      state.current = "SELFIE";
      $("biometric-consent").checked = false;
      setMode("selfie");
      $("next").textContent = "Your document is ready. Continue with your selfie.";
      await startCamera();
    }
  } else if (status === "LIVENESS_REQUIRED") {
    stopPolling();
    if (state.mode !== "liveness") {
      stopCamera();
      state.current = "LIVENESS";
      setMode("liveness");
      $("liveness-step").textContent = "";
      $("next").textContent = "Selfie done. Next, a short movement check shows that you are present.";
      await startCamera();
    }
  } else if (status === "NFC_REQUIRED") {
    // Browsers cannot reach passport chips (Web NFC is NDEF-only); the mobile SDK performs this step.
    stopPolling();
    stopCamera();
    state.current = null;
    setMode("processing");
    $("processing-info").textContent = "This workflow requires a passport chip read. This browser cannot read ePassport chips. Continue on an authorized NFC capture device or contact the service that sent you here.";
    $("next").textContent = "Chip verification remains required. Use Check progress after an authorized device has finished.";
  } else if (status === "DOCUMENT_PROCESSING") {
    stopCamera();
    setMode("processing");
    $("processing-info").textContent = "Please wait while your document is processed.";
    state.pollTimer = setTimeout(refreshSession, 2000);
  } else if (status === "PROCESSING") {
    // The decision is made seconds after the last step; keep checking until it arrives.
    stopCamera();
    state.current = null;
    setMode("processing");
    $("processing-info").textContent = HOSTED ? "This usually takes a few seconds. Please keep this page open." : "Checking your details. This usually takes a few seconds.";
    state.pollTimer = setTimeout(refreshSession, 2000);
  } else if (status === "CREATED" || status === "DOCUMENT_REQUIRED") {
    stopPolling();
    if (HOSTED && !state.introDone) return showIntro();
    await prepareDocument();
  } else {
    stopPolling();
    stopCamera();
    state.current = null;
    setMode("done");
    const result = HOSTED ? { ok: true, body: {} } : await api(`/v1/kyc/${state.session.session_id}/result`);
    if (session !== state.session) return;
    if (!result.ok) return showError(result);
    $("result").hidden = false;
    const outcome = OUTCOMES[status];
    $("verdict").className = `verdict ${outcome ? outcome.css : "retry"}`;
    $("verdict").textContent = status === "EXPIRED" ? "Session expired" : outcome ? outcome.text
      : result.body.face_comparison ? comparisonVerdict(result.body.face_comparison) : "Capture submitted";
    $("instructions").replaceChildren();
    $("scores").replaceChildren();
    $("next").textContent = outcome ? outcome.next : "Additional verification or review is still required before an identity decision.";
    if (HOSTED) {
      $("setup").hidden = true;
      $("hosted-recovery").hidden = true;
      const finished = ["VERIFIED", "MANUAL_REVIEW", "PROCESSING"].includes(status) || !outcome;
      $("result").classList.add("final", finished ? "good" : "bad");
      forgetHostedLink();
      $("finish-icon").hidden = false;
      $("result-title").textContent = finished ? (hostedContext.locale === "km" ? "អ្នករួចរាល់ហើយ" : "You're all set")
        : (hostedContext.locale === "km" ? "មិនអាចបញ្ចប់បានទេ" : "We couldn't finish");
      if (hostedContext.return_url) {
        $("return-link").href = hostedContext.return_url;
        $("return-link").hidden = false;
      }
      showFaceOffer(finished && ["VERIFIED", "MANUAL_REVIEW"].includes(status));
    }
  }
}

// Optional, separate consent at the end: the partner may recognize this person later from the selfie just taken.
const FACE_OFFER_TEXT = {
  en: { title: "Faster check-in next time?",
        text: (name) => `Allow ${name} to recognize your face from the selfie you just took. Optional. Your verification is complete either way, and you can ask them to remove it at any time.`,
        yes: "Allow", no: "No thanks", agreed: "Done. You can be recognized at check-in.", declined: "OK. Your face will not be used for recognition.",
        failed: "That did not work. You can try again." },
  km: { title: "ចុះឈ្មោះលឿនជាងមុនលើកក្រោយ?",
        text: (name) => `អនុញ្ញាតឱ្យ ${name} ស្គាល់មុខរបស់អ្នក ពីរូបថតសែលហ្វីដែលអ្នកទើបថត។ ជាជម្រើស។ ការផ្ទៀងផ្ទាត់របស់អ្នកបានបញ្ចប់រួចហើយ ហើយអ្នកអាចស្នើឱ្យលុបវាបានគ្រប់ពេល។`,
        yes: "អនុញ្ញាត", no: "ទេ អរគុណ", agreed: "រួចរាល់។ អ្នកអាចត្រូវបានស្គាល់មុខនៅពេលចុះឈ្មោះ។", declined: "យល់ព្រម។ មុខរបស់អ្នកនឹងមិនត្រូវបានប្រើទេ។",
        failed: "មិនដំណើរការទេ។ សូមព្យាយាមម្តងទៀត។" },
};

function showFaceOffer(allowed) {
  const offer = hostedContext && hostedContext.face_recognition_offer;
  const box = $("face-offer");
  if (!box || !allowed || !offer || !offer.available) { if (box) box.hidden = true; return; }
  const text = FACE_OFFER_TEXT[hostedContext.locale === "km" ? "km" : "en"];
  const name = (hostedContext.branding && hostedContext.branding.display_name) || "this service";
  $("face-offer-title").textContent = text.title;
  $("face-offer-text").textContent = text.text(name);
  $("face-offer-yes").textContent = text.yes;
  $("face-offer-no").textContent = text.no;
  const status = $("face-offer-status");
  const settle = (message) => {
    $("face-offer-yes").hidden = $("face-offer-no").hidden = true;
    $("face-offer-text").hidden = true;
    status.textContent = message;
    status.hidden = false;
  };
  box.hidden = false;
  if (offer.agreed) return settle(text.agreed);
  const answer = async (agree) => {
    $("face-offer-yes").disabled = $("face-offer-no").disabled = true;
    const result = await api(`/v1/verification-sessions/${state.session.session_id}/face-recognition-consent`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ agree, notice_version: offer.notice_version }),
    });
    $("face-offer-yes").disabled = $("face-offer-no").disabled = false;
    if (!result.ok) { status.textContent = text.failed; status.hidden = false; return; }
    offer.agreed = agree;
    settle(agree ? text.agreed : text.declined);
  };
  $("face-offer-yes").onclick = () => answer(true);
  $("face-offer-no").onclick = () => answer(false);
}

async function refreshSession() {
  stopPolling();
  if (state.polling || !state.session) return;
  if (Date.parse(state.session.expires_at) <= Date.now()) {
    stopCamera();
    setMode("done");
    return showError({ status: 410, body: { detail: "This session has expired. Create a new session to continue." } });
  }
  state.polling = true;
  updateButtons();
  const result = await api(`/v1/kyc/${state.session.session_id}`);
  state.polling = false;
  updateButtons();
  if (!result.ok) {
    $("processing-info").textContent = "Progress could not be checked. Use Check progress to try again.";
    return showError(result);
  }
  state.session = result.body;
  sessionInfo();
  await followSession();
}

async function startCamera() {
  stopCamera();
  const version = state.cameraVersion;
  const isSelfie = frontCamera();
  const video = cameraElement("video"), hint = cameraElement("hint");
  hint.textContent = "Starting camera…";
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    hint.textContent = isSelfie ? "No camera available here. Consent, then upload a selfie." : "No camera available here. Use Upload a photo.";
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: false, video: { facingMode: { ideal: isSelfie ? "user" : "environment" }, width: { ideal: 1920 }, height: { ideal: 1440 } },
    });
    if (version !== state.cameraVersion) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    state.stream = stream;
    video.srcObject = stream;
    await video.play();
    updateButtons();
    requestAnimationFrame((time) => liveHints(time, version));
    if (state.mode === "document") autoCapture(version);
  } catch (error) {
    if (version !== state.cameraVersion) return;
    stopCamera();
    hint.textContent = isSelfie ? "Camera unavailable. Consent, then upload a selfie." : "Camera unavailable. Use Upload a photo.";
  }
}

// Cheap on-device pre-check: exposure and sharpness inside the frame, about four times a second.
const probe = document.createElement("canvas");
let lastProbe = 0;
function liveHints(time, version) {
  if (!state.stream || !state.current || version !== state.cameraVersion) return;
  const video = cameraElement("video");
  if (time - lastProbe > 250 && video.videoWidth && video.videoHeight) {
    lastProbe = time;
    const width = 240, height = Math.round(240 * (video.videoHeight / video.videoWidth || 0.75));
    probe.width = width; probe.height = height;
    const context = probe.getContext("2d", { willReadFrequently: true });
    context.drawImage(video, 0, 0, width, height);
    const x0 = Math.round(width * 0.15), y0 = Math.round(height * 0.2);
    const data = context.getImageData(x0, y0, width - 2 * x0, height - 2 * y0);
    const w = data.width, h = data.height, lum = new Float32Array(w * h);
    let sum = 0;
    for (let i = 0; i < w * h; i++) {
      const v = 0.299 * data.data[i * 4] + 0.587 * data.data[i * 4 + 1] + 0.114 * data.data[i * 4 + 2];
      lum[i] = v; sum += v;
    }
    const mean = sum / (w * h);
    let lapSum = 0, lapSq = 0, n = 0;
    for (let y = 1; y < h - 1; y++) {
      for (let x = 1; x < w - 1; x++) {
        const i = y * w + x;
        const l = lum[i - 1] + lum[i + 1] + lum[i - w] + lum[i + w] - 4 * lum[i];
        lapSum += l; lapSq += l * l; n++;
      }
    }
    const sharpness = lapSq / n - (lapSum / n) ** 2;
    // Exposure and focus only; whether a document is in frame is decided server-side.
    let hint = state.mode === "liveness" ? "Light and focus OK. Press Start, then follow each instruction."
      : state.mode === "selfie" ? (HOSTED ? "Light and focus OK. Center your face, then tap the shutter." : "Light and focus OK. Center your face in the oval and look at the camera.")
      : "Fit the card in the frame.";
    let lightOk = true;
    if (mean < 60) { hint = TEXT.MORE_LIGHT; lightOk = false; }
    else if (mean > 225) { hint = TEXT.LESS_LIGHT; lightOk = false; }
    else if (sharpness < 40) { hint = TEXT.HOLD_STILL; lightOk = false; }
    if (!state.live && !state.docGuide) {  // while a guided check runs, its own feedback owns the hint
      cameraElement("hint").textContent = hint;
      // A green document frame means "ready to take": only the server's guide says that.
      cameraElement("frame").classList.toggle("good", lightOk && state.mode !== "document");
    }
  }
  requestAnimationFrame((nextTime) => liveHints(nextTime, version));
}

function grabFrame(maxSide = 0, quality = 0.92) {
  if (state.mode === "document") {
    const still = snapshot();
    return still ? encode(still, still.width, still.height, maxSide, quality) : Promise.resolve(null);
  }
  const video = cameraElement("video");
  if (!video.videoWidth || !video.videoHeight) return Promise.resolve(null);
  return encode(video, video.videoWidth, video.videoHeight, maxSide, quality);
}

/** JPEG of a video frame, canvas or image, scaled down so its long side is at most maxSide (0: full size). */
function encode(source, width, height, maxSide = 0, quality = 0.92) {
  const scale = maxSide ? Math.min(1, maxSide / Math.max(width, height)) : 1;
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale); canvas.height = Math.round(height * scale);
  canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
}

/** The document camera frame at full resolution, cut to the part shown on screen.
 *  Phones held upright give a portrait stream, and the preview (object-fit: cover) shows only its middle:
 *  judging the whole frame would find table edges or hands the person cannot see, and refuse the photo
 *  as cropped. The frame is kept so the one the guide approved is the one uploaded. */
function snapshot() {
  const video = cameraElement("video");
  const width = video.videoWidth, height = video.videoHeight;
  if (!width || !height) return null;
  const boxWidth = video.clientWidth || width, boxHeight = video.clientHeight || height;
  const scale = Math.max(boxWidth / width, boxHeight / height);
  const cropWidth = Math.min(width, Math.round(boxWidth / scale)), cropHeight = Math.min(height, Math.round(boxHeight / scale));
  const canvas = document.createElement("canvas");
  canvas.width = cropWidth; canvas.height = cropHeight;
  canvas.getContext("2d").drawImage(video, (width - cropWidth) / 2, (height - cropHeight) / 2, cropWidth, cropHeight, 0, 0, cropWidth, cropHeight);
  return canvas;
}

// Uploads must be JPEG, PNG or WebP. iPhone photos are often HEIC, and photos are often far larger than
// needed: anything else, or anything over UPLOAD_MAX_SIDE, is redrawn as a JPEG first. The browser applies
// the photo's EXIF orientation when it draws it.
const UPLOAD_TYPES = ["image/jpeg", "image/png", "image/webp"];
const UPLOAD_MAX_SIDE = 3000;
async function uploadable(file) {
  const known = UPLOAD_TYPES.includes(file.type);
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.decoding = "async";
    image.src = url;
    await image.decode();
    if (known && Math.max(image.naturalWidth, image.naturalHeight) <= UPLOAD_MAX_SIDE) return file;
    return (await encode(image, image.naturalWidth, image.naturalHeight, UPLOAD_MAX_SIDE, 0.92)) || file;
  } catch (error) {
    return file;  // this browser cannot open it either: the server explains which formats work
  } finally {
    URL.revokeObjectURL(url);
  }
}

// Auto-capture: the server's document guide finds the card in a small preview frame and says when a
// whole card is in view, sharp and big enough. Two "ready" answers in a row take the full photo, which
// the quality gate judges again. Frames are not stored and use no attempt.
const AUTO = { intervalMs: 700, readyFrames: 2, previewSide: 960, pauseAfterRetakeMs: 2500 };
let autoRun = 0;
async function autoCapture(version) {
  const run = ++autoRun;
  let streak = 0;
  let approved = null;
  const alive = () => run === autoRun && version === state.cameraVersion && state.stream && state.mode === "document";
  while (alive()) {
    const tick = Date.now();
    const side = state.current;
    if (side && !state.busy && $("document-consent").checked && (await recordDocumentConsent()) && alive()) {
      const still = snapshot();
      const frame = still && await encode(still, still.width, still.height, AUTO.previewSide, 0.8);
      const form = new FormData();
      form.append("side", side);
      form.append("frame", frame, "frame.jpg");
      const result = frame && !state.busy ? await api(`/v1/kyc/${state.session.session_id}/documents/guide`, { method: "POST", body: form }) : null;
      if (!alive()) break;
      if (result && result.ok && side === state.current && !state.busy) {
        const body = result.body;
        streak = body.ready ? streak + 1 : 0;
        if (body.ready) approved = still;
        state.docGuide = true;
        cameraElement("frame").classList.toggle("good", body.ready);
        cameraElement("hint").textContent = body.ready ? "Hold still…"
          : !body.detected ? "Fit the whole card inside the frame."
          : TEXT[body.instructions[0]] || TEXT.RETAKE_PHOTO;
        if (streak >= AUTO.readyFrames) {
          streak = 0;
          cameraElement("hint").textContent = "Taking the photo…";
          // Upload the very frame the guide just approved, not a new one: a hand-held phone moves in between.
          await submit(await encode(approved, approved.width, approved.height));
          approved = null;
          if (side === state.current) await wait(AUTO.pauseAfterRetakeMs);  // rejected: let the person adjust first
        }
      } else if (result && !result.ok && [409, 429].includes(result.status)) {
        break;  // capture closed or rate-limited: the manual shutter still works
      } else {
        streak = 0;
      }
    } else {
      streak = 0;
      state.docGuide = false;
    }
    await wait(AUTO.intervalMs - (Date.now() - tick));
  }
  if (run === autoRun) state.docGuide = false;
}

async function recordDocumentConsent() {
  // Phase 17: consent to document processing is recorded once per session, before the first upload.
  if (state.documentConsentRecorded) return true;
  const result = await api(`/v1/kyc/${state.session.session_id}/consent`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope: "DOCUMENT_PROCESSING", granted: true }),
  });
  if (!result.ok) {
    showError(result);
    return false;
  }
  state.documentConsentRecorded = true;
  return true;
}

async function submit(blob, source = "camera") {
  if (state.busy || state.mode !== "document" || !state.current || !blob) return;
  if (!$("document-consent").checked) {
    return showError({ status: 0, body: { detail: "Consent to document processing is required before uploading." } });
  }
  state.busy = true;
  updateButtons();
  if (!(await recordDocumentConsent())) {
    state.busy = false;
    return updateButtons();
  }
  $("hint").textContent = "Checking quality…";
  state.lastBlob = blob;
  const form = new FormData();
  form.append("side", state.current);
  form.append("source", source);
  form.append("file", blob, "capture.jpg");
  const result = await api(`/v1/kyc/${state.session.session_id}/documents`, { method: "POST", body: form });
  state.busy = false;
  updateButtons();
  if (!result.ok) return showError(result);
  showResult(result.body);
  if (!state.current) await refreshSession();
}

async function submitSelfie(blob) {
  if (state.busy || state.mode !== "selfie" || !blob) return;
  if (!$("biometric-consent").checked) {
    return showError({ status: 0, body: { detail: "Consent to biometric processing is required before submitting a selfie." } });
  }
  state.busy = true;
  updateButtons();
  $("selfie-hint").textContent = "Checking your selfie…";
  const form = new FormData();
  form.append("biometric_consent", "true");
  form.append("file", blob, "selfie.jpg");
  const result = await api(`/v1/kyc/${state.session.session_id}/selfie`, { method: "POST", body: form });
  state.busy = false;
  updateButtons();
  if (!result.ok) return showError(result);
  const body = result.body, accepted = body.capture_status === "ACCEPTED";
  $("result").hidden = false;
  const comparisonResult = body.comparison && body.comparison.result;
  $("verdict").className = `verdict ${accepted && comparisonResult === "PASS" ? "ok" : "retry"}`;
  $("verdict").textContent = accepted ? comparisonVerdict(body.comparison) : "Please retake your selfie";
  $("instructions").replaceChildren(...body.instructions.map((code) => {
    const item = document.createElement("li");
    if (code === "MOVE_CLOSER") item.textContent = "Move closer so your face is clearly visible.";
    else if (code === "MOVE_BACK") item.textContent = "Move back so your whole face fits inside the oval.";
    else item.textContent = TEXT[code] || "Please take another clear photo with your whole face visible.";
    return item;
  }));
  $("scores").replaceChildren();
  $("selfie-hint").textContent = accepted ? "Selfie submitted." : "Adjust your position or lighting and try again.";
  $("next").textContent = accepted ? "Face comparison submitted. Additional verification or review is still required."
    : `${body.attempts_remaining} attempts left. Consent remains selected for your next photo.`;
  if (body.status === "DOCUMENT_REQUIRED") {
    $("verdict").textContent = "Please retake your document photo";
    $("next").textContent = "The portrait on your document could not be used. Please provide a clearer document photo.";
    stopCamera();
    await refreshSession();
  }
  if (accepted) {
    if (HOSTED) {  // show the tick on the circle for a moment before the next step
      const stage = $("selfie-video").parentElement;
      stage.classList.add("captured");
      await wait(900);
      stage.classList.remove("captured");
    }
    stopCamera();
    state.current = null;
    if (body.status === "LIVENESS_REQUIRED") {
      // Keep the comparison verdict visible; refreshing moves the page on to the liveness step.
      await refreshSession();
    } else {
      setMode("done");
    }
  }
}

// Guided active liveness. The server picks a random sequence; for each step the page asks the server,
// a frame at a time, whether the person has done the movement (same geometry as the final check), and
// only moves on once two frames in a row show it. Raw (unmirrored) frames go back with each step index.
const STEP_TEXT = {
  LOOK_STRAIGHT: { say: "Look straight ahead.", cue: "" },
  TURN_LEFT: { say: "Turn your head to your left.", cue: "left",
    more: "Keep the camera still and turn only your head slightly.", wrong: "Turn to your left, following the arrow." },
  TURN_RIGHT: { say: "Turn your head to your right.", cue: "right",
    more: "Keep the camera still and turn only your head slightly.", wrong: "Turn to your right, following the arrow." },
  LOOK_UP: { say: "Lift your chin slightly.", cue: "up",
    more: "Keep your eyes and whole face visible to the camera.", wrong: "Lift your chin slightly, following the arrow." },
  LOOK_DOWN: { say: "Lower your chin slightly.", cue: "down",
    more: "Keep your eyes and whole face visible to the camera.", wrong: "Lower your chin slightly, following the arrow." },
};
const FACE_TEXT = {
  NO_FACE: "Tracking lost. Look straight ahead with your face in the oval.",
  MULTIPLE_FACES: "Only your face should be in view.",
  UNCLEAR: "Hold still with your whole face visible.",
};
// Global MOVE_CLOSER/MOVE_BACK messages concern document corners; face guidance needs its own wording.
const LIVENESS_RECOVERY = {
  MORE_LIGHT: "Move to brighter, even light.", REDUCE_LIGHT: "Move away from direct bright light.",
  EVEN_LIGHTING: "Face an even light source.", MOVE_CLOSER: "Move closer to the camera.",
  MOVE_BACK: "Move back so your whole face is visible.", CENTER_FACE: "Center your face in the oval.",
  HOLD_STILL: "Hold still for a clear picture.", FACE_CAMERA: "Look straight ahead with your whole face visible.",
  LOOK_STRAIGHT: "Look straight ahead.",
};
const HOLD_FRAMES = 2;

class LivenessStop extends Error {
  constructor(reason, result) { super(reason); this.reason = reason; this.result = result; }
}

function grabSmallFrame(maxWidth = 640) {
  const video = cameraElement("video");
  if (!video.videoWidth || !video.videoHeight) return Promise.resolve(null);
  const scale = Math.min(1, maxWidth / video.videoWidth);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(video.videoWidth * scale); canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
}

// The step list is not shown any more (one instruction at a time is clearer and fits small phones).
function renderDots(current, done) {
  if (current !== undefined) return;
  const steps = state.live.issued.steps;
  $("liveness-dots").hidden = false;
  $("liveness-dots").replaceChildren(...steps.map((step, index) => {
    const dot = document.createElement("li");
    dot.className = index < done ? "done" : index === current ? "current" : "";
    dot.textContent = STEP_TEXT[step.step] ? STEP_TEXT[step.step].say : step.instruction;
    return dot;
  }));
}

function showStep(index, kind) {
  const steps = state.live.issued.steps;
  const text = STEP_TEXT[steps[index].step] || { say: steps[index].instruction, cue: "" };
  $("liveness-step").textContent = kind === "center" ? "Look straight ahead." : text.say;
  $("liveness-cue").hidden = kind !== "move" || !text.cue;
  $("liveness-cue").className = `cue ${kind === "move" ? text.cue : ""}`;
  $("liveness-coach").textContent = kind === "move" ? `Step ${index} of ${steps.length - 1} · keep your whole face visible`
    : kind === "baseline" ? "Hold still." : "";
  coach(kind === "move" ? "Move slowly." : "Keep your face inside the oval.", 0);
}

function coach(text, progress, good = false) {
  $("liveness-hint").textContent = text;
  $("liveness-frame").classList.toggle("good", good);
  $("liveness-meter").hidden = progress === null;
  if (progress !== null) $("liveness-meter-fill").style.width = `${Math.round(progress * 100)}%`;
  if (HOSTED) setRing($("liveness-video").parentElement, good ? 1 : progress);
}

async function guideCall(index, blob) {
  const live = state.live, form = new FormData();
  form.append("challenge_id", live.issued.challenge_id);
  form.append("nonce", live.issued.nonce);
  form.append("step", String(index));
  form.append("frame", blob, "frame.jpg");
  if (live.baseline) form.append("baseline", live.baseline, "baseline.jpg");
  (live.baselineExtra || []).forEach((frame, index) => form.append("baseline_extra", frame, `baseline-${index + 1}.jpg`));
  return api(`/v1/kyc/${state.session.session_id}/liveness/guide`, { method: "POST", body: form });
}

function askForHelp(index, kind) {
  const step = state.live.issued.steps[index].step;
  const tips = kind === "move" ? [STEP_TEXT[step].more, "Move slowly and keep your whole face inside the oval.",
    "Keep the phone still at eye level and move only your head.", "Make sure your face is evenly lit."]
    : ["Hold the phone at eye level, about an arm's length away.", "Keep your whole face inside the oval.",
       "Find even light and remove anything covering your face."];
  $("liveness-help-tips").replaceChildren(...tips.map((tip) => {
    const item = document.createElement("li");
    item.textContent = tip;
    return item;
  }));
  $("liveness-help").hidden = false;
  coach("Paused.", null);
  return new Promise((resolve, reject) => { state.live.help = { resolve, reject }; });
}

function closeHelp(action) {
  const live = state.live;
  $("liveness-help").hidden = true;
  if (!live || !live.help) return;
  const help = live.help;
  live.help = null;
  if (action === "retry") help.resolve();
  else help.reject(new LivenessStop(action));
}

// Repeats until HOLD_FRAMES consecutive frames satisfy the step; returns those frames.
// kind: "baseline" (clear frontal face), "move" (the step's movement) or "center" (back to the baseline).
async function followStep(index, kind) {
  const live = state.live;
  const text = STEP_TEXT[live.issued.steps[index].step] || {};
  showStep(index, kind);
  let held = [], started = Date.now();
  for (;;) {
    if (state.mode !== "liveness" && !live.stopped) live.stopped = "CANCELLED";  // the page moved on
    if (live.stopped) throw new LivenessStop(live.stopped);
    const tick = Date.now();
    const blob = await grabSmallFrame();
    const result = blob ? await guideCall(index, blob) : null;
    if (live.stopped) throw new LivenessStop(live.stopped);
    let satisfied = false;
    if (result && !result.ok) {
      if (result.status === 409 || result.status === 404) throw new LivenessStop("CHALLENGE_CLOSED", result);
      if (result.status !== 0 && result.status !== 429 && result.status < 500) throw new LivenessStop("ERROR", result);
      coach("The connection is slow. Keep still…", null);
    } else if (result) {
      const body = result.body;
      const recovery = (body.instructions || []).map((code) => LIVENESS_RECOVERY[code]).find(Boolean);
      if (body.face !== "OK") {
        held = [];
        coach(recovery || FACE_TEXT[body.face] || FACE_TEXT.UNCLEAR, 0);
      } else {
        // An initial neutral guide has no reference yet and returns null on a valid frontal frame.
        // An explicit NOT_CENTERED (or any other movement state) must never count as neutral evidence.
        satisfied = kind === "baseline" ? body.state === null || body.state === "CENTERED"
          : body.state === (kind === "center" ? "CENTERED" : "DONE");
        const elapsed = Date.now() - started;
        const hint = satisfied ? (held.length + 1 >= HOLD_FRAMES ? "Step confirmed." : "Movement detected. Hold still.")
          : recovery || (body.state === "WRONG_DIRECTION" ? text.wrong || "Follow the arrow slowly."
          : kind !== "move" ? "Look straight ahead and hold still."
          : elapsed > state.nudgeAfterMs ? text.more || "Move only your head slightly." : "Keep going, slowly.");
        coach(hint, kind === "move" ? (satisfied ? 1 : body.progress) : (satisfied ? 1 : 0), satisfied);
      }
    }
    if (satisfied) {
      held.push(blob);
      if (held.length >= HOLD_FRAMES) return held;
    } else {
      held = [];
      if (Date.now() - started > state.helpAfterMs) {
        await askForHelp(index, kind);  // resolves on "Try this step again"; rejects on start over / cancel
        showStep(index, kind);
        started = Date.now();
        continue;
      }
    }
    await wait(state.guideIntervalMs - (Date.now() - tick));
  }
}

function stopLiveness(reason) {
  if (!state.live) return;
  state.live.stopped = reason;
  closeHelp(reason);
}

function endLiveness() {
  state.live = null;
  state.busy = false;
  $("liveness-help").hidden = true;
  $("liveness-cue").hidden = true;
  $("liveness-meter").hidden = true;
  $("liveness-dots").hidden = true;
  $("liveness-coach").textContent = "";
  updateButtons();
}

async function runLiveness() {
  if (state.busy || state.mode !== "liveness" || !state.stream) return;
  state.busy = true;
  $("result").hidden = true;
  $("liveness-tips").hidden = true;
  updateButtons();
  const id = state.session.session_id;
  const issued = await api(`/v1/kyc/${id}/liveness/challenge`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  if (!issued.ok) {
    endLiveness();
    $("liveness-tips").hidden = true;
    return showError(issued);
  }
  state.live = { issued: issued.body, baseline: null, baselineExtra: [], stopped: null, help: null };
  updateButtons();
  const frames = [], steps = [];
  try {
    renderDots(0, 0);
    const baseline = await followStep(0, "baseline");
    state.live.baseline = baseline[0];
    state.live.baselineExtra = baseline.slice(1);
    baseline.forEach((blob) => { frames.push(blob); steps.push(0); });
    const sequence = issued.body.steps;
    for (let index = 1; index < sequence.length; index++) {
      renderDots(index, index);
      const done = await followStep(index, "move");
      done.forEach((blob) => { frames.push(blob); steps.push(index); });
      renderDots(index + 1, index + 1);
      if (index < sequence.length - 1) await followStep(0, "center");
    }
  } catch (stop) {
    const reason = stop instanceof LivenessStop ? stop.reason : "ERROR";
    endLiveness();
    $("liveness-tips").hidden = true;
    $("liveness-step").textContent = reason === "CANCELLED" ? "" : "Press I'm ready to try again.";
    if (reason === "RESTART") return runLiveness();
    if (reason === "CHALLENGE_CLOSED") {
      $("result").hidden = false;
      $("verdict").className = "verdict retry";
      $("verdict").textContent = "Time ran out for this check";
      $("instructions").replaceChildren();
      $("scores").replaceChildren();
      $("next").textContent = `Press I'm ready to start a new check. ${issued.body.attempts_remaining} attempts left.`;
    } else if (reason === "ERROR") {
      showError(stop.result || { status: 0, body: { detail: "Something went wrong. Try again." } });
    }
    return;
  }
  $("liveness-step").textContent = "Checking…";
  coach("All steps done. Checking…", null, true);
  const form = new FormData();
  form.append("challenge_id", issued.body.challenge_id);
  form.append("nonce", issued.body.nonce);
  form.append("frame_steps", steps.join(","));
  frames.forEach((blob, index) => form.append("frames", blob, `frame-${index}.jpg`));
  const result = await api(`/v1/kyc/${id}/liveness`, { method: "POST", body: form });
  endLiveness();
  if (!result.ok) {
    $("liveness-tips").hidden = true;
    return showError(result);
  }
  showLiveness(result.body);
}

function showLiveness(body) {
  $("result").hidden = false;
  const retry = body.retry_allowed && body.status === "LIVENESS_REQUIRED";
  $("verdict").className = `verdict ${body.result === "PASS" ? "ok" : "retry"}`;
  $("verdict").textContent = retry ? "Please try the movement check again"
    : body.result === "FAIL" ? "The movement check did not pass"
    : body.result === "PASS" ? "Movement check passed" : "Movement check recorded · needs review";
  $("instructions").replaceChildren(...(body.instructions || []).map((code) => {
    const item = document.createElement("li");
    item.textContent = TEXT[code] || "Follow each instruction on screen.";
    return item;
  }));
  $("scores").replaceChildren();
  $("liveness-step").textContent = retry ? "Press I'm ready to try again." : "";
  $("liveness-tips").hidden = true;
  if (retry) {
    $("next").textContent = `${body.attempts_remaining} attempts left.`;
  } else {
    stopCamera();
    state.current = null;
    setMode("done");
    $("next").textContent = "Your capture is complete. We are checking your details.";
    if (body.status === "PROCESSING") state.pollTimer = setTimeout(refreshSession, 2000);
  }
}

function showResult(body) {
  $("result").hidden = false;
  const accepted = body.capture_status === "ACCEPTED";
  $("verdict").className = `verdict ${accepted ? "ok" : "retry"}`;
  $("verdict").textContent = accepted ? `${sideName(body.side)}: photo accepted` : `Please retake the ${sideName(body.side).toLowerCase()}`;
  $("instructions").replaceChildren(...body.instructions.map((code) => {
    const item = document.createElement("li");
    item.textContent = TEXT[code] || "Please take another clear document photo.";
    return item;
  }));
  $("scores").replaceChildren(...Object.entries(SCORE_LABELS).flatMap(([key, label]) => {
    const term = document.createElement("dt");
    term.textContent = label;
    const value = document.createElement("dd");
    const meter = document.createElement("span");
    meter.className = "meter";
    const fill = document.createElement("i");
    fill.style.width = `${Math.round(body.quality[key] * 100)}%`;
    meter.append(fill);
    const number = document.createElement("span");
    number.textContent = body.quality[key].toFixed(2);
    value.append(meter, number);
    return [term, value];
  }));
  if (accepted && state.lastBlob && typeof URL !== "undefined" && URL.createObjectURL) state.thumbs[body.side] = URL.createObjectURL(state.lastBlob);
  const remaining = state.sides.filter((side) => body.sides[side] !== "ACCEPTED");
  state.current = remaining[0] || null;
  renderSides(body.sides);
  $("next").textContent = state.current
    ? `Next: the ${sideName(state.current).toLowerCase()}. ${body.attempts_remaining} attempts left.`
    : "Photo quality passed for all sides. We are now checking your document details. Identity verification is still in progress.";
  if (!state.current) {
    stopCamera();
    $("hint").textContent = "Capture complete.";
  }
}

function showError(result) {
  $("result").hidden = false;
  $("verdict").className = "verdict retry";
  const detail = result.body && result.body.detail;
  $("verdict").textContent = typeof detail === "string" ? detail : `Request failed (${result.status}).`;
  $("instructions").replaceChildren();
  $("scores").replaceChildren();
  $("next").textContent = "";
  if (state.mode === "selfie" || state.mode === "document" || state.mode === "liveness") {
    cameraElement("hint").textContent = "Submission could not be completed. Check the message below and try again.";
  }
}

if (!HOSTED) $("session-form").addEventListener("submit", startSession);

// Development convenience: a link ending in #key=…&org=… pre-fills the form (e.g. from a QR code on
// the operator's screen). The fragment is never sent to any server, and it is removed from the
// address bar and this history entry at once.
(function prefillFromFragment() {
  if (HOSTED) return;
  if (typeof location === "undefined" || !location.hash || location.hash.length < 2) return;
  const params = new URLSearchParams(location.hash.slice(1));
  if (params.get("key")) $("api-key").value = params.get("key");
  if (params.get("org")) $("org-id").value = params.get("org");
  if (typeof history !== "undefined" && history.replaceState) history.replaceState(null, "", location.pathname);
})();
if (!HOSTED) $("resume-session").addEventListener("click", resumeSession);
$("refresh-session").addEventListener("click", refreshSession);
if (HOSTED) $("intro-continue").addEventListener("click", async () => {
  const chosen = state.chosenDocument || hostedContext.expected_document_type;
  $("intro-error").hidden = true;
  if (chosen !== hostedContext.expected_document_type) {
    $("intro-continue").disabled = true;
    const result = await api(`/v1/verification-sessions/${state.session.session_id}/document-type`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ document_type: chosen }) });
    $("intro-continue").disabled = false;
    if (!result.ok) {
      $("intro-error").textContent = (result.body && typeof result.body.detail === "string") ? result.body.detail : "That document can't be used now. Try again.";
      $("intro-error").hidden = false;
      return;
    }
    hostedContext.expected_document_type = result.body.expected_document_type;
    hostedContext.required_sides = result.body.required_sides;
    state.session.expected_document_type = result.body.expected_document_type;
  }
  state.introDone = true;
  prepareDocument();
});
if (HOSTED) $("handoff-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(handoffLink());
    $("handoff-copy").textContent = "Link copied";
  } catch (error) {
    $("handoff-copy").textContent = "Copy failed";
  }
  setTimeout(() => { $("handoff-copy").textContent = "Copy link"; }, 2000);
});

// --- Device rule set by the partner: "phone" (a computer shows a QR code), "desktop", or "any" ---
function onPhone() {
  if (typeof navigator === "undefined") return false;
  if (navigator.userAgentData && typeof navigator.userAgentData.mobile === "boolean" && navigator.userAgentData.mobile) return true;
  const agent = navigator.userAgent || "";
  // iPadOS reports a desktop Mac; a touch screen with several touch points gives it away.
  return /Android|iPhone|iPad|iPod|Mobile/i.test(agent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}
function handoffLink() {
  // The same secure link, opened on the phone; the token stays in the #fragment, which is never sent to a server.
  return `${location.origin}${location.pathname}#token=${encodeURIComponent(state.captureToken)}&organization=${encodeURIComponent(state.orgId)}`;
}
const HANDOFF_STATUS = {
  CREATED: "Waiting for your phone…", DOCUMENT_REQUIRED: "Continue on your phone…", DOCUMENT_PROCESSING: "Checking your document…",
  SELFIE_REQUIRED: "Document done. Take the selfie on your phone.", LIVENESS_REQUIRED: "Finish the movement check on your phone.",
  FACE_PROCESSING: "Checking…", MANUAL_REVIEW: "Finished on your phone. A reviewer is checking it. You can close this page.",
  VERIFIED: "Finished on your phone. You can close this page.", REJECTED: "Finished on your phone. You can close this page.",
};
function showHandoff(rule) {
  stopCamera();
  setMode("handoff");
  if (rule === "desktop") {
    $("handoff-title").textContent = "Open this on a computer";
    $("handoff-text").textContent = "This verification must be done on a computer with a camera. Open the link you were sent on your computer.";
    $("handoff-copy").hidden = true;
    return;
  }
  $("handoff-title").textContent = "Continue on your phone";
  $("handoff-text").textContent = "Scan this code with your phone's camera. Keep this page open.";
  if (window.KycQR) {
    window.KycQR.toDataURL(handoffLink(), { margin: 1, width: 464, errorCorrectionLevel: "M" })
      .then((url) => { $("handoff-qr").src = url; $("handoff-qr").hidden = false; })
      .catch(() => { $("handoff-text").textContent = "Copy the link and open it on your phone."; });
  }
  const poll = async () => {
    if (state.mode !== "handoff") return;
    const result = await api(`/v1/verification-sessions/${state.session.session_id}/capture-status`);
    if (result.ok) $("handoff-status").textContent = HANDOFF_STATUS[result.body.status] || "In progress on your phone…";
    if (result.ok && ["VERIFIED", "REJECTED", "MANUAL_REVIEW"].includes(result.body.status)) {
      // Finished on the phone: replace the QR code with a clear "done" screen on this computer.
      const km = hostedContext && hostedContext.locale === "km";
      $("handoff-qr").hidden = true;
      $("handoff-copy").hidden = true;
      $("handoff-done-icon").hidden = false;
      $("handoff").classList.add("final", result.body.status === "REJECTED" ? "bad" : "good");
      $("handoff-title").textContent = result.body.status === "REJECTED" ? (km ? "មិនអាចបញ្ចប់បានទេ" : "We couldn't finish")
        : (km ? "អ្នករួចរាល់ហើយ" : "You're all set");
      $("handoff-text").textContent = result.body.status === "MANUAL_REVIEW"
        ? (km ? "បានបញ្ចប់នៅលើទូរស័ព្ទ។ អ្នកត្រួតពិនិត្យកំពុងពិនិត្យ។" : "Finished on your phone. A reviewer is checking it.")
        : (km ? "បានបញ្ចប់នៅលើទូរស័ព្ទ។" : "Finished on your phone.");
      $("handoff-status").textContent = "";
      if (hostedContext && hostedContext.return_url) {
        $("return-link").href = hostedContext.return_url;
        $("return-link").hidden = false;
      }
      return;
    }
    if (!result.ok || !["VERIFIED", "REJECTED", "MANUAL_REVIEW", "EXPIRED", "CANCELLED"].includes(result.body.status)) setTimeout(poll, 4000);
  };
  poll();
}
$("biometric-consent").addEventListener("change", updateButtons);
$("document-consent").addEventListener("change", updateButtons);
$("shoot").addEventListener("click", async () => submit(await grabFrame()));
$("selfie-shoot").addEventListener("click", async () => submitSelfie(await grabFrame()));
$("liveness-start").addEventListener("click", runLiveness);
$("liveness-retry-step").addEventListener("click", () => closeHelp("retry"));
$("liveness-restart").addEventListener("click", () => stopLiveness("RESTART"));
$("liveness-cancel").addEventListener("click", () => stopLiveness("CANCELLED"));
$("file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (file) submit(await uploadable(file), "upload");
});
$("selfie-file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (file) submitSelfie(await uploadable(file));
});
window.addEventListener("pagehide", () => { stopPolling(); stopCamera(); });

// The link's token is kept on this device until the verification finishes, so closing the browser
// (iOS discards tab storage when the app is closed) and coming back resumes instead of failing.
// The server still enforces the token's own expiry; this copy is dropped after LINK_KEEP_MS at most.
const LINK_KEEP_MS = 24 * 60 * 60 * 1000;
const hostedLinkKey = () => `kyc-capture/${location.pathname.split("/").filter(Boolean).at(-1)}`;
function rememberedHostedLink(key) {
  for (const store of [globalThis.sessionStorage, globalThis.localStorage]) {
    try {
      const saved = JSON.parse(store?.getItem(key) || "null");
      if (saved?.token && (!saved.saved_at || Date.now() - saved.saved_at < LINK_KEEP_MS)) return saved;
    } catch (error) { /* storage unavailable or unreadable: ignore */ }
  }
  return null;
}
function rememberHostedLink(key, value) {
  for (const store of [globalThis.sessionStorage, globalThis.localStorage]) {
    try { store?.setItem(key, JSON.stringify({ ...value, saved_at: Date.now() })); } catch (error) { /* private mode */ }
  }
}
function forgetHostedLink() {
  for (const store of [globalThis.sessionStorage, globalThis.localStorage]) {
    try { store?.removeItem(hostedLinkKey()); } catch (error) { /* ignore */ }
  }
}

if (HOSTED) (async function loadHostedSession() {
  const identifier = location.pathname.split("/").filter(Boolean).at(-1);
  if (!/^[0-9a-f-]{36}$/i.test(identifier)) return showError({ status: 404, body: { detail: "Verification session not found." } });
  const storageKey = `kyc-capture/${identifier}`;
  try {
    const fragment = new URLSearchParams(location.hash.slice(1));
    const saved = rememberedHostedLink(storageKey);
    const token = fragment.get("token") || saved?.token;
    // Partner apps (POST /v1/verification-sessions) send `organization`; console and portal links send `org`.
    const organization = fragment.get("organization") || fragment.get("org") || saved?.organization;
    if (!token?.startsWith("kst_") || !organization) {
      // The secure token travels in the link's #fragment and is removed from the address bar once read,
      // so a copied address bar, another tab or device, or a messenger that drops fragments arrives without it.
      $("hosted-recovery").hidden = true;
      throw new Error("This link is incomplete. Open the full verification link you were sent again, on this device. An address copied from the browser bar will not work.");
    }
    state.captureToken = token;
    state.orgId = organization;
    rememberHostedLink(storageKey, { token, organization });
    history.replaceState(null, "", location.pathname);
    const context = await api(`/v1/verification-sessions/${identifier}/capture-context`);
    if (!context.ok) {
      if (context.status === 401) forgetHostedLink();
      throw new Error(context.status === 401 ? "This link has expired. Ask the service for a new verification link." : "Unable to load this verification. Try again.");
    }
    hostedContext = context.body;
    document.documentElement.lang = hostedContext.locale;
    $("tenant-name").textContent = hostedContext.branding.display_name;
    document.documentElement.style.setProperty("--accent", hostedContext.branding.color);
    $("environment-label").textContent = hostedContext.sandbox ? "Test mode" : "Secure verification";
    $("environment-label").classList.toggle("test", !!hostedContext.sandbox);
    $("hosted-notice").textContent = hostedContext.sandbox
      ? "Test mode: use test documents only. Results are not a real identity check."
      : hostedContext.locale === "km" ? "សូមផ្តល់ការយល់ព្រម រួចថតឯកសារ និងមុខរបស់អ្នក។" : "Give your consent, then capture your document and face.";
    const englishTitles = { "selfie-title": "Take a selfie", "liveness-title": "Movement check", "processing-title": "Verifying your ID",
      "shoot": "Take photo", "selfie-shoot": "Take selfie" };
    for (const [id, label] of Object.entries(englishTitles)) $(id).textContent = label;
    $("selfie-title").nextElementSibling.textContent = "Phone at eye level, an arm's length away. Both eyes visible.";
    if (hostedContext.locale === "km") {
      const labels = { "selfie-title": "ថតរូបមុខរបស់អ្នក", "liveness-title": "បញ្ជាក់ថាអ្នកកំពុងនៅទីនេះ",
        "processing-title": "កំពុងពិនិត្យឯកសាររបស់អ្នក", "result-title": "លទ្ធផល", "shoot": "ថតរូបឯកសារ",
        "selfie-shoot": "ថតរូបមុខ", "liveness-start": "ខ្ញុំរួចរាល់ហើយ", "liveness-cancel": "បោះបង់",
        "refresh-session": "ពិនិត្យស្ថានភាព", "return-link": "ត្រឡប់ទៅប្រព័ន្ធដើម", "liveness-restart": "ចាប់ផ្តើមម្តងទៀត",
        "hosted-recovery": "ប្រសិនបើការតភ្ជាប់ដាច់ សូមផ្ទុកទំព័រនេះឡើងវិញ ដើម្បីបន្តមុនពេលតំណផុតកំណត់។" };
      for (const [id, label] of Object.entries(labels)) $(id).textContent = label;
      $("document-consent").parentElement.querySelector("span").textContent = "ខ្ញុំយល់ព្រមឱ្យប្រើរូបថតឯកសារ ដើម្បីផ្ទៀងផ្ទាត់អត្តសញ្ញាណរបស់ខ្ញុំ។ ទិន្នន័យត្រូវបានអ៊ិនគ្រីប។";
      $("biometric-consent").parentElement.querySelector("span").textContent = "ខ្ញុំយល់ព្រមឱ្យប្រើរូបថតមុខ ដើម្បីប្រៀបធៀបជាមួយឯកសាររបស់ខ្ញុំ។ ទិន្នន័យត្រូវបានអ៊ិនគ្រីប។";
      OUTCOMES.VERIFIED = { css: "ok", text: "អត្តសញ្ញាណត្រូវបានផ្ទៀងផ្ទាត់", next: "បានបញ្ចប់។ អ្នកអាចត្រឡប់ទៅប្រព័ន្ធដើមបាន។" };
      OUTCOMES.MANUAL_REVIEW = { css: "retry", text: "ព័ត៌មានរបស់អ្នកកំពុងត្រូវបានត្រួតពិនិត្យ", next: "បុគ្គលិកនឹងពិនិត្យការផ្ទៀងផ្ទាត់របស់អ្នក។" };
      OUTCOMES.REJECTED = { css: "retry", text: "មិនអាចផ្ទៀងផ្ទាត់អត្តសញ្ញាណបានទេ", next: "សូមទាក់ទងប្រព័ន្ធដែលបានផ្ញើតំណនេះឱ្យអ្នក។" };
    }
    const response = await api(`/v1/verification-sessions/${identifier}/capture-status`);
    if (!response.ok) throw new Error("This verification is unavailable or expired. Ask the service for a new link.");
    state.session = response.body;
    const rule = hostedContext.capture_device || "any";
    const open = ["CREATED", "DOCUMENT_REQUIRED", "SELFIE_REQUIRED", "LIVENESS_REQUIRED"].includes(state.session.status);
    if (open && ((rule === "phone" && !onPhone()) || (rule === "desktop" && onPhone()))) return showHandoff(rule);
    await followSession();
  } catch (error) {
    stopCamera();
    $("hosted-notice").textContent = "This verification could not be opened.";
    showError({ status: 0, body: { detail: error.message || "Unable to continue this verification." } });
    // Same centred layout as the finish screen: icon, short title, then what to do.
    $("setup").hidden = true;
    $("result").classList.add("final", "bad", "link-error");
    $("finish-icon").hidden = false;
    $("result-title").textContent = hostedContext?.locale === "km" ? "មិនអាចបើកតំណនេះបានទេ" : "We can't open this link";
  }
})();
