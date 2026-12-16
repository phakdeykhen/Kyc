// Default brand mark: a green hexagon with a white tick, and a "KYC" badge variant.
// Drawn in SVG so it stays sharp at every size and needs no image request.

const RIM = "#a6dc3c";
const FILL = "#7bb92f";
const SHADE = "#5f9a1f";

const hexagon = (inset: number) => {
  const top = 4 + inset, bottom = 96 - inset, left = 9 + inset * 0.87, right = 91 - inset * 0.87;
  const upper = 27 + inset * 0.5, lower = 73 - inset * 0.5;
  return `50,${top} ${right},${upper} ${right},${lower} 50,${bottom} ${left},${lower} ${left},${upper}`;
};

function Hexagon() {
  return (
    <>
      <polygon points={hexagon(0)} fill={RIM} stroke={RIM} strokeWidth={4} strokeLinejoin="round" />
      <polygon points={hexagon(7)} fill={FILL} stroke={SHADE} strokeWidth={2} strokeLinejoin="round" />
      <polygon points={hexagon(11)} fill="none" stroke={SHADE} strokeWidth={1.4} strokeDasharray="3 3" strokeLinejoin="round" opacity={0.7} />
      <path d="M31 51 L44.5 64.5 L70 35" fill="none" stroke="#fff" strokeWidth={10} strokeLinecap="round" strokeLinejoin="round" />
    </>
  );
}

/** The hexagon tick alone: the default company logo and app mark. */
export function KycMark({ size = 32, title }: { size?: number; title?: string }) {
  return (
    <svg className="p-kyc-mark" width={size} height={size} viewBox="0 0 100 100" role={title ? "img" : undefined}
      aria-hidden={title ? undefined : true} aria-label={title}>
      <Hexagon />
    </svg>
  );
}

/** Hexagon tick joined to a "KYC" pill, for places with room for the full badge. */
export function KycBadge({ height = 40, title = "KYC" }: { height?: number; title?: string }) {
  return (
    <svg className="p-kyc-badge" height={height} width={height * 2.6} viewBox="0 0 260 100" role="img" aria-label={title}>
      <rect x={40} y={17} width={214} height={66} rx={33} fill={RIM} />
      <rect x={46} y={24} width={200} height={52} rx={26} fill={FILL} stroke={SHADE} strokeWidth={1.5} />
      <text x={166} y={66} textAnchor="middle" fill="#fff" fontFamily="Inter, system-ui, sans-serif" fontSize={44} fontWeight={800}
        letterSpacing={1}>KYC</text>
      <Hexagon />
    </svg>
  );
}
