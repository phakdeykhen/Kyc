import { useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import type { IntegrationContext } from "@/pages/verify/applicantLink";
import { SdkLangContext, saveLang, savedLang, sdkText } from "./sdkText";
import type { SdkLang } from "./sdkText";
import "./sdk.css";

export type ProgressState = "done" | "active" | "todo";

interface SdkShellProps {
  context: IntegrationContext | null;
  /** One entry per step; omitted on screens without a step (loading, result). */
  progress?: ProgressState[];
  children: ReactNode;
}

/** A partner's brand colour, only when it is a plain hex value. */
function accentFor(context: IntegrationContext | null): string | undefined {
  const color = context?.branding?.color?.trim();
  return color && /^#[0-9a-f]{6}$/i.test(color) ? color : undefined;
}

/**
 * Page frame for sessions opened from a partner app (POST /v1/verification-sessions): the partner's
 * name on top, then one verification widget with a language switch and a step bar.
 */
export default function SdkShell({ context, progress, children }: SdkShellProps) {
  const [lang, setLang] = useState<SdkLang>(savedLang);
  const t = sdkText(lang);
  const name = context?.branding?.display_name?.trim() || "Verification";
  const accent = accentFor(context);
  const toggle = () => {
    const next: SdkLang = lang === "en" ? "km" : "en";
    saveLang(next);
    setLang(next);
  };

  return (
    <SdkLangContext.Provider value={lang}>
      <div className="kyc-sdk flex min-h-screen flex-col" lang={lang} style={accent ? ({ "--sdk-accent": accent } as CSSProperties) : undefined}>
        <header className="sdk-header">
          <div className="sdk-partner">
            <span className="sdk-partner-mark" aria-hidden="true">{name.charAt(0).toUpperCase()}</span>
            <div className="min-w-0">
              <div className="sdk-partner-name">{name}</div>
              <div className="sdk-partner-sub"><i className="ri-lock-2-fill mr-1" aria-hidden="true" />{t.secured}</div>
            </div>
          </div>
          {context?.sandbox && <span className="sdk-sandbox">{t.sandbox}</span>}
        </header>
        <main className="w-full flex-1 pb-2">
          <div className="sdk-widget">
            <div className="sdk-widget-top">
              {progress && progress.length > 0 ? (
                <div className="sdk-progress" role="progressbar" aria-valuemin={1} aria-valuemax={progress.length}
                     aria-valuenow={Math.max(1, progress.findIndex((state) => state === "active") + 1)}
                     aria-label={t.step(Math.max(1, progress.findIndex((state) => state === "active") + 1), progress.length)}>
                  {progress.map((state, index) => <span key={index} data-state={state} />)}
                </div>
              ) : <span />}
              <button type="button" className="sdk-lang" onClick={toggle} aria-label="Change language">
                <i className="ri-global-line text-lg leading-none" aria-hidden="true" />
                {lang === "en" ? "En" : "ខ្មែរ"}
              </button>
            </div>
            <div className="sdk-sheet">{children}</div>
          </div>
        </main>
        <footer className="sdk-powered">
          <i className="ri-shield-check-line" aria-hidden="true" />Powered by Verix · Encrypted end to end
        </footer>
      </div>
    </SdkLangContext.Provider>
  );
}

/** Content area of the sheet, with an optional footer row split off by a line (like the consent screen). */
export function SdkSheet({ children, footer, screenKey }: { children: ReactNode; footer?: ReactNode; screenKey?: string }) {
  return (
    <div className="sdk-enter" key={screenKey}>
      <div className="sdk-sheet-body">{children}</div>
      {footer && <div className="sdk-sheet-foot">{footer}</div>}
    </div>
  );
}
