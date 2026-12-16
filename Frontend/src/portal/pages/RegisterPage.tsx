import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, get, post } from "../api";
import { usePortal } from "../usePortal";
import type { Catalog } from "../types";
import { PortalFrame, ThemeToggle } from "../components/PortalLayout";
import { Alert, Field, Spinner } from "../components/ui";
import { humanize } from "../format";
import { KycBadge } from "../components/KycMark";

const STEPS = ["Company", "Contact", "Integration", "Your account"];
const SERVICE_LABELS: Record<string, string> = {
  OCR: "Document OCR", MRZ: "MRZ reading & check digits", NFC: "ePassport NFC chip", FACE_MATCH: "Face matching", LIVENESS: "Liveness",
};

interface Form {
  company_name: string; registration_number: string; country: string; business_type: string; website: string;
  company_email: string; contact_name: string; contact_phone: string; business_address: string;
  use_case: string; estimated_monthly_volume: string; requested_services: string[]; accept_terms: boolean;
  owner_name: string; owner_email: string; password: string; confirm: string;
}

const EMPTY: Form = {
  company_name: "", registration_number: "", country: "KH", business_type: "FINTECH", website: "", company_email: "",
  contact_name: "", contact_phone: "", business_address: "", use_case: "", estimated_monthly_volume: "1000",
  requested_services: ["OCR", "MRZ", "FACE_MATCH", "LIVENESS"], accept_terms: false, owner_name: "", owner_email: "", password: "", confirm: "",
};

function problems(form: Form, step: number): Record<string, string> {
  const errors: Record<string, string> = {};
  const email = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;
  if (step === 0) {
    if (form.company_name.trim().length < 2) errors.company_name = "Enter the registered company name.";
    if (form.registration_number.trim().length < 2) errors.registration_number = "Enter the company registration number.";
    if (!/^[A-Za-z]{2}$/.test(form.country)) errors.country = "Use a two-letter country code, for example KH.";
    if (form.website && !/^https?:\/\/[^\s]+\.[^\s]+/.test(form.website)) errors.website = "Enter a full URL such as https://example.com.";
  }
  if (step === 1) {
    if (!email.test(form.company_email)) errors.company_email = "Enter a valid company email.";
    if (form.contact_name.trim().length < 2) errors.contact_name = "Enter the contact person's name.";
    if (!/^\+?[0-9 ()-]{6,32}$/.test(form.contact_phone)) errors.contact_phone = "Enter a phone number with country code.";
    if (form.business_address.trim().length < 5) errors.business_address = "Enter the business address.";
  }
  if (step === 2) {
    if (form.use_case.trim().length < 20) errors.use_case = "Describe your KYC use case in at least 20 characters.";
    if (!/^\d+$/.test(form.estimated_monthly_volume)) errors.estimated_monthly_volume = "Enter a whole number.";
    if (!form.requested_services.length) errors.requested_services = "Select at least one service.";
  }
  if (step === 3) {
    if (form.owner_name.trim().length < 2) errors.owner_name = "Enter your name.";
    if (!email.test(form.owner_email)) errors.owner_email = "Enter a valid email.";
    if (form.password.length < 12) errors.password = "Use at least 12 characters with three of: lowercase, uppercase, digits, symbols.";
    if (form.password !== form.confirm) errors.confirm = "Passwords do not match.";
    if (!form.accept_terms) errors.accept_terms = "You must accept the partner terms.";
  }
  return errors;
}

/** Company registration: creates a PENDING partner application reviewed by a superadmin. */
export default function RegisterPage() {
  const navigate = useNavigate();
  const { refresh } = usePortal();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [step, setStep] = useState(0);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { get<Catalog>("/api/partner/catalog").then(setCatalog).catch(() => setCatalog(null)); }, []);
  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((current) => ({ ...current, [key]: value }));

  const next = (event: FormEvent) => {
    event.preventDefault();
    const found = problems(form, step);
    setErrors(found);
    if (Object.keys(found).length) return;
    if (step < STEPS.length - 1) setStep(step + 1);
    else submit();
  };

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const { confirm: _confirm, estimated_monthly_volume, website, ...rest } = form;
      void _confirm;
      await post("/api/partner/register", {
        ...rest, website: website || null, country: rest.country.toUpperCase(), estimated_monthly_volume: Number(estimated_monthly_volume),
      });
      await refresh();
      navigate("/partner/application", { replace: true });
    } catch (caught) {
      const failure = caught as ApiError;
      setError(failure.message);
      const field = failure.message.split(":")[0];
      const index = [["company_name", "registration_number", "country", "business_type", "website"],
        ["company_email", "contact_name", "contact_phone", "business_address"],
        ["use_case", "estimated_monthly_volume", "requested_services"]].findIndex((fields) => fields.includes(field));
      if (index >= 0) setStep(index);
    } finally {
      setBusy(false);
    }
  };

  const input = (key: keyof Form, props: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <input className="p-input" aria-invalid={!!errors[key]} value={form[key] as string} onChange={(event) => set(key, event.target.value as never)} {...props} />
  );

  return (
    <PortalFrame>
      <div className="p-auth">
        <div style={{ position: "fixed", top: 12, right: 12 }}><ThemeToggle /></div>
        <form className="p-card p-auth-card wide p-stack" onSubmit={next} noValidate>
          <div className="p-between">
            <div className="p-row"><KycBadge height={34} /><strong>Become a KYC partner</strong></div>
            <span className="p-small p-muted">Step {step + 1} of {STEPS.length}: {STEPS[step]}</span>
          </div>
          <div className="p-steps">{STEPS.map((name, index) => <span key={name} className={index <= step ? "done" : ""} />)}</div>
          {error && <Alert tone="danger">{error}</Alert>}

          {step === 0 && (
            <div className="p-form-grid">
              <Field label="Company name" error={errors.company_name}>{input("company_name", { autoComplete: "organization" })}</Field>
              <Field label="Company registration number" error={errors.registration_number}>{input("registration_number")}</Field>
              <Field label="Country" hint="ISO 3166 code, for example KH, SG, TH" error={errors.country}>{input("country", { maxLength: 2, style: { textTransform: "uppercase" } })}</Field>
              <Field label="Business type">
                <select className="p-select" value={form.business_type} onChange={(event) => set("business_type", event.target.value)}>
                  {(catalog?.business_types ?? [form.business_type]).map((type) => <option key={type} value={type}>{humanize(type)}</option>)}
                </select>
              </Field>
              <Field label="Website" hint="Optional" error={errors.website} full>{input("website", { type: "url", placeholder: "https://" })}</Field>
            </div>
          )}
          {step === 1 && (
            <div className="p-form-grid">
              <Field label="Company email" error={errors.company_email}>{input("company_email", { type: "email" })}</Field>
              <Field label="Contact person" error={errors.contact_name}>{input("contact_name", { autoComplete: "name" })}</Field>
              <Field label="Contact phone" error={errors.contact_phone}>{input("contact_phone", { type: "tel", placeholder: "+855 12 345 678" })}</Field>
              <Field label="Business address" error={errors.business_address} full>
                <textarea className="p-textarea" aria-invalid={!!errors.business_address} value={form.business_address} onChange={(event) => set("business_address", event.target.value)} />
              </Field>
            </div>
          )}
          {step === 2 && (
            <div className="p-form-grid">
              <Field label="Intended KYC use case" error={errors.use_case} full>
                <textarea className="p-textarea" aria-invalid={!!errors.use_case} placeholder="Who you verify, at which step of your product, and why." value={form.use_case} onChange={(event) => set("use_case", event.target.value)} />
              </Field>
              <Field label="Estimated monthly verifications" error={errors.estimated_monthly_volume}>{input("estimated_monthly_volume", { inputMode: "numeric" })}</Field>
              <div className="p-field full">
                <span className="p-label">Required verification services</span>
                <div className="p-grid p-grid-2" style={{ gap: 8 }}>
                  {(catalog?.verification_services ?? Object.keys(SERVICE_LABELS)).map((service) => (
                    <label key={service} className="p-check">
                      <input type="checkbox" checked={form.requested_services.includes(service)} onChange={(event) =>
                        set("requested_services", event.target.checked ? [...form.requested_services, service] : form.requested_services.filter((item) => item !== service))} />
                      <span>{SERVICE_LABELS[service] ?? service}</span>
                    </label>
                  ))}
                </div>
                {errors.requested_services && <span className="p-small" style={{ color: "var(--p-danger)" }}>{errors.requested_services}</span>}
              </div>
            </div>
          )}
          {step === 3 && (
            <div className="p-form-grid">
              <Field label="Your name" error={errors.owner_name}>{input("owner_name", { autoComplete: "name" })}</Field>
              <Field label="Your work email" hint="You sign in with this email" error={errors.owner_email}>{input("owner_email", { type: "email", autoComplete: "username" })}</Field>
              <Field label="Password" hint="12+ characters; three of lowercase, uppercase, digits, symbols" error={errors.password}>{input("password", { type: "password", autoComplete: "new-password" })}</Field>
              <Field label="Confirm password" error={errors.confirm}>{input("confirm", { type: "password", autoComplete: "new-password" })}</Field>
              <label className="p-check full">
                <input type="checkbox" checked={form.accept_terms} onChange={(event) => set("accept_terms", event.target.checked)} />
                <span>I accept the partner terms and conditions, including that the sandbox is for synthetic or explicitly authorized test data only and that production access needs separate approval.</span>
              </label>
              {errors.accept_terms && <span className="p-small full" style={{ color: "var(--p-danger)" }}>{errors.accept_terms}</span>}
            </div>
          )}

          <div className="p-between">
            {step > 0 ? <button type="button" className="p-btn" onClick={() => setStep(step - 1)}>Back</button> : <Link to="/partner/login" className="p-small">Already registered? Sign in</Link>}
            <button className="p-btn primary" disabled={busy}>{busy && <Spinner />}{step === STEPS.length - 1 ? "Submit application" : "Continue"}</button>
          </div>
        </form>
      </div>
    </PortalFrame>
  );
}
