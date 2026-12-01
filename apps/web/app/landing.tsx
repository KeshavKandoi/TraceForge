"use client";

import { Activity, ArrowDown, ArrowDownRight, ArrowRight, Braces, Database, Layers3, Network, Radio, SlidersHorizontal, Workflow } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import "./landing.css";
import ThemeToggle from "./theme-toggle";
import TraceRoutes from "./trace-routes";

const spans = [
  { operation: "POST /checkout", service: "gateway", start: 0, duration: 248, color: "mint" },
  { operation: "create_order", service: "orders", start: 24, duration: 196, color: "blue" },
  { operation: "INSERT orders", service: "postgres", start: 84, duration: 116, color: "lilac" },
  { operation: "publish order.created", service: "worker", start: 204, duration: 36, color: "mint" },
];

const features = [
  { icon: Layers3, title: "Trace Explorer", description: "Search retained traces by operation or trace ID. Open the waterfall to see how long each service call took." },
  { icon: Network, title: "Service Map", description: "Follow parent and child spans across services to see which dependencies a request touched." },
  { icon: SlidersHorizontal, title: "Sampling Studio", description: "Estimate how much trace data you’ll retain and prepare an OpenTelemetry SDK sampling configuration." },
];

function TracePreview() {
  const [selected, setSelected] = useState(0);
  const span = spans[selected];
  return <figure className="trace-preview">
    <figcaption className="preview-heading">
      <div><span className="preview-tag"><Activity size={14} /> Sample trace</span><strong>Checkout request</strong></div>
      <span className="preview-total">248 ms total</span>
    </figcaption>
    <div className="preview-ruler" aria-hidden="true"><span>0 ms</span><span>125 ms</span><span>250 ms</span></div>
    <div className="preview-spans" aria-label="Sample checkout spans">
      {spans.map((item, index) => <button key={item.operation} type="button" aria-pressed={index === selected}
        onClick={() => setSelected(index)} className="preview-span">
        <span><strong>{item.operation}</strong><small>{item.service}</small></span>
        <span className="preview-track" aria-hidden="true">
          <span className={`preview-bar ${item.color}`} style={{ left: `${item.start / 2.5}%`, width: `${item.duration / 2.5}%` }} />
        </span>
      </button>)}
    </div>
    <div className="preview-detail" aria-live="polite"><span>{span.service}<ArrowRight size={13} /><strong>{span.operation}</strong></span><strong>{span.duration} ms</strong></div>
  </figure>;
}

export default function Landing({ accountMode, signedIn }: { accountMode: boolean; signedIn: boolean }) {
  const needsAccount = accountMode && !signedIn;
  const workspaceLabel = signedIn ? "Dashboard" : "Open workspace";
  return <div className="marketing" id="top">
    <nav className="marketing-nav" aria-label="Main navigation">
      <Link className="marketing-brand" href="/"><span><Workflow size={22} /></span>TraceForge</Link>
      <div className="marketing-nav-links"><a href="#platform">Platform</a><a href="#integrations">Integrations</a></div>
      <div className="marketing-account-links">
        <ThemeToggle/>
        {needsAccount ? <>
          <Link className="marketing-button nav-cta" href="/login">Log in</Link>
          <Link className="marketing-button primary-cta" href="/signup">Sign up <ArrowRight size={16} /></Link>
        </> : <Link className="marketing-button nav-cta" href="/workspace">{workspaceLabel} <ArrowRight size={16} /></Link>}
      </div>
    </nav>
    <main>
      <section className="marketing-hero" aria-labelledby="hero-title">
        <div className="marketing-hero-inner">
          <div className="hero-copy">
            <p className="marketing-kicker"><span /> Distributed tracing</p>
            <h1 id="hero-title">Follow the request.<br /><em>Find the delay.</em></h1>
            <p className="hero-description">Follow a request across services, queues, and databases. Find the calls that failed and the spans that made it slow.</p>
            <div className="marketing-actions">
              <Link className="marketing-button primary-cta" href={needsAccount ? "/signup" : "/workspace"}>{needsAccount ? "Sign up" : workspaceLabel} <ArrowRight size={18} /></Link>
              <a className="marketing-text-link" href="#platform">Explore the platform <ArrowDown size={16} /></a>
            </div>
          </div>
          <div className="hero-topology"><TraceRoutes /></div>
        </div>
      </section>
      <section className="marketing-stack marketing-reveal" aria-labelledby="stack-title">
        <h2 id="stack-title">Built for open telemetry</h2>
        <div className="technology-grid">
        <span><Radio size={19} /> OpenTelemetry</span>
        <span><Braces size={19} /> Zipkin</span>
        <span><Database size={19} /> ClickHouse</span>
        <span><Activity size={19} /> Prometheus</span>
        </div>
      </section>
      <section className="marketing-platform" id="platform" aria-labelledby="platform-title">
        <div className="platform-intro">
          <p className="marketing-kicker"><span /> The platform</p>
          <h2 id="platform-title">From request to root cause.</h2>
          <p>Inspect the path a request took, see how services depend on each other, and tune the traces you keep.</p>
        </div>
        <div className="marketing-preview marketing-reveal"><TracePreview /></div>
        <div className="feature-grid marketing-reveal">
          {features.map(({ icon: Icon, title, description }) => <article className="feature-card" key={title}>
            <div className="feature-icon"><Icon size={24} /></div>
            <h3>{title}</h3><p>{description}</p>
          </article>)}
        </div>
      </section>
      <section className="marketing-integrations marketing-reveal" id="integrations" aria-labelledby="integration-title">
        <div><p className="marketing-kicker"><span /> Integrations</p>
          <h2 id="integration-title">Send your first trace.</h2>
          <p>Install the Node.js or Python package, or connect an existing OpenTelemetry exporter.</p>
        </div>
        <Link className="marketing-button primary-cta" href="/workspace?view=integrations">View integration setup <ArrowDownRight size={18} /></Link>
      </section>
    </main>
    <footer className="marketing-footer">
      <Link className="marketing-brand" href="/"><span><Workflow size={19} /></span>TraceForge</Link>
      <a href="#top">Back to top ↑</a>
    </footer>
  </div>;
}
