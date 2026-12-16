# KYC Simulator (Flutter)

Runs real **sandbox** verifications from a phone, the way a partner's own app would:
consent → document photos → selfie → liveness head movements → result.

- Sign in with a **partner portal** account (email + password, then the 2FA code if it is on).
- Each run is a Testing-playground run: the server creates a sandbox session and returns a
  short-lived client token (`kst_…`) that only works for that one session. No API key is on the phone.
- History shows earlier runs; an unfinished run can be continued.

## Run

```bash
cd mobile/kyc_simulator
flutter run                 # pick a simulator or a connected phone
flutter test && flutter analyze
```

Server: **Production** (`https://kyc.opssolution.tech`), **Local** (API on this computer:
`http://10.0.2.2:8000` from the Android emulator, `http://127.0.0.1:8000` from the iOS Simulator),
or a custom address.

The iOS Simulator has no camera: use **Upload** for the document and selfie. The liveness step
needs a real camera, so run on a phone for the full workflow.
