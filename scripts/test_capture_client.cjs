'use strict';
// Dependency-free flow checks with a simulated DOM/API/camera. This does not test
// physical cameras, CSS rendering, browser permissions or real face inference.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
let capturedFrames = 0;
class Element {
  constructor(id) { this.id = id; this.value = ''; this.hidden = false; this.disabled = false; this.checked = false; this.textContent = ''; this.children = []; this.listeners = {}; this.videoWidth = 640; this.videoHeight = 480; this.style = { setProperty() {} }; this.classList = { toggle() {} }; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  reportValidity() { return true; }
  replaceChildren(...children) { this.children = children; }
  append(...children) { this.children.push(...children); }
  querySelector() { return submitButton; }
  play() { return Promise.resolve(); }
  getContext() { return { drawImage() {} }; }
  toBlob(callback) { callback(new Blob([`camera-${++capturedFrames}`], { type: 'image/jpeg' })); }
}
const html = fs.readFileSync('src/kyc/web/capture/index.html', 'utf8');
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
assert.equal(ids.length, new Set(ids).size, 'HTML IDs must be unique');
const elements = Object.fromEntries(ids.map(id => [id, new Element(id)]));
const submitButton = new Element('create-session');
let queue = [], requests = [], cameraRequests = [], stopped = 0, timers = [];
const sessionId = '01234567-1234-4123-8123-123456789012';
const session = status => ({ session_id: sessionId, expected_document_type: 'KH_PASSPORT', status, expires_at: new Date(Date.now() + 600000).toISOString() });
const context = vm.createContext({
  document: { getElementById: id => { assert.ok(elements[id], 'Unknown element ' + id); return elements[id]; }, createElement: tag => new Element(tag) },
  window: { addEventListener(name, callback) { this[name] = callback; } },
  navigator: { mediaDevices: { async getUserMedia(options) { cameraRequests.push(options); return { getTracks: () => [{ stop() { stopped++; } }] }; } } },
  fetch: async (path, options) => { requests.push({ path, options }); assert.ok(queue.length, 'Unexpected request ' + path); const response = queue.shift(); return { ok: response.status < 400, status: response.status, json: async () => response.body }; },
  FormData, Blob, Float32Array, Date, setTimeout: callback => { timers.push(callback); return timers.length; }, clearTimeout() {}, requestAnimationFrame() {},
});
vm.runInContext(fs.readFileSync('src/kyc/web/capture/capture.js', 'utf8'), context);
const run = source => vm.runInContext(source, context);
const enqueue = (body, status = 200) => queue.push({ body, status });
(async () => {
  elements['api-key'].value = 'a'.repeat(32);
  elements['org-id'].value = '01234567-1234-4123-8123-123456789013';
  elements['existing-session-id'].value = sessionId;
  enqueue(session('SELFIE_REQUIRED'));
  await run('resumeSession()');
  assert.equal(run('state.mode'), 'selfie');
  assert.equal(cameraRequests.at(-1).video.facingMode.ideal, 'user');
  assert.equal(elements['biometric-consent'].checked, false);
  assert.equal(elements['selfie-file'].disabled, true);
  const beforeNoConsent = requests.length;
  await run('submitSelfie(new Blob(["face"], {type: "image/jpeg"}))');
  assert.equal(requests.length, beforeNoConsent, 'Consent must be checked before upload');
  elements['biometric-consent'].checked = true;
  run('updateButtons()');
  assert.equal(elements['selfie-file'].disabled, false);
  enqueue({ capture_status: 'RECAPTURE', status: 'SELFIE_REQUIRED', instructions: ['CENTER_FACE'], attempts_remaining: 9, comparison: null });
  await run('submitSelfie(new Blob(["face"], {type: "image/jpeg"}))');
  assert.equal(run('state.mode'), 'selfie');
  assert.equal(elements.instructions.children[0].textContent, 'Center your face inside the oval.');
  assert.equal(requests.at(-1).options.body.get('biometric_consent'), 'true');
  assert.equal(elements['selfie-file'].disabled, false, 'Recapture stays available');
  enqueue({ capture_status: 'RECAPTURE', status: 'DOCUMENT_REQUIRED', instructions: ['RECAPTURE_DOCUMENT_WITH_CLEAR_PORTRAIT'], attempts_remaining: 8, comparison: null });
  enqueue(session('DOCUMENT_REQUIRED'));
  enqueue({ document_types: [{ type: 'KH_PASSPORT', required_sides: ['DATA_PAGE'] }] });
  await run('submitSelfie(new Blob(["face"], {type: "image/jpeg"}))');
  assert.equal(run('state.mode'), 'document');
  assert.equal(run('state.current'), 'DATA_PAGE');
  assert.equal(cameraRequests.at(-1).video.facingMode.ideal, 'environment');
  const quality = Object.fromEntries(['blur_score', 'glare_score', 'brightness_score', 'shadow_score', 'document_coverage', 'perspective_score', 'resolution_score', 'overall_quality'].map(key => [key, .9]));
  assert.equal(elements.file.disabled, true, 'Document upload waits for document consent');
  const beforeDocumentConsent = requests.length;
  await run('submit(new Blob(["doc"], {type: "image/jpeg"}))');
  assert.equal(requests.length, beforeDocumentConsent, 'Document consent must be checked before upload');
  elements['document-consent'].checked = true;
  run('updateButtons()');
  assert.equal(elements.file.disabled, false);
  enqueue({ session_id: sessionId, scope: 'DOCUMENT_PROCESSING', policy_version: 'DOCUMENT-CONSENT-2026.10.1', granted_at: new Date().toISOString() }, 201);
  enqueue({ capture_status: 'ACCEPTED', side: 'DATA_PAGE', status: 'DOCUMENT_PROCESSING', instructions: [], quality, sides: { DATA_PAGE: 'ACCEPTED' }, attempts_remaining: 19 });
  enqueue(session('DOCUMENT_PROCESSING'));
  await run('submit(new Blob(["doc"], {type: "image/jpeg"}))');
  assert.equal(requests.at(-3).path, `/v1/kyc/${sessionId}/consent`, 'Consent is recorded before the first document upload');
  assert.equal(JSON.parse(requests.at(-3).options.body).scope, 'DOCUMENT_PROCESSING');
  assert.equal(run('state.mode'), 'processing');
  assert.ok(timers.length, 'Processing schedules a refresh');
  assert.equal(elements.verdict.textContent, 'Photo page: photo accepted', 'Capture acceptance describes the photo');
  assert.match(elements.next.textContent, /Photo quality passed.*checking your document details.*Identity verification is still in progress/,
    'Passing photo quality does not claim that identity verification is complete');
  assert.doesNotMatch(elements.next.textContent, /DOCUMENT_PROCESSING/, 'The capture handoff uses plain language');
  enqueue(session('SELFIE_REQUIRED'));
  await run('refreshSession()');
  assert.equal(run('state.mode'), 'selfie');
  assert.equal(elements['biometric-consent'].checked, false, 'New face stage resets consent');
  elements['biometric-consent'].checked = true;
  run('updateButtons()');
  enqueue({ capture_status: 'ACCEPTED', status: 'LIVENESS_REQUIRED', instructions: [], attempts_remaining: 7, comparison: { score: .9, metric: 'COSINE_SIMILARITY', result: 'REVIEW', calibrated: false } });
  enqueue(session('LIVENESS_REQUIRED'));
  await run('submitSelfie(new Blob(["face"], {type: "image/jpeg"}))');
  assert.equal(run('state.mode'), 'liveness', 'Accepted selfie continues to liveness');
  assert.equal(cameraRequests.at(-1).video.facingMode.ideal, 'user');
  assert.equal(elements['selfie-file'].disabled, true);
  assert.equal(elements['liveness-start'].disabled, false);
  assert.equal(elements.scores.children.length, 0, 'No similarity percentage displayed');
  assert.match(elements.verdict.textContent, /comparison needs review/);
  // Guided liveness: the server confirms each step frame by frame; a step needs two good frames in a row,
  // and the person looks straight again between steps. Two frames per step are submitted, nonce echoed back.
  run('state.guideIntervalMs = 0');
  const challenge = { challenge_id: '11111111-1111-4111-8111-111111111111', nonce: 'n'.repeat(43), attempts_remaining: 4,
    steps: [{ index: 0, step: 'LOOK_STRAIGHT', instruction: 'Look straight at the camera.' },
            { index: 1, step: 'TURN_RIGHT', instruction: 'Slowly turn your head to your right.' },
            { index: 2, step: 'LOOK_DOWN', instruction: 'Tilt your head down slightly.' },
            { index: 3, step: 'TURN_LEFT', instruction: 'Slowly turn your head to your left.' }] };
  const guide = (state, face = 'OK', progress = 0, instructions = []) => enqueue({ step: 'ANY', face, state, progress, instructions });
  const centre = () => { guide('CENTERED'); guide('CENTERED'); };
  const flush = async () => { for (let i = 0; i < 50; i++) await new Promise(resolve => setImmediate(resolve)); };
  run('globalThis.coachingMessages = []; const originalCoach = coach; coach = (...args) => { coachingMessages.push(args[0]); return originalCoach(...args); }');
  assert.doesNotMatch(run('JSON.stringify(STEP_TEXT)'), /floor|ceiling|shoulder|further|higher/,
    'Movement guidance keeps the face visible and avoids exaggerated rotations');
  assert.equal(run('STEP_TEXT.LOOK_DOWN.say'), 'Lower your chin slightly.');
  assert.equal(run('STEP_TEXT.LOOK_UP.say'), 'Lift your chin slightly.');
  enqueue(challenge);
  guide('NOT_CENTERED', 'OK', 0, ['LOOK_STRAIGHT']);             // an explicit centering failure must not count
  guide(null); guide(null);                                    // baseline: two clear frontal frames
  guide(null, 'UNCLEAR', 0, ['MORE_LIGHT']);
  guide(null, 'UNCLEAR', 0, ['MOVE_BACK']);
  guide(null, 'UNCLEAR', 0, ['MOVE_CLOSER']);
  guide('WRONG_DIRECTION'); guide('DONE'); guide('KEEP_GOING', 'OK', .5); guide('DONE'); guide('DONE');  // a lapse resets the hold
  centre();
  guide(null, 'NO_FACE'); guide('DONE'); guide('DONE');       // LOOK_DOWN, after the face briefly left the frame
  centre();
  guide('DONE'); guide('DONE');                                // TURN_LEFT: last step, no centring after it
  enqueue({ status: 'LIVENESS_REQUIRED', result: 'REVIEW', retry_allowed: true, attempts_remaining: 3,
            instructions: ['FOLLOW_EACH_INSTRUCTION'], reason_codes: ['CHALLENGE_NOT_COMPLETED'] });
  const before = requests.length;
  await run('runLiveness()');
  assert.equal(queue.length, 0, 'Every scripted guidance answer was used');
  const guided = requests.slice(before + 1, -1).map(request => request.options.body);
  assert.ok(requests.slice(before + 1, -1).every(request => request.path.endsWith('/liveness/guide')));
  assert.equal(guided[0].get('step'), '0');
  assert.equal(guided[0].get('baseline'), null, 'The baseline frame is captured first');
  const firstMovement = guided.find(form => form.get('step') === '1');
  assert.ok(firstMovement.get('baseline'), 'Movement checks compare against the baseline frame');
  assert.equal(firstMovement.get('nonce'), challenge.nonce);
  const upload = requests.at(-1).options.body;
  assert.equal(upload.get('nonce'), challenge.nonce);
  assert.equal(upload.get('frame_steps'), '0,0,1,1,2,2,3,3');
  assert.equal(upload.getAll('frames').length, 8);
  assert.notEqual(await guided[0].get('frame').text(), await upload.getAll('frames')[0].text(),
    'An explicitly uncentered frame is not submitted as neutral evidence');
  for (const form of guided.filter(form => form.get('baseline'))) {
    assert.equal(await form.get('baseline').text(), await upload.getAll('frames')[0].text(),
      'Guidance uses the same first neutral frame as the final server check');
    assert.equal(form.getAll('baseline_extra').length, 1, 'Guidance sends the complete neutral pair');
    assert.equal(await form.getAll('baseline_extra')[0].text(), await upload.getAll('frames')[1].text(),
      'Guidance and final submission calibrate against the same second neutral frame');
  }
  for (const message of ['Look straight ahead.', 'Move to brighter, even light.',
    'Move back so your whole face is visible.', 'Move closer to the camera.']) {
    assert.ok(run('coachingMessages').includes(message), `Specific server recovery guidance shown: ${message}`);
  }
  assert.equal(run('state.mode'), 'liveness', 'Retry keeps the liveness step open');
  assert.equal(run('state.live'), null);
  assert.equal(elements['liveness-tips'].hidden, false, 'Tips are shown again before a retry');
  assert.match(elements.verdict.textContent, /try the movement check again/);
  // The challenge runs out mid-check: say so and offer a new one.
  enqueue(challenge);
  guide(null); guide(null);
  enqueue({ detail: 'The challenge expired.', reason_code: 'CHALLENGE_EXPIRED' }, 409);
  await run('runLiveness()');
  assert.match(elements.verdict.textContent, /Time ran out/);
  assert.equal(run('state.busy'), false);
  // No progress for too long: a help card pauses the check; "Try this step again" keeps the same challenge.
  run('state.helpAfterMs = -1');
  enqueue(challenge);
  guide(null); guide(null);
  guide('KEEP_GOING', 'OK', .25);
  const pending = run('runLiveness()');
  await flush();
  assert.equal(elements['liveness-help'].hidden, false, 'Help card shown when the step is not followed');
  assert.equal(elements['liveness-help-tips'].children.length, 4);
  assert.match(elements['liveness-help-tips'].children[0].textContent, /camera still.*head slightly/);
  guide('DONE'); guide('DONE'); centre(); guide('DONE'); guide('DONE'); centre(); guide('DONE'); guide('DONE');
  enqueue({ status: 'PROCESSING', result: 'REVIEW', retry_allowed: false, attempts_remaining: 2, instructions: [], score: 1 });
  elements['liveness-retry-step'].listeners.click();
  await pending;
  assert.equal(elements['liveness-help'].hidden, true);
  assert.equal(requests.filter(request => request.path.endsWith('/liveness/challenge')).length, 3, 'Retrying a step needs no new challenge');
  assert.equal(run('state.mode'), 'done');
  assert.equal(run('state.stream'), null);
  assert.match(elements.verdict.textContent, /needs review/);
  assert.equal(elements.scores.children.length, 0, 'No liveness score displayed');
  assert.ok(stopped >= 4, 'Camera tracks stop at stage handoffs');
  enqueue(session('NFC_REQUIRED'));
  await run('resumeSession()');
  assert.equal(run('state.mode'), 'processing');
  assert.match(elements['processing-info'].textContent, /browser cannot read ePassport chips.*authorized NFC capture device/, 'Chip step explains the browser limitation and authorized-device handoff');
  enqueue(session('PROCESSING'));
  await run('resumeSession()');
  assert.equal(run('state.mode'), 'processing', 'Waiting for the risk decision keeps polling');
  assert.match(elements['processing-info'].textContent, /Checking your details/);
  enqueue(session('MANUAL_REVIEW'));
  enqueue({ status: 'MANUAL_REVIEW', face_comparison: { result: 'REVIEW', score: .9 },
            decision: { result: 'REVIEW', reason_codes: ['FACE_MATCH_UNCALIBRATED'] } });
  await run('refreshSession()');
  assert.match(elements.verdict.textContent, /being reviewed/, 'Decided session shows the outcome');
  assert.doesNotMatch(elements.next.textContent + elements.verdict.textContent, /FACE_MATCH|REVIEW/, 'No reason codes for the person');
  enqueue(session('VERIFIED'));
  enqueue({ status: 'VERIFIED', decision: { result: 'PASS', reason_codes: ['DOCUMENT_VALID'] } });
  await run('resumeSession()');
  assert.match(elements.verdict.textContent, /Identity verified/);
  assert.match(elements.verdict.className, /ok/);
  assert.equal(elements.scores.children.length, 0, 'Verified outcomes clear photo quality meters');
  run('state.sides = ["FRONT", "BACK"]');
  await run(`showResult(${JSON.stringify({ capture_status: 'ACCEPTED', side: 'BACK', status: 'DOCUMENT_PROCESSING',
    instructions: [], quality, sides: { FRONT: 'ACCEPTED', BACK: 'ACCEPTED' }, attempts_remaining: 18 })})`);
  assert.equal(elements.verdict.textContent, 'Back side: photo accepted');
  assert.equal(elements.scores.children.length, 16, 'Accepted document photos display their quality checks');
  enqueue(session('REJECTED'));
  enqueue({ status: 'REJECTED', decision: { result: 'FAIL', reason_codes: ['LIVENESS_FAILED'] } });
  await run('refreshSession()');
  assert.equal(run('state.mode'), 'done');
  assert.equal(elements.verdict.textContent, 'We could not verify your identity');
  assert.equal(elements.scores.children.length, 0, 'Rejected outcomes clear previous photo quality meters');
  assert.equal(elements.instructions.children.length, 0, 'Final outcomes clear earlier capture instructions');
  assert.doesNotMatch(elements.next.textContent + elements.verdict.textContent, /LIVENESS_FAILED|FAIL|REJECTED/,
    'Rejected outcomes keep diagnostic codes out of the person-facing page');
  context.navigator.mediaDevices.getUserMedia = async () => { throw new Error('Camera blocked'); };
  enqueue(session('SELFIE_REQUIRED'));
  await run('resumeSession()');
  assert.equal(run('state.stream'), null);
  assert.equal(elements['biometric-consent'].checked, false);
  elements['biometric-consent'].checked = true;
  run('updateButtons()');
  assert.equal(elements['selfie-shoot'].disabled, true);
  assert.equal(elements['selfie-file'].disabled, false, 'Upload remains available without camera');
  enqueue({ detail: 'Face processing unavailable.', reason_code: 'FACE_MODELS_UNAVAILABLE' }, 503);
  await run('submitSelfie(new Blob(["face"], {type: "image/jpeg"}))');
  assert.equal(run('state.busy'), false);
  assert.equal(elements['selfie-file'].disabled, false, 'Failed submission unlocks controls');
  assert.match(elements.verdict.textContent, /unavailable/);
  assert.match(elements['selfie-hint'].textContent, /could not be completed/);
  assert.equal(queue.length, 0);
  context.window.pagehide();
  console.log('Capture UI smoke passed: document and biometric consent, resume, recapture, document handoff/polling, cameras, review, guided liveness steps/help/timeout/retry/finish, unavailable engine, stopped streams and no probability.');
})().catch(error => { console.error(error); process.exitCode = 1; });
