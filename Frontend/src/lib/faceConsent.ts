// Selfie (biometric) consent is asked once, on the first screen, beside document consent. It is kept
// only for this tab and session; the selfie step asks again if it is missing (reload on another device).
const key = (sessionId: string) => `kyc-face-consent:${sessionId}`;

export function rememberFaceConsent(sessionId: string) {
  try {
    sessionStorage.setItem(key(sessionId), "1");
  } catch {
    // Private mode: the selfie step will ask again.
  }
}

export function hasFaceConsent(sessionId: string): boolean {
  try {
    return sessionStorage.getItem(key(sessionId)) === "1";
  } catch {
    return false;
  }
}
