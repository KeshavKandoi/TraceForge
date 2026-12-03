import "./trace-routes.css";

const routes = [
  { to: "API", y: 78, color: "#2fb380", duration: "4.2s" },
  { to: "Database", y: 160, color: "#4e6cf4", duration: "5s" },
  { to: "Worker", y: 242, color: "#8c82f2", duration: "5.8s" },
];

export const RIBBON_COLORS = [
  "#30b884",
  "#ef7d57",
  "#4266ee",
  "#ca4d8a",
  "#9187f5",
] as const;

const STRAND_OFFSETS = [-26, -13, 0, 13, 26] as const;

/** Thick sweeping 5-strand curves in the hero converging into x=876 at the bottom. */
export function RibbonHero() {
  const strands = [
    {
      id: "hero-strand-0",
      d: "M 180 -20 C 260 120 420 115 680 205 C 815 250 850 315 850 425 V 720",
      color: RIBBON_COLORS[0],
      grad: ["#d8ede5", "#30b884", "#30b884", "#c5ded7"],
    },
    {
      id: "hero-strand-1",
      d: "M -120 185 C 160 195 450 180 685 225 C 822 252 863 318 863 425 V 720",
      color: RIBBON_COLORS[1],
      grad: ["#f7e0d8", "#ef7d57", "#ef7d57", "#ecd2ca"],
    },
    {
      id: "hero-strand-2",
      d: "M 1030 -20 C 985 135 876 190 876 385 V 720",
      color: RIBBON_COLORS[2],
      grad: ["#b8d7f5", "#4266ee", "#4266ee", "#cfd8f3"],
    },
    {
      id: "hero-strand-3",
      d: "M 1380 85 C 1170 190 995 190 925 268 C 895 302 889 355 889 425 V 720",
      color: RIBBON_COLORS[3],
      grad: ["#b47ce6", "#ca4d8a", "#ca4d8a", "#e6c7d8"],
    },
    {
      id: "hero-strand-4",
      d: "M 1270 -20 C 1165 110 1075 115 995 215 C 945 278 902 285 902 410 V 720",
      color: RIBBON_COLORS[4],
      grad: ["#84d2e8", "#9187f5", "#9187f5", "#d9d7f6"],
    },
  ];

  return (
    <svg
      className="ribbon-hero-svg"
      viewBox="0 0 1200 720"
      preserveAspectRatio="xMidYMax slice"
      aria-hidden="true"
    >
      <defs>
        {strands.map((s) => (
          <linearGradient key={s.id} id={s.id} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={s.grad[0]} stopOpacity="0.55" />
            <stop offset="38%" stopColor={s.grad[1]} stopOpacity="0.95" />
            <stop offset="72%" stopColor={s.grad[2]} stopOpacity="0.95" />
            <stop offset="100%" stopColor={s.grad[3]} stopOpacity="0.85" />
          </linearGradient>
        ))}
      </defs>
      <g>
        {strands.map((strand, index) => (
          <g key={strand.id}>
            <path
              className="ribbon-strand"
              d={strand.d}
              stroke={`url(#${strand.id})`}
              fill="none"
              strokeWidth="4.2"
              strokeLinecap="round"
            />
            <path
              className="trace-route-pulse"
              d={strand.d}
              pathLength="100"
              stroke={strand.color}
              fill="none"
              strokeWidth="4.6"
              strokeLinecap="round"
              style={{
                animationDuration: `${6.8 + index * 0.7}s`,
                animationDelay: `${-index * 1.3}s`,
              }}
            />
          </g>
        ))}
      </g>
    </svg>
  );
}

type SpinePosition = "center" | "left" | "right";

const X_ANCHOR: Record<SpinePosition, number> = {
  left: 120,
  center: 600,
  right: 876,
};

/** Thick continuous 5-line vertical spine running behind a section. */
export function RibbonSpine({ position = "center" }: { position?: SpinePosition }) {
  const baseX = X_ANCHOR[position];
  return (
    <svg className="ribbon-spine-bg" viewBox="0 0 1200 100" preserveAspectRatio="none" aria-hidden="true">
      {STRAND_OFFSETS.map((offset, index) => (
        <line
          key={RIBBON_COLORS[index]}
          x1={baseX + offset}
          y1="0"
          x2={baseX + offset}
          y2="100"
          stroke={RIBBON_COLORS[index]}
          strokeWidth="3.8"
          strokeOpacity="0.78"
          vectorEffect="non-scaling-stroke"
        />
      ))}
    </svg>
  );
}

/** Smooth thick 5-line 90-degree rounded connector between two exact anchor positions. */
export function RibbonBend({
  from,
  to,
  compact = false,
}: {
  from: SpinePosition;
  to: SpinePosition;
  compact?: boolean;
}) {
  const fromX = X_ANCHOR[from];
  const toX = X_ANCHOR[to];
  const height = compact ? 92 : 136;
  const midBase = height / 2;

  if (from === to) {
    return (
      <svg
        className={`ribbon-connector ${compact ? "ribbon-connector-compact" : ""}`}
        viewBox={`0 0 1200 ${height}`}
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {STRAND_OFFSETS.map((offset, index) => (
          <line
            key={RIBBON_COLORS[index]}
            x1={fromX + offset}
            y1="0"
            x2={toX + offset}
            y2={height}
            stroke={RIBBON_COLORS[index]}
            strokeWidth="3.8"
            strokeOpacity="0.78"
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </svg>
    );
  }

  const goingRight = toX > fromX;
  const r = compact ? 22 : 30;

  return (
    <svg
      className={`ribbon-connector ${compact ? "ribbon-connector-compact" : ""}`}
      viewBox={`0 0 1200 ${height}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {STRAND_OFFSETS.map((offset, index) => {
        const x1 = fromX + offset;
        const x2 = toX + offset;
        const yMid = goingRight ? midBase + offset * 0.72 : midBase - offset * 0.72;
        const d = goingRight
          ? `M ${x1} 0 V ${yMid - r} Q ${x1} ${yMid} ${x1 + r} ${yMid} H ${x2 - r} Q ${x2} ${yMid} ${x2} ${yMid + r} V ${height}`
          : `M ${x1} 0 V ${yMid - r} Q ${x1} ${yMid} ${x1 - r} ${yMid} H ${x2 + r} Q ${x2} ${yMid} ${x2} ${yMid + r} V ${height}`;
        return (
          <g key={RIBBON_COLORS[index]}>
            <path
              d={d}
              stroke={RIBBON_COLORS[index]}
              strokeWidth="3.8"
              strokeOpacity="0.78"
              fill="none"
              vectorEffect="non-scaling-stroke"
            />
            <path
              className="trace-route-pulse"
              d={d}
              pathLength="100"
              stroke={RIBBON_COLORS[index]}
              strokeWidth="4.4"
              strokeLinecap="round"
              fill="none"
              vectorEffect="non-scaling-stroke"
              style={{
                animationDuration: `${6 + index * 0.55}s`,
                animationDelay: `${-index * 1.1}s`,
              }}
            />
          </g>
        );
      })}
    </svg>
  );
}

export default function TraceRoutes({ backdrop = false }: { backdrop?: boolean }) {
  if (backdrop) {
    return <RibbonHero />;
  }

  return (
    <svg className="trace-routes" viewBox="0 0 600 320" aria-hidden="true">
      <rect className="trace-route-grid" x="16" y="16" width="568" height="288" rx="26" />
      {routes.map(({ to, y, color, duration }, index) => {
        const path = `M 140 160 H ${200 + index * 18} C 290 160 284 ${y} 358 ${y} H 458`;
        return (
          <g key={to}>
            <path d={path} stroke={color} strokeWidth="3.2" strokeOpacity=".45" fill="none" />
            <path
              className="trace-route-pulse"
              d={path}
              pathLength="100"
              stroke={color}
              fill="none"
              strokeWidth="4"
              strokeLinecap="round"
              style={{ animationDuration: duration }}
            />
            <rect className="trace-route-node" x="458" y={y - 20} width="102" height="40" rx="10" />
            <circle cx="474" cy={y} r="3.5" fill={color} />
            <text x="488" y={y + 4}>{to}</text>
          </g>
        );
      })}
      <rect className="trace-route-node" x="36" y="140" width="104" height="40" rx="10" />
      <circle cx="52" cy="160" r="3.5" fill="var(--accent)" />
      <text x="66" y="164">Request</text>
    </svg>
  );
}
