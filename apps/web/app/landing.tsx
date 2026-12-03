import { ArrowRight, ArrowUpRight, Layers3, Network, Search, Workflow } from "lucide-react";
import Link from "next/link";
import TracePreview from "./trace-preview";
import { RibbonHero } from "./trace-routes";
import "./landing.css";

const repository = "https://github.com/KeshavKandoi/TraceForge";

const features = [
  {
    icon: Layers3,
    title: "Read the waterfall",
    description: "See where time went across services, database calls, and background jobs. Inspect individual spans and parallel work.",
  },
  {
    icon: Network,
    title: "Follow dependencies",
    description: "See which services called each other and where failures appeared, using relationships recorded in your traces.",
  },
  {
    icon: Search,
    title: "Investigate slow requests",
    description: "Filter retained traces by service, duration, or failure. Compare unusual requests with historical baselines.",
  },
];

export default function Landing({ accountMode, signedIn }: { accountMode: boolean; signedIn: boolean }) {
  const needsAccount = accountMode && !signedIn;
  const workspaceHref = needsAccount ? "/signup?next=%2Fworkspace" : "/workspace";
  const workspaceLabel = needsAccount ? "Sign up" : signedIn ? "Dashboard" : "Open workspace";
  const integrations = "/workspace?view=integrations";
  const integrationHref = needsAccount ? `/signup?next=${encodeURIComponent(integrations)}` : integrations;

  return (
    <div className="marketing" id="top">
      <header className="marketing-header">
        <nav className="marketing-container marketing-nav" aria-label="Main navigation">
          <Link className="marketing-brand" href="/">
            <span className="brand-mark"><Workflow size={19} aria-hidden="true" /></span>
            TraceForge
          </Link>
          <div className="marketing-nav-links">
            <a href="#platform">Platform</a>
            <a href="#integrations">Integrations</a>
            <a href={repository}>GitHub <ArrowUpRight size={14} aria-hidden="true" /></a>
          </div>
          <div className="marketing-actions">
            {needsAccount && <Link className="marketing-login" href="/login?next=%2Fworkspace">Log in</Link>}
            <Link className="marketing-button" href={workspaceHref}>{workspaceLabel}</Link>
          </div>
        </nav>
      </header>

      <main>
        <section className="marketing-hero" aria-labelledby="hero-title">
          <RibbonHero />
          <div className="marketing-container hero-layout">
            <div className="hero-copy">
              <p className="marketing-kicker">Open-source OpenTelemetry tracing</p>
              <h1 id="hero-title">Follow a request. <span>See where it slows down.</span></h1>
              <p className="hero-description">
                Trace requests across your services, inspect slow and failed spans, and see how dependencies affect each request.
              </p>
              <div className="marketing-actions">
                <Link className="marketing-button hero-button" href={workspaceHref}>
                  {workspaceLabel} <ArrowRight size={17} aria-hidden="true" />
                </Link>
                <a className="marketing-text-link" href="#platform">Explore the platform</a>
              </div>
            </div>
            <TracePreview />
          </div>
        </section>

        <section className="marketing-container marketing-platform" id="platform" aria-labelledby="platform-title">
          <h2 id="platform-title">From trace to investigation</h2>
          <div className="marketing-features">
            {features.map(({ icon: Icon, title, description }) => (
              <article key={title}>
                <Icon size={22} aria-hidden="true" />
                <h3>{title}</h3>
                <p>{description}</p>
              </article>
            ))}
          </div>
        </section>

        <section className="marketing-setup" id="integrations" aria-labelledby="integration-title">
          <div className="marketing-container setup-layout">
            <div>
              <h2 id="integration-title">Send your first trace</h2>
              <p>Connect a Node.js or Python service, or send OTLP traces from an existing OpenTelemetry exporter.</p>
              <Link className="marketing-button hero-button" href={integrationHref}>
                Open integrations <ArrowRight size={17} aria-hidden="true" />
              </Link>
            </div>
            <div className="marketing-self-host">
              <h3>Self-host with Docker Compose</h3>
              <p>Run Lite with ClickHouse or Standard with an OpenTelemetry Collector and Prometheus.</p>
              <a className="marketing-text-link" href={`${repository}/blob/HEAD/docs/operations.md`}>
                Read the operations guide <ArrowUpRight size={15} aria-hidden="true" />
              </a>
            </div>
          </div>
        </section>
      </main>

      <footer className="marketing-container marketing-footer">
        <a className="marketing-brand" href="#top">TraceForge</a>
        <a href={repository}>Source on GitHub</a>
        <a href={`${repository}/blob/HEAD/LICENSE`}>Apache 2.0</a>
      </footer>
    </div>
  );
}
