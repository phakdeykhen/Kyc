# KYC Simulator (Flutter)

Lets an **approved partner** test identity verification on a phone, the way their own app and
backend will run it: consent → document photos → selfie → liveness head movements → result.

## Connect

1. Get approved as a partner in the KYC partner portal.
2. Portal → **API keys** → **Sandbox** → **Create key**.
3. In the app tap **Scan QR code** and scan the code shown with the new key
   (or type the key and the Organization ID).

Only sandbox keys (`kyc_test_…`) are accepted; live keys never go on a phone. The key is kept in
the phone's secure storage (Keychain / Keystore). **Disconnect** removes it.

The app then does what a partner integration does: `POST /v1/kyc/sessions` with the key, a
short-lived client token per session for the capture steps, and `GET /v1/kyc/{id}/result`.

## Run

```bash
cd mobile/kyc_simulator
flutter run                 # pick a simulator or a connected phone
flutter test && flutter analyze
```

Servers: **Production** (`https://kyc.opssolution.tech`), **Local** (`http://10.0.2.2:8000` from
the Android emulator, `http://127.0.0.1:8000` from the iOS Simulator), or a custom address.

The iOS Simulator has no camera: use **Upload** for photos. Liveness needs a real camera.

This app is built on developer machines only. It is excluded from the CI/CD pipeline
(`paths-ignore: mobile/**`) and from the server Docker images (`.dockerignore`).
