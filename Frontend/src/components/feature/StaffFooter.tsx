import { Link } from "react-router-dom";

/** A quiet footer for staff pages: no marketing links, only what staff may need. */
export default function StaffFooter() {
  return (
    <footer className="border-t border-background-200">
      <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-2 px-4 py-5 font-label text-xs text-foreground-500 sm:flex-row sm:items-center sm:justify-between md:px-6">
        <span>Verix KYC · Staff console</span>
        <nav className="flex gap-4" aria-label="Footer">
          <Link to="/review" className="hover:text-foreground-800">Review queue</Link>
          <Link to="/developers" className="hover:text-foreground-800">Developers</Link>
        </nav>
      </div>
    </footer>
  );
}
