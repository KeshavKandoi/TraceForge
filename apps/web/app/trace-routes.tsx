import "./trace-routes.css";

const RIBBON_COLORS = [
  "#30b884",
  "#ef7d57",
  "#4266ee",
  "#ca4d8a",
  "#9187f5",
] as const;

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
