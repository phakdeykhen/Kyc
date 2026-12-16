import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { post } from "../api";
import { PortalFrame, ThemeToggle } from "../components/PortalLayout";
import { Alert, Field, Spinner } from "../components/ui";
import { KycBadge } from "../components/KycMark";

export default function AdminLoginPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<"password" | "mfa">("password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (step === "password") {
        const result = await post<{ mfa_required: boolean }>("/api/admin/auth/login", { email: email.trim(), password });
        if (result.mfa_required) { setStep("mfa"); return; }
      } else {
        await post("/api/admin/auth/mfa", { code });
      }
      navigate("/admin", { replace: true });
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <PortalFrame>
      <div className="p-auth">
        <div style={{ position: "fixed", top: 12, right: 12 }}><ThemeToggle /></div>
        <form className="p-card p-auth-card p-stack" onSubmit={submit}>
          <div className="p-row"><KycBadge height={34} /><strong>Platform administration</strong></div>
          <h1>{step === "password" ? "Superadmin sign in" : "Two-factor authentication"}</h1>
          {error && <Alert tone="danger">{error}</Alert>}
          {step === "password" ? (
            <>
              <Field label="Email"><input className="p-input" type="email" autoComplete="username" value={email} onChange={(event) => setEmail(event.target.value)} /></Field>
              <Field label="Password"><input className="p-input" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} /></Field>
            </>
          ) : (
            <Field label="6-digit code"><input className="p-input mono" inputMode="numeric" autoFocus maxLength={6} value={code} onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))} /></Field>
          )}
          <button className="p-btn primary block" disabled={busy}>{busy && <Spinner />}{step === "password" ? "Sign in" : "Verify"}</button>
          <p className="p-small p-faint">Superadmin accounts are created by an operator with scripts/manage_partners.py.</p>
        </form>
      </div>
    </PortalFrame>
  );
}
