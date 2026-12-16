import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { post } from "../api";
import { usePortal } from "../usePortal";
import { AuthShell } from "../components/AuthShell";
import { Alert, Field, Spinner } from "../components/ui";
import { KycBadge } from "../components/KycMark";
import { GoogleButton, OrDivider, useGoogleSignIn } from "../components/GoogleButton";

/** Partner sign-in, with the two-factor step when the account has TOTP enabled. */
export default function LoginPage() {
  const { refresh } = usePortal();
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const [step, setStep] = useState<"password" | "mfa">(params.get("step") === "mfa" ? "mfa" : "password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState(params.get("google_error") ?? "");
  const google = useGoogleSignIn();
  const [busy, setBusy] = useState(false);
  const from = (location.state as { from?: string } | null)?.from ?? "/partner";

  const finish = async () => {
    await refresh();
    navigate(from.startsWith("/partner") ? from : "/partner", { replace: true });
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (step === "password") {
        const result = await post<{ mfa_required: boolean }>("/api/partner/auth/login", { email: email.trim(), password });
        if (result.mfa_required) setStep("mfa");
        else await finish();
      } else {
        await post("/api/partner/auth/mfa", { code: code.trim() });
        await finish();
      }
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell layout="split">
        <form className="p-card p-auth-card p-stack" onSubmit={submit} noValidate>
          <div className="p-row"><KycBadge height={34} /><strong>KYC Partner Portal</strong></div>
          <div>
            <h1>{step === "password" ? "Sign in" : "Two-factor authentication"}</h1>
            <p className="p-muted" style={{ marginTop: 4 }}>
              {step === "password" ? "Access your developer dashboard, sandbox and API keys." : "Enter the 6-digit code from your authenticator app."}
            </p>
          </div>
          {error && <Alert tone="danger">{error}</Alert>}
          {step === "password" ? (
            <>
              {google && <><GoogleButton intent="signin" /><OrDivider /></>}
              <Field label="Work email" required><input className="p-input" type="email" autoComplete="username" required value={email} onChange={(event) => setEmail(event.target.value)} /></Field>
              <Field label="Password" required><input className="p-input" type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></Field>
            </>
          ) : (
            <Field label="Authentication code">
              <input className="p-input mono" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} autoFocus required value={code} onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))} />
            </Field>
          )}
          <button className="p-btn primary block" disabled={busy || (step === "password" ? !email || !password : code.length !== 6)}>
            {busy && <Spinner />}{step === "password" ? "Sign in" : "Verify"}
          </button>
          <p className="p-small p-muted" style={{ textAlign: "center" }}>
            New partner? <Link to="/partner/register">Register your company</Link>
          </p>
        </form>
    </AuthShell>
  );
}
