import { useEffect, useRef, useState, type RefObject } from "react";
import type { FaceDetector } from "@mediapipe/tasks-vision";

/** Where a face sits in the video, as fractions (0 to 1) of the raw, unmirrored frame. */
export interface FaceBox { x: number; y: number; width: number; height: number; score: number }

export type FaceFit = "none" | "multiple" | "far" | "near" | "off_center" | "good";

export interface FaceReading {
  faces: FaceBox[];
  fit: FaceFit;
  /** How long (ms) one well-placed face has been held without moving much. */
  steadyMs: number;
  at: number;
}

const EMPTY: FaceReading = { faces: [], fit: "none", steadyMs: 0, at: 0 };
const BASE = `${import.meta.env.BASE_URL ?? "/"}mediapipe`.replace(/\/{2,}/g, "/");

// One detector for the whole page, loaded on first use. The model and runtime are served by this
// site (public/mediapipe), so no frame and no request leaves for a third party.
let loading: Promise<FaceDetector> | null = null;
function loadDetector(): Promise<FaceDetector> {
  loading ??= (async () => {
    const { FaceDetector, FilesetResolver } = await import("@mediapipe/tasks-vision");
    const fileset = await FilesetResolver.forVisionTasks(BASE);
    const options = (delegate: "GPU" | "CPU") => ({
      baseOptions: { modelAssetPath: `${BASE}/blaze_face_short_range.tflite`, delegate },
      runningMode: "VIDEO" as const, minDetectionConfidence: 0.6,
    });
    try { return await FaceDetector.createFromOptions(fileset, options("GPU")); }
    catch { return FaceDetector.createFromOptions(fileset, options("CPU")); }
  })();
  loading.catch(() => { loading = null; });
  return loading;
}

/** Same limits as the oval guide: one face, centred, filling a sensible part of the frame. `walkBy`
 *  (quick check, nobody stops): smaller and less centred faces are accepted, down to what the server
 *  still measures (about 120 pixels across in a 960-pixel frame). */
function fitOf(faces: FaceBox[], walkBy: boolean): FaceFit {
  if (faces.length === 0) return "none";
  if (faces.length > 1) return "multiple";
  const [face] = faces;
  if (face.width < (walkBy ? 0.14 : 0.22)) return "far";
  if (face.width > 0.7) return "near";
  const cx = face.x + face.width / 2, cy = face.y + face.height / 2;
  if (Math.abs(cx - 0.5) > (walkBy ? 0.3 : 0.15) || Math.abs(cy - 0.5) > (walkBy ? 0.3 : 0.2)) return "off_center";
  return "good";
}

/**
 * Face detection in the browser on every camera frame (about 30 per second), for a box that follows
 * the face and for deciding instantly when a person is in place. It only guides the person: identity,
 * quality and liveness are still decided by the server from the frames uploaded afterwards.
 * `readingRef` is updated every frame without re-rendering; `reading` is the same, at most ~15 a second.
 */
export function useFaceDetector(videoRef: RefObject<HTMLVideoElement | null>, active: boolean, walkBy = false) {
  const readingRef = useRef<FaceReading>(EMPTY);
  const [reading, setReading] = useState<FaceReading>(EMPTY);
  const [status, setStatus] = useState<"loading" | "ready" | "unavailable">("loading");

  useEffect(() => {
    if (!active) { readingRef.current = EMPTY; setReading(EMPTY); return; }
    let stopped = false;
    let handle = 0;
    let lastVideoTime = -1;
    let lastPublish = 0;
    let steadySince = 0;
    let previous: FaceBox | null = null;
    loadDetector().then((detector) => {
      if (stopped) return;
      setStatus("ready");
      const tick = () => {
        if (stopped) return;
        const video = videoRef.current;
        const now = performance.now();
        if (video && video.readyState >= 2 && video.videoWidth && video.currentTime !== lastVideoTime) {
          lastVideoTime = video.currentTime;
          let faces: FaceBox[] = [];
          try {
            const result = detector.detectForVideo(video, now);
            faces = result.detections.flatMap((detection) => {
              const box = detection.boundingBox;
              if (!box) return [];
              return [{ x: box.originX / video.videoWidth, y: box.originY / video.videoHeight,
                width: box.width / video.videoWidth, height: box.height / video.videoHeight,
                score: detection.categories[0]?.score ?? 0 }];
            });
          } catch { faces = []; }
          const fit = fitOf(faces, walkBy);
          const face = faces[0];
          // Steady: the face centre moved under 4% of the frame and its size under 10% since the last frame.
          const still = fit === "good" && previous !== null && face !== undefined
            && Math.hypot(face.x + face.width / 2 - previous.x - previous.width / 2, face.y + face.height / 2 - previous.y - previous.height / 2) < 0.04
            && Math.abs(face.width - previous.width) / previous.width < 0.1;
          if (!still) steadySince = now;
          previous = fit === "good" ? face : null;
          const next: FaceReading = { faces, fit, steadyMs: fit === "good" ? now - steadySince : 0, at: now };
          readingRef.current = next;
          if (now - lastPublish > 66) { lastPublish = now; setReading(next); }
        }
        handle = requestAnimationFrame(tick);
      };
      handle = requestAnimationFrame(tick);
    }).catch(() => { if (!stopped) setStatus("unavailable"); });
    return () => { stopped = true; cancelAnimationFrame(handle); };
  }, [active, videoRef, walkBy]);

  return { reading, readingRef, status };
}
