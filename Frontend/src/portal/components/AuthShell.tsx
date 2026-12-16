import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, FileCheck2, ScanFace, ShieldCheck } from "lucide-react";
import { PortalFrame, ThemeToggle } from "./PortalLayout";

/**
 * Sign-in and registration frame: a way back to the website, the theme switch, and the face-scan
 * illustration. "split" puts the art beside the form; "center" keeps a wide form centred over it.
 */
export function AuthShell({ children, layout = "split" }: { children: ReactNode; layout?: "split" | "center" }) {
  return (
    <PortalFrame>
      <div className={`p-auth-shell ${layout}`}>
        <header className="p-auth-top">
          <Link to="/" className="p-back-link"><ArrowLeft size={16} aria-hidden />Back to website</Link>
          <ThemeToggle />
        </header>
        <div className="p-auth-body">
          <aside className="p-auth-art" aria-hidden={layout === "center"}>
            <img src="/assets/brand/face-scan.svg" alt="" className="p-auth-illustration" />
            {layout === "split" && (
              <div className="p-auth-pitch">
                <h2>Identity verification for your product</h2>
                <ul>
                  <li><FileCheck2 size={18} aria-hidden />Read ID cards and passports, including Khmer text and MRZ</li>
                  <li><ScanFace size={18} aria-hidden />Match the selfie to the document and check liveness</li>
                  <li><ShieldCheck size={18} aria-hidden />Test everything in a sandbox before going live</li>
                </ul>
              </div>
            )}
          </aside>
          <main className="p-auth-main">{children}</main>
        </div>
      </div>
    </PortalFrame>
  );
}
