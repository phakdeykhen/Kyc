/**
 * Face scan guidance: no glasses, no mask, no hat. White icons on a coloured disc, crossed by a pale ring
 * and slash. The same drawings as the hosted capture page (src/kyc/web/capture/index.html).
 */

const GLYPHS = {
  glasses: () => (
    <>
      <path d="M8 26h21v5a9 9 0 0 1-9 9h-3a9 9 0 0 1-9-9zM35 26h21v5a9 9 0 0 1-9 9h-3a9 9 0 0 1-9-9z" />
      <path d="M7 26h50M29 29q3-3 6 0" fill="none" stroke="currentColor" strokeWidth={3} strokeLinecap="round" />
    </>
  ),
  mask: (bg: string) => (
    <>
      <path d="M16 22q16-6 32 0v15q-16 12-32 0z" />
      <path d="M16 25q-9 0-8 8t8 7M48 25q9 0 8 8t-8 7" fill="none" stroke="currentColor" strokeWidth={3} strokeLinecap="round" />
      <path d="M21 29h22M21 34h22" fill="none" stroke={bg} strokeWidth={2.2} strokeLinecap="round" />
    </>
  ),
  hat: (bg: string) => (
    <>
      <path d="M11 41C11 27 20 18 31 18c9 0 15 7 16 16v7z" />
      <path d="M45 34q11-1 14 7H45z" />
      <circle cx="31" cy="17" r="2.6" />
      <path d="M30 20q-5 10-3 21" fill="none" stroke={bg} strokeWidth={2} strokeLinecap="round" />
    </>
  ),
};
const LABELS: Record<keyof typeof GLYPHS, string> = { glasses: "No glasses", mask: "No mask", hat: "No hat" };

export default function NoCoveringIcons({ color, labelColor, size = 56 }: {
  /** Disc colour, any CSS colour (for example `oklch(var(--primary-500))` or `var(--p-accent)`). */
  color: string;
  labelColor?: string;
  size?: number;
}) {
  return (
    <ul aria-label="Before you start" style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", justifyContent: "center", gap: "clamp(16px, 6vw, 36px)" }}>
      {(Object.keys(GLYPHS) as (keyof typeof GLYPHS)[]).map((name) => (
        <li key={name} style={{ display: "grid", justifyItems: "center", gap: 6, fontSize: 12, color: labelColor }}>
          <svg viewBox="0 0 64 64" width={size} height={size} aria-hidden="true"
               style={{ borderRadius: "50%", background: color, color: "#fff", fill: "currentColor", padding: 2 }}>
            {GLYPHS[name](color)}
            <g fill="none" stroke={`color-mix(in srgb, #fff 45%, ${color})`} strokeWidth={3} strokeLinecap="round">
              <circle cx="32" cy="32" r="29" /><line x1="12" y1="52" x2="52" y2="12" />
            </g>
          </svg>
          <span>{LABELS[name]}</span>
        </li>
      ))}
    </ul>
  );
}
