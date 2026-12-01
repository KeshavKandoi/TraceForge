import "./trace-routes.css";

const routes = [
  { to: "API", y: 78, color: "#178778", duration: "4.2s" },
  { to: "Database", y: 160, color: "#456ac0", duration: "5s" },
  { to: "Worker", y: 242, color: "#8962b8", duration: "5.8s" },
];

export default function TraceRoutes() {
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
