import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, ArrowRight, CheckCircle2, FileCheck2, LockKeyhole, ShieldCheck } from "lucide-react";
import Brand from "@/components/feature/Brand";

// Where demo requests go. Set VITE_DEMO_EMAIL when building the frontend.
const DEMO_EMAIL = (import.meta.env.VITE_DEMO_EMAIL as string | undefined)?.trim() ?? "";

const INTERESTS = [
  "Cambodia National ID checks",
  "Passport and international documents",
  "Selfie and live face check",
  "Staff or employee onboarding",
  "API integration for my system",
  "Something else",
];

const WORK_EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

type Form = {
  firstName: string; lastName: string; company: string; email: string;
  interest: string; message: string; source: string;
};

const EMPTY: Form = { firstName: "", lastName: "", company: "", email: "", interest: "", message: "", source: "" };

export default function DemoPage() {
  const [form, setForm] = useState<Form>(EMPTY);
  const [errors, setErrors] = useState<Partial<Record<keyof Form, string>>>({});
  const [sent, setSent] = useState(false);

  const set = (key: keyof Form) => (event: { target: { value: string } }) => {
    setForm((current) => ({ ...current, [key]: event.target.value }));
    setErrors((current) => ({ ...current, [key]: undefined }));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const missing: Partial<Record<keyof Form, string>> = {};
    const required = "Please complete this required field.";
    if (!form.firstName.trim()) missing.firstName = required;
    if (!form.lastName.trim()) missing.lastName = required;
    if (!form.company.trim()) missing.company = required;
    if (!form.email.trim()) missing.email = required;
    else if (!WORK_EMAIL.test(form.email.trim())) missing.email = "Enter a valid email address, like name@company.com.";
    if (!form.interest) missing.interest = required;
    setErrors(missing);
    if (Object.keys(missing).length) return;

    const body = [
      `Name: ${form.firstName.trim()} ${form.lastName.trim()}`,
      `Company: ${form.company.trim()}`,
      `Work email: ${form.email.trim()}`,
      `Interested in: ${form.interest}`,
      form.message.trim() && `How can we help: ${form.message.trim()}`,
      form.source.trim() && `Heard about us: ${form.source.trim()}`,
    ].filter(Boolean).join("\n");
    const subject = `Demo request: ${form.company.trim()}`;
    window.location.href = `mailto:${DEMO_EMAIL}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    setSent(true);
  };

  const input = "w-full rounded-lg border bg-background-50 px-4 py-3.5 font-label text-sm text-foreground-900 placeholder:text-foreground-400";
  const field = (key: keyof Form) => `${input} ${errors[key] ? "border-accent-500" : "border-background-300"}`;
  const error = (key: keyof Form) => errors[key]
    ? <p className="mt-1.5 font-label text-xs text-accent-600" id={`${key}-error`}>{errors[key]}</p> : null;

  return (
    <div className="signin-page">
      <header className="signin-header">
        <Link to="/" aria-label="Verix KYC home"><Brand /></Link>
        <Link to="/"><ArrowLeft size={14} />Back to home</Link>
      </header>
      <main className="signin-layout content-width">
        <div className="signin-intro">
          <span className="eyebrow"><span className="status-dot" />BOOK A DEMO</span>
          <h1>See Verix KYC<br />on your own<br />ID cards.</h1>
          <p>Tell us a little about your team. We will show you Khmer ID reading, the selfie and live face check, and the review console, and how your system connects.</p>
          <div className="hero-trust">
            <span><FileCheck2 size={16} />Cambodia National ID and passports.</span>
            <span><ShieldCheck size={16} />Selfie and live face check.</span>
            <span><LockKeyhole size={16} />Private by design.</span>
          </div>
        </div>

        {sent ? (
          <div className="signin-form" role="status">
            <CheckCircle2 size={28} className="text-primary-400" />
            <h2 className="mt-4">Almost there.</h2>
            <p>Your email app has opened with your request filled in. Press Send there and we will reply to {form.email.trim()}.</p>
            <p className="mt-4 font-label text-xs text-foreground-500">
              Email app didn't open? Write to <a className="underline" href={`mailto:${DEMO_EMAIL}`}>{DEMO_EMAIL}</a>.
            </p>
            <Link to="/" className="button button-white mt-7 w-full">Back to home</Link>
          </div>
        ) : (
          <form onSubmit={submit} className="signin-form" noValidate>
            <h2>Book a demo</h2>
            <p>Fields marked * are required.</p>

            <div className="mt-6 grid gap-4 sm:grid-cols-2">
              <div>
                <input aria-label="First name" className={field("firstName")} placeholder="First name*" autoComplete="given-name"
                       value={form.firstName} onChange={set("firstName")} aria-invalid={!!errors.firstName} />
                {error("firstName")}
              </div>
              <div>
                <input aria-label="Last name" className={field("lastName")} placeholder="Last name*" autoComplete="family-name"
                       value={form.lastName} onChange={set("lastName")} aria-invalid={!!errors.lastName} />
                {error("lastName")}
              </div>
            </div>
            <div className="mt-4">
              <input aria-label="Company name" className={field("company")} placeholder="Company name*" autoComplete="organization"
                     value={form.company} onChange={set("company")} aria-invalid={!!errors.company} />
              {error("company")}
            </div>
            <div className="mt-4">
              <input aria-label="Work email" type="email" inputMode="email" className={field("email")} placeholder="Work email*"
                     autoComplete="email" value={form.email} onChange={set("email")} aria-invalid={!!errors.email} />
              {error("email")}
            </div>
            <div className="mt-4">
              <select aria-label="Which solution interests you?" className={`${field("interest")} ${form.interest ? "" : "text-foreground-400"}`}
                      value={form.interest} onChange={set("interest")} aria-invalid={!!errors.interest}>
                <option value="" disabled>Which solution interests you?*</option>
                {INTERESTS.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
              {error("interest")}
            </div>
            <textarea aria-label="How can we help you?" className={`${field("message")} mt-4 min-h-24`} placeholder="How can we help you?"
                      value={form.message} onChange={set("message")} />
            <input aria-label="How did you hear about us?" className={`${field("source")} mt-4`} placeholder="How did you hear about us?"
                   value={form.source} onChange={set("source")} />

            <button type="submit" className="button button-white mt-7 w-full" disabled={!DEMO_EMAIL}>
              Book a demo <ArrowRight size={16} />
            </button>
            {!DEMO_EMAIL && (
              <p role="alert" className="mt-3 font-label text-xs text-accent-600">Demo requests are not set up yet.</p>
            )}
          </form>
        )}
      </main>
      <footer className="signin-footer"><span>© {new Date().getFullYear()} Verix Identity Cloud.</span><span>We only use your details to reply to this request.</span></footer>
    </div>
  );
}
