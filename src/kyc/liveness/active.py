"""Active liveness assessment: challenge completion, 3D geometry, replay and identity continuity.

Frames must be raw, unmirrored camera frames. The policy is versioned and, until it is
calibrated on presentation-attack data, can return at best REVIEW; it can still return
FAIL for byte-identical replay. Flat geometry is a heuristic, not proof of a photo:
uncalibrated findings go to review. Thresholds never leave the server.
"""

from dataclasses import dataclass, field, replace

from PIL import Image

from kyc.biometrics import compare_embeddings
from kyc.biometrics.types import FaceAssessment, FaceDetection, FaceEmbedding, FaceMatchPolicy
from kyc.biometrics.quality import UNVERIFIED_REASONS, assess_face_quality
from kyc.domain.enums import CheckResult
from kyc.liveness.challenge import BASELINE
from kyc.liveness.geometry import PoseSample, median_pose, pose

# Expected sign of the pose change for each movement (frames are unmirrored). The nose tip stands in
# front of the eye/mouth plane: looking up lifts it toward the eye line (b falls), looking down lowers
# it toward the mouth (b rises).
DIRECTIONS = {"TURN_LEFT": ("a", 1), "TURN_RIGHT": ("a", -1), "LOOK_UP": ("b", -1), "LOOK_DOWN": ("b", 1)}
# What this method can and cannot detect, reported with every result (spec §14 "where supported").
COVERAGE = {
    "PRINTED_PHOTO": "PARTIAL_GEOMETRY_HEURISTIC",
    "PHOTO_ON_SCREEN": "PARTIAL_GEOMETRY_HEURISTIC",
    "VIDEO_REPLAY": "PARTIAL_RANDOM_CHALLENGE_AND_NONCE",
    "SCREEN_OR_DEVICE_REPLAY": "PARTIAL_RANDOM_CHALLENGE_AND_NONCE",
    "MASK_3D": "NOT_SUPPORTED",
    "VIRTUAL_CAMERA_INJECTION": "PARTIAL_SINGLE_USE_NONCE_AND_TTL",
    "AI_GENERATED_MEDIA": "NOT_SUPPORTED",
}


@dataclass(frozen=True)
class ActiveLivenessPolicy:
    version: str = "ACTIVE-GEOMETRY-2026.12.19"
    calibrated: bool = False
    movement: float = 0.08           # minimum directed change of a (≈10° head turn)
    # Minimum change of b for LOOK_UP / LOOK_DOWN. Real faces show less vertical change per degree than
    # sideways (the mouth stands in front of the eye line, so a tilt moves both ends), and people in front
    # of a laptop tilt little: at 0.08 they timed out on up/down while turns passed. A flat photo tilted
    # even 40° changes b by under 0.05 while its eye/mouth aspect changes by over 50%, which the planar
    # check flags, so 0.055 stays above what a tilted print produces.
    vertical_movement: float = 0.055
    # Minimum fall of b for LOOK_UP only. With a phone held below the face, lifting the chin moves the nose
    # toward the eye line far less than lowering it moves it toward the mouth: a recorded phone session
    # (2026-12-19) reached about +0.09 looking down but only 0.04–0.05 looking up, so LOOK_UP timed out
    # while every other step passed. 0.04 is still near the 0.05 ceiling a tilted flat photo produces, so the
    # planar check (eye/mouth aspect change without nose movement) remains the guard against prints.
    up_movement: float = 0.04
    # How far the neutral (step 0) face may be turned sideways, judged on the median of its frames. 0.04 (≈5°)
    # refused people looking at a laptop screen beside the camera ("Baseline not frontal") after the live check
    # had said "Face detected". Movement is measured from this neutral pose, so a small offset does not help a
    # spoof; positioning feedback now asks for a straight look inside this limit before the challenge starts.
    frontal_limit: float = 0.06
    planar_deformation: float = 0.12  # eye/mouth triangle aspect change that should move the nose
    planar_invariance: float = 0.06   # …while the nose stays within this (flat-face signature)
    min_frames: int = 4
    max_frames: int = 12
    stable_frames_per_step: int = 2


@dataclass
class LivenessOutcome:
    result: CheckResult
    score: float
    reason_codes: list[str]
    retryable: bool
    attack_type: str | None = None
    steps: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    instructions: list[str] = field(default_factory=list)
    # Server-side only: measured head pose per step and the thresholds applied, for tuning and
    # review. Stored with the check; never returned to clients ("thresholds never leave the server").
    diagnostics: dict = field(default_factory=dict)
    # Private request-memory values. Only the encrypted template may be retained.
    live_embedding: FaceEmbedding | None = field(default=None, repr=False)
    live_quality: FaceAssessment | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Guidance:
    """Advisory, per-frame feedback while the person follows a step; never evidence."""
    state: str        # DONE | HOLDING | KEEP_GOING | WRONG_DIRECTION; CENTERED | NOT_CENTERED for the baseline
    progress: float   # 0–1 in quarter steps, so the threshold itself is not disclosed


def guide(baseline: PoseSample, sample: PoseSample, step: str,
          policy: ActiveLivenessPolicy | None = None, *, holding: bool = False) -> Guidance:
    """DONE uses exactly the final evidence threshold; HOLDING is advisory only.

    A small exit margin stops the displayed instruction from oscillating at the
    boundary. A HOLDING frame must never count toward the required evidence hold.
    """
    policy = policy or ActiveLivenessPolicy()
    if step == BASELINE:
        offset = max(abs(sample.a - baseline.a), abs(sample.b - baseline.b))
        if offset <= policy.movement / 2:
            return Guidance("CENTERED", 1.0)
        if holding and offset <= policy.movement * 0.6:
            return Guidance("HOLDING", 0.75)
        return Guidance("NOT_CENTERED", 0.0)
    axis, sign = DIRECTIONS[step]
    move = sign * (getattr(sample, axis) - getattr(baseline, axis))
    needed = required_movement(policy, step)
    if move >= needed:
        return Guidance("DONE", 1.0)
    if holding and move >= needed * 0.8:
        return Guidance("HOLDING", 0.75)
    if move <= -needed / 2:
        return Guidance("WRONG_DIRECTION", 0.0)
    return Guidance("KEEP_GOING", min(0.75, max(0.0, move / needed)) // 0.25 * 0.25)


def required_movement(policy: ActiveLivenessPolicy, step: str) -> float:
    """The evidence threshold for one movement: `a` for turns, `b` for looking up or down."""
    if step == "LOOK_UP":
        return policy.up_movement
    return policy.vertical_movement if DIRECTIONS[step][0] == "b" else policy.movement


def movement_visibility(image: Image.Image, face: FaceDetection) -> FaceAssessment:
    """Require a usable visible face without rejecting the requested head turn.

    Keep the existing size, crop, illumination, focus and landmark checks. The
    frontal-pose gate belongs to neutral capture; applying it during movement
    would conflict with the very action the person was asked to perform.
    Predicted landmarks still cannot establish eye visibility or lack of occlusion.
    """
    quality = assess_face_quality(image, [face])
    reasons = [code for code in quality.reason_codes if code != "FACE_POSE_UNACCEPTABLE"]
    # Tilting the head moves the face up or down in the frame and stretches its box: a person lifting
    # their chin toward a laptop camera was refused frame after frame ("center your face", "move back"),
    # which reset the step. Framing is not evidence of liveness; what movement needs is the eyes, nose
    # and mouth in view, so the selfie's centring and box-edge rules give way to that.
    if {"FACE_OFF_CENTER", "FACE_CROPPED"} & set(reasons) and _landmarks_in_view(image, face):
        reasons = [code for code in reasons if code not in ("FACE_OFF_CENTER", "FACE_CROPPED")]
    failures = set(reasons).difference(UNVERIFIED_REASONS)
    instructions = tuple(instruction for instruction in quality.instructions
                         if (instruction != "FACE_CAMERA" or "FACE_LANDMARKS_UNRELIABLE" in failures)
                         and (instruction not in ("CENTER_FACE", "MOVE_BACK")
                              or failures & {"FACE_OFF_CENTER", "FACE_CROPPED", "FACE_TOO_CLOSE", "FACE_OUTSIDE_IMAGE",
                                             "FACE_NOT_DETECTED"}))
    return replace(quality, accepted=not failures, reason_codes=tuple(reasons), instructions=instructions)


# Movement frames: every landmark at least this far (share of the image size) inside the frame edge.
LANDMARK_EDGE_MARGIN = 0.04


def _landmarks_in_view(image: Image.Image, face: FaceDetection) -> bool:
    width, height = image.size
    return all(width * LANDMARK_EDGE_MARGIN <= x <= width * (1 - LANDMARK_EDGE_MARGIN)
               and height * LANDMARK_EDGE_MARGIN <= y <= height * (1 - LANDMARK_EDGE_MARGIN)
               for x, y in face.landmarks)


def _retry(reasons, steps=(), instructions=("FOLLOW_EACH_INSTRUCTION",), metrics=None) -> LivenessOutcome:
    return LivenessOutcome(CheckResult.REVIEW, 0.0, list(reasons), True, steps=list(steps),
                           instructions=list(instructions), metrics=metrics or {})


def assess(frames: list[tuple[int, Image.Image, str]], steps: tuple[str, ...], engine,
           reference: FaceEmbedding | None, match_policy: FaceMatchPolicy,
           policy: ActiveLivenessPolicy | None = None) -> LivenessOutcome:
    """frames: (step index, image, sha256 of the uploaded bytes)."""
    policy = policy or ActiveLivenessPolicy()
    diagnostics: dict = {}
    outcome = _assess(frames, steps, engine, reference, match_policy, policy, diagnostics)
    outcome.diagnostics = diagnostics
    return outcome


def _pose_values(sample: PoseSample) -> dict:
    return {"a": round(sample.a, 4), "b": round(sample.b, 4)}


def _assess(frames, steps, engine, reference, match_policy, policy: ActiveLivenessPolicy,
            diagnostics: dict) -> LivenessOutcome:
    """Fills `diagnostics` with what was measured, as far as the check got."""
    if not policy.min_frames <= len(frames) <= policy.max_frames:
        return _retry(["FRAME_COUNT_INVALID"])
    if any(not 0 <= index < len(steps) for index, _, _ in frames):
        return _retry(["FRAME_STEP_INVALID"])
    indexes = [index for index, _, _ in frames]
    if indexes != sorted(indexes):
        return _retry(["FRAME_SEQUENCE_INVALID"])
    hashes = [digest for _, _, digest in frames]
    if len(set(hashes)) == 1:
        # One image submitted for every step: a still replay, not a live capture.
        return LivenessOutcome(CheckResult.FAIL, 0.0, ["STATIC_IMAGE_REPLAY"], False, attack_type="STATIC_REPLAY",
                               metrics={"frames": len(frames), "unique_frames": 1})

    samples: dict[int, list[PoseSample]] = {}
    observed: dict[int, list[PoseSample | None]] = {}
    detections = []
    reasons: list[str] = []
    visibility_reasons: list[str] = []
    corrections: list[str] = []
    for frame_number, (index, image, _) in enumerate(frames):
        faces = engine.detect(image)
        if len(faces) != 1:
            observed.setdefault(index, []).append(None)
            reasons.append("MULTIPLE_FACES" if faces else "NO_FACE_IN_FRAME")
            corrections.append("ONE_FACE_ONLY" if faces else "CENTER_FACE")
            continue
        try:
            sample = pose(faces[0].landmarks)
        except ValueError:
            observed.setdefault(index, []).append(None)
            reasons.append("LANDMARKS_UNUSABLE")
            corrections.append("FACE_CAMERA")
            continue
        if index != 0:
            quality = movement_visibility(image, faces[0])
            if not quality.accepted:
                # Keep geometry for the existing presentation-attack heuristic,
                # but never count this unusable observation as movement evidence.
                samples.setdefault(index, []).append(sample)
                observed.setdefault(index, []).append(None)
                visibility_reasons.extend(reason for reason in quality.reason_codes if reason not in UNVERIFIED_REASONS)
                corrections.extend(quality.instructions)
                continue
        samples.setdefault(index, []).append(sample)
        observed.setdefault(index, []).append(sample)
        detections.append((frame_number, index, image, faces[0]))
    if "MULTIPLE_FACES" in reasons:
        return _retry(["MULTIPLE_FACES"], instructions=["ONLY_YOU_IN_FRAME"])
    if reasons:
        return _retry(sorted(set(reasons)), instructions=list(dict.fromkeys(corrections)))
    if 0 not in samples:
        return _retry(sorted(set(reasons)) or ["BASELINE_NOT_CAPTURED"], instructions=["LOOK_STRAIGHT", "MORE_LIGHT"])

    diagnostics["baseline"] = {**_pose_values(median_pose(samples[0])), "frames": len(samples[0]),
                               "frontal_limit": policy.frontal_limit}
    if len(samples[0]) < policy.stable_frames_per_step:
        return _retry(["BASELINE_NOT_STABLE"], instructions=["HOLD_STILL", "LOOK_STRAIGHT"])
    if abs(median_pose(samples[0]).a) > policy.frontal_limit:
        return _retry(["BASELINE_NOT_FRONTAL"], instructions=["LOOK_STRAIGHT"])
    qualities: dict[int, FaceAssessment] = {}
    for frame_number, index, image, face in detections:
        if index == 0:
            quality = assess_face_quality(image, [face])
            if not quality.accepted:
                return _retry(["BASELINE_QUALITY_UNUSABLE"], instructions=quality.instructions)
            qualities[frame_number] = quality

    baseline = median_pose(samples[0])
    if any(max(abs(sample.a - baseline.a), abs(sample.b - baseline.b)) > policy.movement / 2
           for sample in samples[0]):
        return _retry(["BASELINE_NOT_STABLE"], instructions=["HOLD_STILL", "LOOK_STRAIGHT"])
    step_results = [{"step": BASELINE, "completed": True}]
    diagnostics["steps"] = []
    for index, name in enumerate(steps[1:], start=1):
        axis, sign = DIRECTIONS[name]
        moves = [sign * (getattr(sample, axis) - getattr(baseline, axis)) if sample else float("-inf")
                 for sample in observed.get(index, [])]
        held, longest = 0, 0
        needed = required_movement(policy, name)
        for move in moves:
            held = held + 1 if move >= needed else 0
            longest = max(longest, held)
        step_results.append({"step": name, "completed": longest >= policy.stable_frames_per_step,
                             "frames": len(moves)})
        measured = [move for move in moves if move != float("-inf")]
        diagnostics["steps"].append({
            "step": name, "axis": axis, "required_movement": needed,
            "best_movement": round(max(measured), 4) if measured else None,
            "movements": [round(move, 4) if move != float("-inf") else None for move in moves],
            "frames": len(moves), "frames_held": longest, "frames_required": policy.stable_frames_per_step})

    # Possible flat geometry: expression and landmark error can produce the same measurements.
    flat_frames = 0
    for sample in (s for group in samples.values() for s in group):
        deformation = abs(sample.aspect / baseline.aspect - 1)
        displacement = max(abs(sample.a - baseline.a), abs(sample.b - baseline.b))
        if deformation >= policy.planar_deformation and displacement <= policy.planar_invariance:
            flat_frames += 1
    completed = sum(1 for step in step_results[1:] if step["completed"])
    metrics = {"frames": len(frames), "unique_frames": len(set(hashes)), "frames_with_face": len(detections),
               "steps_completed": completed, "steps_required": len(steps) - 1, "flat_face_frames": flat_frames}
    if flat_frames and completed < len(steps) - 1:
        if not policy.calibrated:
            # An incomplete challenge remains unverified. Do not convert uncertain
            # five-landmark geometry into an automatic rejection of a live person.
            return LivenessOutcome(CheckResult.REVIEW, round(completed / (len(steps) - 1), 3),
                                   ["FLAT_FACE_PRESENTATION", "CHALLENGE_NOT_COMPLETED", "UNCALIBRATED_LIVENESS_POLICY"],
                                   False, attack_type="POSSIBLE_PRINTED_OR_SCREEN_PHOTO",
                                   steps=step_results, metrics=metrics)
        return LivenessOutcome(CheckResult.FAIL, 0.0, ["FLAT_FACE_PRESENTATION"], False,
                               attack_type="PRINTED_OR_SCREEN_PHOTO", steps=step_results, metrics=metrics)
    if visibility_reasons:
        return _retry(sorted(set(visibility_reasons)), step_results,
                      instructions=list(dict.fromkeys(corrections)), metrics=metrics)
    if completed < len(steps) - 1:
        return _retry(["CHALLENGE_NOT_COMPLETED"], step_results, metrics=metrics)

    # Identity continuity: every frame must still be the person who took the selfie.
    if reference is not None:
        # Frontal frames face the camera like the selfie, so they must match at the full threshold.
        # A turned head lowers any face-recognition score for the same person, so turned frames
        # must only stay clear of "a different person" (the fail threshold).
        # A face swapped in at any point still fails: frontal frames at the pass line, turned at the fail line.
        frontal_scores, turned_scores = [], []
        embeddings: dict[int, FaceEmbedding] = {}
        for frame_number, index, image, detection in detections:
            embedding = engine.embed(image, detection)
            score = compare_embeddings(reference, embedding, match_policy).score
            (frontal_scores if index == 0 else turned_scores).append(score)
            embeddings[frame_number] = embedding
        metrics["identity_frames"] = len(frontal_scores) + len(turned_scores)
        if frontal_scores:
            metrics["identity_min_frontal"] = round(min(frontal_scores), 4)
        if turned_scores:
            metrics["identity_min_turned"] = round(min(turned_scores), 4)
        scores = frontal_scores + turned_scores
        if scores and min(scores) < match_policy.fail_threshold and match_policy.calibrated:
            # A calibrated "different person" between the selfie and the challenge is a confirmed swap.
            return LivenessOutcome(CheckResult.FAIL, 0.0, ["LIVENESS_IDENTITY_CHANGED"], False,
                                   attack_type="FACE_SWAP", steps=step_results, metrics=metrics)
        if (frontal_scores and min(frontal_scores) < match_policy.pass_threshold) \
                or (turned_scores and min(turned_scores) < match_policy.fail_threshold):
            reasons_out = ["IDENTITY_CONTINUITY_NOT_ESTABLISHED"]
            return LivenessOutcome(CheckResult.REVIEW, round(completed / (len(steps) - 1) * 0.5, 3), reasons_out, False,
                                   attack_type="POSSIBLE_FACE_SWAP", steps=step_results, metrics=metrics)
    else:
        # Without the selfie template the challenge cannot be bound to the face that is compared
        # with the document, so a completed challenge is never enough on its own.
        metrics["identity_frames"] = 0
        return LivenessOutcome(CheckResult.REVIEW, score=1.0,
                               reason_codes=["CHALLENGE_COMPLETED", "IDENTITY_CONTINUITY_NOT_ESTABLISHED"],
                               retryable=False, steps=step_results, metrics=metrics)
    if len(set(hashes)) < len(hashes):
        reasons.append("DUPLICATE_FRAMES")
    score = round(completed / (len(steps) - 1), 3)
    final_reasons = ["CHALLENGE_COMPLETED", *sorted(set(r for r in reasons if r == "DUPLICATE_FRAMES"))]
    # Frontal baseline frames are captured during this challenge and have passed the
    # usability gate. Rank their weakest quality measurement first, then their sum.
    selected, quality = max(qualities.items(), key=lambda item: (min(item[1].scores.values()),
                                                               sum(item[1].scores.values())))
    metrics.update(selected_frame_index=selected, selected_frame_step=0,
                   frame_selection_policy="BEST_ACCEPTED_FRONTAL_FRAME_V1")
    selected_values = {"live_embedding": embeddings[selected], "live_quality": quality}
    if not policy.calibrated:
        return LivenessOutcome(CheckResult.REVIEW, score, final_reasons + ["UNCALIBRATED_LIVENESS_POLICY"], False,
                               steps=step_results, metrics=metrics, **selected_values)
    result = CheckResult.REVIEW if "DUPLICATE_FRAMES" in final_reasons else CheckResult.PASS
    return LivenessOutcome(result, score, final_reasons, False, steps=step_results, metrics=metrics, **selected_values)
