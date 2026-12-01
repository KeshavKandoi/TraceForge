import "./trace-routes.css";

const routes = [
  { to: "API", y: 78, color: "#178778", duration: "4.2s" },
  { to: "Database", y: 160, color: "#456ac0", duration: "5s" },
  { to: "Worker", y: 242, color: "#8962b8", duration: "5.8s" },
];

const heroPaths = [
  ["M -35 220 C 184 220 174 80 365 80 S 494 282 705 282 S 894 198 1250 198", "#7561ed"],
  ["M -35 244 C 190 244 190 107 365 107 S 483 309 705 309 S 898 224 1250 224", "#4c79ee"],
  ["M -35 268 C 215 268 207 134 365 134 S 485 336 705 336 S 908 250 1250 250", "#54afb7"],
  ["M -35 292 C 235 292 230 161 365 161 S 489 363 705 363 S 918 276 1250 276", "#b174cf"],
];

export default function TraceRoutes({ backdrop = false }: { backdrop?: boolean }) {
  if (backdrop) return <svg className="trace-backdrop" viewBox="0 0 1200 420" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
    {heroPaths.map(([path, color], index) => <g key={path}>
      <path className="trace-backdrop-line" d={path} stroke={color} fill="none" strokeWidth="2"/>
      <path className="trace-route-pulse" d={path} pathLength="100" stroke={color} fill="none"
        strokeWidth="3.5" strokeLinecap="round" style={{ animationDuration: `${7 + index * .6}s`, animationDelay: `${-index * 1.25}s` }}/>
    </g>)}
  </svg>;

  return <svg className="trace-routes" viewBox="0 0 600 320" aria-hidden="true">
    <rect className="trace-route-grid" x="16" y="16" width="568" height="288" rx="28" />
    {routes.map(({to, y, color, duration}, index) => {
      const path = `M 140 160 H ${200 + index * 18} C 290 160 284 ${y} 358 ${y} H 458`;
      return <g key={to}>
        <path d={path} stroke={color} strokeWidth="2" strokeOpacity=".36" fill="none" />
        <path className="trace-route-pulse" d={path} pathLength="100" stroke={color}
          fill="none" strokeWidth="3.5" strokeLinecap="round" style={{ animationDuration: duration }} />
        <rect className="trace-route-node" x="458" y={y - 20} width="102" height="40" rx="9" />
        <circle cx="472" cy={y} r="3" fill={color} />
        <text x="486" y={y + 4}>{to}</text>
      </g>;
    })}
    <rect className="trace-route-node" x="36" y="140" width="104" height="40" rx="9" />
    <circle cx="51" cy="160" r="3" fill="var(--accent)" />
    <text x="64" y="164">Request</text>
  </svg>;
}
