"use client";

import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Braces,
  Check,
  ChevronDown,
  Database,
  Layers3,
  Network,
  Radio,
  Server,
  SlidersHorizontal,
  Sparkles,
  Terminal,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import "./landing.css";
import TraceRoutes, { RibbonBend, RibbonHero, RibbonSpine } from "./trace-routes";

const spans = [
  { operation: "POST /checkout", service: "gateway", start: 0, duration: 248, color: "emerald" },
  { operation: "create_order", service: "orders", start: 24, duration: 196, color: "cobalt" },
  { operation: "INSERT orders", service: "postgres", start: 84, duration: 116, color: "indigo" },
  { operation: "publish order.created", service: "worker", start: 204, duration: 36, color: "coral" },
];

const stackRowTop = [
  { name: "OpenTelemetry", icon: Radio },
  { name: "OTLP / HTTP", icon: Network },
  { name: "ClickHouse", icon: Database },
];

const stackRowBottom = [
  { name: "PostgreSQL", icon: Server },
  { name: "Prometheus", icon: Activity },
  { name: "Node.js 22", icon: Braces },
  { name: "Python 3.10+", icon: Terminal },
];

const products = [
  {
    icon: Layers3,
    title: "Trace Explorer",
    description:
      "Search retained traces by operation, service, duration, failure status, or trace ID. Open the waterfall in seconds.",
    href: "/workspace",
    cta: "Read more",
  },
  {
    icon: Network,
    title: "Service Map",
    description:
      "Follow parent-child spans across APIs, workers, and databases to trace observed dependencies across services.",
    href: "/workspace",
    cta: "Read more",
  },
  {
    icon: SlidersHorizontal,
    title: "Sampling Studio",
    description:
      "Estimate retained trace volume and model head or tail sampling policies before updating your SDK or Collector.",
    href: "/workspace",
    cta: "Read more",
  },
  {
    icon: Braces,
    title: "Runtime SDKs",
    description:
      "Instrument Node.js and Python services with a single preload or launcher, or send from any OpenTelemetry SDK.",
    href: "/workspace?view=integrations",
    cta: "Read more",
  },
];

const runtimeTabs = [
  {
    id: "node",
    label: "Node.js Preload",
    title: "Node.js Preload",
    description:
      "Instrument HTTP servers and outgoing client requests in Node.js 22 without changing application handlers. Pass --require @traceforge-cloud/node with your workspace DSN and every span is captured automatically.",
    href: "/workspace?view=integrations",
    cta: "Configure Node.js",
  },
  {
    id: "python",
    label: "Python Launcher",
    title: "Python Launcher",
    description:
      "Wrap FastAPI, Uvicorn, Flask, or Django processes with traceforge-run. Environment variables load cleanly from .env while inherited runtime overrides keep precedence.",
    href: "/workspace?view=integrations",
    cta: "Configure Python",
  },
  {
    id: "otlp",
    label: "OTLP / HTTP Collector",
    title: "OTLP / HTTP Collector",
    description:
      "Already running OpenTelemetry? Point any initialized HTTP/protobuf exporter at your workspace ingestion endpoint with Bearer authorization—no extra runtime package required.",
    href: "/workspace?view=integrations",
    cta: "Copy OTLP settings",
  },
  {
    id: "clickhouse",
    label: "ClickHouse Storage",
    title: "ClickHouse Storage",
    description:
      "Store spans in columnar ClickHouse tables engineered for fast workspace-scoped filtering by operation, service, error status, latency percentile, and exact trace ID.",
    href: "/workspace",
    cta: "Open Trace Explorer",
  },
  {
    id: "sampling",
    label: "Tail Sampling Policy",
    title: "Tail Sampling Policy",
    description:
      "Model retention in Sampling Studio before deploying Collector rules. Keep 100% of failed and slow traces while sampling healthy baseline traffic at a predictable ratio.",
    href: "/workspace",
    cta: "Open Sampling Studio",
  },
];

const navyStats = [
  {
    value: "100%",
    label: "OTLP NATIVE",
    title: "Standard protobuf ingestion",
    description:
      "Ingests uncompressed OTLP/HTTP protobuf traces directly from Node.js, Python, or any existing OpenTelemetry SDK.",
    href: "/workspace?view=integrations",
  },
  {
    value: "Sub-ms",
    label: "CONTEXT PROPAGATION",
    title: "End-to-end trace linking",
    description:
      "Propagates W3C traceparent headers across HTTP clients, queues, and downstream services into unified waterfalls.",
    href: "/workspace",
  },
  {
    value: "2x",
    label: "DEPLOYMENT MODES",
    title: "Lite & Standard pipelines",
    description:
      "Run FastAPI direct-to-ClickHouse in Lite mode, or route through an OpenTelemetry Collector with Prometheus metrics.",
    href: "/workspace",
  },
  {
    value: "Tail",
    label: "RETENTION CONTROL",
    title: "Keep errors & slow traces",
    description:
      "Preview retention percentages in Sampling Studio and keep the traces that matter without noisy storage spikes.",
    href: "/workspace",
  },
];

const reasons = [
  { lead: "End-to-end timelines", rest: "across services, queues, and databases" },
  { lead: "OpenTelemetry native,", rest: "built on standard OTLP/HTTP protobuf" },
  { lead: "ClickHouse speed:", rest: "columnar storage for retained spans" },
  { lead: "Sampling Studio", rest: "to model retention before deploying policies" },
  { lead: "Self-host or cloud", rest: "with Docker Compose Lite and Standard modes." },
];

const recentTraceRows = [
  { op: "POST /checkout", service: "gateway", duration: "248 ms", status: "200 OK", ok: true },
  { op: "POST /payments/charge", service: "billing", duration: "812 ms", status: "502 ERR", ok: false },
  { op: "GET /orders/recent", service: "orders", duration: "64 ms", status: "200 OK", ok: true },
];

function TracePreview() {
  const [selected, setSelected] = useState(0);
  const span = spans[selected];

  return (
    <figure className="trace-preview">
      <figcaption className="preview-heading">
        <div>
          <span className="preview-tag">
            <Activity size={13} /> Sample trace
          </span>
          <strong>Checkout request</strong>
        </div>
        <span className="preview-total">248 ms total</span>
      </figcaption>
      <div className="preview-ruler" aria-hidden="true">
        <span>0 ms</span>
        <span>125 ms</span>
        <span>250 ms</span>
      </div>
      <div className="preview-spans" aria-label="Sample checkout spans">
        {spans.map((item, index) => (
          <button
            key={item.operation}
            type="button"
            aria-pressed={index === selected}
            onClick={() => setSelected(index)}
            className="preview-span"
          >
            <span>
              <strong>{item.operation}</strong>
              <small>{item.service}</small>
            </span>
            <span className="preview-track" aria-hidden="true">
              <span
                className={`preview-bar ${item.color}`}
                style={{ left: `${item.start / 2.5}%`, width: `${item.duration / 2.5}%` }}
              />
            </span>
          </button>
        ))}
      </div>
      <div className="preview-detail" aria-live="polite">
        <span>
          {span.service}
          <ArrowRight size={13} />
          <strong>{span.operation}</strong>
        </span>
        <strong>{span.duration} ms</strong>
      </div>
    </figure>
  );
}

export default function Landing({ accountMode, signedIn }: { accountMode: boolean; signedIn: boolean }) {
  const needsAccount = accountMode && !signedIn;
  const workspaceLabel = signedIn ? "Dashboard" : "Open workspace";
  const primaryHref = needsAccount ? "/signup" : "/workspace";
  const primaryLabel = needsAccount ? "Create an account" : workspaceLabel;
  const [activeTabId, setActiveTabId] = useState(runtimeTabs[0].id);
  const activeTab = runtimeTabs.find((t) => t.id === activeTabId) ?? runtimeTabs[0];

  return (
    <div className="marketing" id="top">
      <header className="marketing-nav-wrap">
        <nav className="marketing-nav" aria-label="Main navigation">
          <Link className="marketing-brand" href="/">
            <span className="brand-mark">
              <Workflow size={19} />
            </span>
            TraceForge
          </Link>

          <div className="marketing-nav-links">
            <a href="#platform">
              Platform <ChevronDown size={14} />
            </a>
            <a href="#products">
              Products <ChevronDown size={14} />
            </a>
            <a href="#architecture">
              Architecture <ChevronDown size={14} />
            </a>
            <a href="#integrations">Integrations</a>
          </div>

          <div className="marketing-account-links">
            {needsAccount ? (
              <>
                <Link className="marketing-button nav-cta" href="/login?next=%2Fworkspace">
                  Log in
                </Link>
                <Link className="marketing-button primary-cta" href="/signup?next=%2Fworkspace">
                  Sign up
                </Link>
              </>
            ) : (
              <>
                <Link className="marketing-button nav-cta" href="/workspace?view=integrations">
                  Integrations
                </Link>
                <Link className="marketing-button primary-cta" href="/workspace">
                  {workspaceLabel}
                </Link>
              </>
            )}
          </div>
        </nav>
      </header>

      <main>
        {/* 1. HERO (Ribbon converges to x=876) */}
        <section className="marketing-hero" aria-labelledby="hero-title">
          <RibbonHero />
          <div className="marketing-hero-inner">
            <div className="hero-copy">
              <h1 id="hero-title">
                The tracing platform
                <br />
                <span>that maps the whole request</span>
              </h1>
              <p className="hero-description">
                One OTLP endpoint for services, queues, and databases. Inspect nested spans, trace
                cross-service dependencies, and isolate slow calls in milliseconds.
              </p>
            </div>
          </div>
        </section>

        <RibbonBend from="right" to="center" />

        {/* 2. THE PLATFORM + STACKED FEATURE CARDS (Connected by center spine x=600) */}
        <section className="ribbon-section platform-flow" id="platform" aria-labelledby="platform-title">
          <RibbonSpine position="center" />

          <div className="section-header platform-top-header marketing-reveal">
            <p className="marketing-kicker">THE PLATFORM</p>
            <h2 id="platform-title">Tracing, end to end, on one platform.</h2>
            <p className="section-subtitle">
              Every step of distributed observability, from OTLP ingestion to root cause, in one
              API and workspace.
            </p>
          </div>

          <div className="feature-rows">
            {/* Row 1: Waterfall */}
            <article className="feature-row marketing-reveal">
              <div className="feature-row-copy">
                <span className="pill-badge">WATERFALL &amp; SPAN INSPECTION</span>
                <h3>
                  Trace timelines that pinpoint <span>every slow span first</span>
                </h3>
                <p className="feature-row-lead">
                  Click any request to inspect nested service calls, queue hops, and database queries.
                </p>
                <ul className="feature-check-list">
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Click spans interactively to inspect exact start offsets and durations.
                  </li>
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Filter retained traces by operation, service, latency, or failure status.
                  </li>
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Zero sampling blind spots on failing requests with tail retention.
                  </li>
                </ul>
              </div>
              <div className="feature-row-card-wrap">
                <TracePreview />
              </div>
            </article>

            {/* Row 2: Service Dependency Map */}
            <article className="feature-row marketing-reveal">
              <div className="feature-row-copy">
                <span className="pill-badge">SERVICE DEPENDENCIES</span>
                <h3>
                  Live service topology, derived from <span>observed spans.</span>
                </h3>
                <p className="feature-row-lead">
                  Follow cross-service parent-child relationships across APIs, databases, and background workers.
                </p>
                <ul className="feature-check-list">
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Automatically maps callers, targets, and call counts from retained traces.
                  </li>
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Highlights p95 edge latency and failed downstream handoffs immediately.
                  </li>
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Works uniformly across monoliths and multi-service OTLP architectures.
                  </li>
                </ul>
              </div>
              <div className="feature-row-card-wrap">
                <div className="ui-mockup-card">
                  <div className="mockup-header">
                    <div>
                      <span className="mockup-title">Service Map</span>
                      <small>Observed parent-child call graph</small>
                    </div>
                    <span className="mockup-chip mockup-chip-indigo">LIVE GRAPH</span>
                  </div>
                  <TraceRoutes />
                  <div className="mockup-footnote">
                    <span className="dot-green" /> 3 active service edges · p95 196 ms
                  </div>
                </div>
              </div>
            </article>

            {/* Row 3: Trace Search & Failure Triage */}
            <article className="feature-row marketing-reveal">
              <div className="feature-row-copy">
                <span className="pill-badge">TRACE SEARCH &amp; TRIAGE</span>
                <h3>
                  From alert to root cause, with the <span>span history to back it up.</span>
                </h3>
                <p className="feature-row-lead">
                  Isolate failing endpoints and inspect full trace metadata without jumping between tools.
                </p>
                <ul className="feature-check-list">
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Instant search by 32-character trace ID, service name, or duration threshold.
                  </li>
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Inspect HTTP status codes, span attributes, and parent IDs side by side.
                  </li>
                  <li>
                    <span className="check-dot"><Check size={12} /></span>
                    Workspace-scoped queries backed by ClickHouse and PostgreSQL sessions.
                  </li>
                </ul>
              </div>
              <div className="feature-row-card-wrap">
                <div className="ui-mockup-card">
                  <div className="mockup-header">
                    <div>
                      <span className="mockup-title">Recent Traces</span>
                      <small>Workspace span query &amp; status audit</small>
                    </div>
                    <span className="mockup-chip">3 retained</span>
                  </div>
                  <div className="mockup-table">
                    <div className="mockup-table-head">
                      <span>OPERATION</span>
                      <span>LATENCY</span>
                      <span>STATUS</span>
                    </div>
                    {recentTraceRows.map((row) => (
                      <div className="mockup-table-row" key={row.op}>
                        <span>
                          <strong>{row.op}</strong>
                          <small>{row.service}</small>
                        </span>
                        <span className="mono-cell">{row.duration}</span>
                        <span className={`status-pill ${row.ok ? "status-ok" : "status-err"}`}>
                          {row.status}
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className="mockup-audit">
                    <span>span.error=true on billing/charge</span>
                    <strong>812 ms</strong>
                  </div>
                </div>
              </div>
            </article>

            {/* Row 4: Interactive Pastel Tabbed Card (Athena-style Showcase) */}
            <div className="tabbed-showcase marketing-reveal">
              <div className="tabbed-showcase-left" role="tablist" aria-label="TraceForge capabilities">
                {runtimeTabs.map((tab) => {
                  const selected = tab.id === activeTab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      className={`tabbed-item ${selected ? "is-active" : ""}`}
                      onClick={() => setActiveTabId(tab.id)}
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>
              <div className="tabbed-showcase-right" role="tabpanel">
                <div className="tabbed-right-title">
                  <h3>{activeTab.title}</h3>
                  <Sparkles size={18} />
                </div>
                <p>{activeTab.description}</p>
                <Link className="tabbed-cta" href={activeTab.href}>
                  {activeTab.cta} <ArrowRight size={15} />
                </Link>
              </div>
            </div>
          </div>
        </section>

        <RibbonBend from="center" to="right" compact />

        {/* 3. PARTNER / TELEMETRY STACK GRID (Right spine x=876 -> bends to left x=120) */}
        <section className="ribbon-section stack-section marketing-reveal" id="architecture" aria-labelledby="stack-title">
          <RibbonSpine position="right" />
          <div className="stack-panel">
            <div className="stack-copy">
              <p className="stack-kicker" id="stack-title">
                BUILT FOR
                <br />
                <span>OPEN STANDARDS AND MODERN OBSERVABILITY STACKS</span>
              </p>
            </div>
            <div className="stack-tiles">
              <div className="stack-row stack-row-3">
                {stackRowTop.map(({ name, icon: Icon }) => (
                  <div className="stack-tile" key={name}>
                    <Icon size={20} strokeWidth={1.8} />
                    <span>{name}</span>
                  </div>
                ))}
              </div>
              <div className="stack-row stack-row-4">
                {stackRowBottom.map(({ name, icon: Icon }) => (
                  <div className="stack-tile" key={name}>
                    <Icon size={20} strokeWidth={1.8} />
                    <span>{name}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>

        <RibbonBend from="right" to="left" />

        {/* 4. STANDALONE PRODUCTS 2x2 BENTO GRID (Left spine x=120 -> bends to center x=600 into Dark Navy) */}
        <section className="ribbon-section products-section" id="products" aria-labelledby="products-title">
          <RibbonSpine position="left" />
          <div className="section-header marketing-reveal">
            <p className="marketing-kicker">PRODUCTS</p>
            <h2 id="products-title">Also available as focused tools.</h2>
            <p className="section-subtitle">
              Everything above is one platform. Each capability also stands on its own.
            </p>
          </div>

          <div className="products-grid marketing-reveal">
            {products.map(({ icon: Icon, title, description, href, cta }) => (
              <article className="product-card" key={title}>
                <div className="product-card-top">
                  <Icon size={22} strokeWidth={1.75} />
                  <h3>{title}</h3>
                </div>
                <div className="product-card-body">
                  <p>{description}</p>
                  <Link className="product-read-more" href={href}>
                    {cta} <ArrowRight size={15} />
                  </Link>
                </div>
              </article>
            ))}
          </div>
        </section>

        <RibbonBend from="left" to="center" />

        {/* 5. DARK MIDNIGHT NAVY BENTO METRICS SECTION ("Real pipelines. Real visibility.") */}
        <section className="navy-metrics-section marketing-reveal" aria-labelledby="navy-metrics-title">
          <div className="navy-metrics-card">
            <div className="navy-metrics-intro">
              <p className="navy-kicker">ARCHITECTURE OUTCOMES</p>
              <h2 id="navy-metrics-title">
                Real pipelines.
                <br />
                <span>Real visibility.</span>
              </h2>
              <p>
                OpenTelemetry ingestion, ClickHouse storage, and interactive waterfall triage built
                for production engineering teams.
              </p>
            </div>
            <div className="navy-metrics-grid">
              {navyStats.map((stat) => (
                <article className="navy-stat-card" key={stat.title}>
                  <div className="navy-stat-top">
                    <div>
                      <strong>{stat.value}</strong>
                      <small>{stat.label}</small>
                    </div>
                    <span className="navy-stat-badge">{stat.title}</span>
                  </div>
                  <div className="navy-stat-bottom">
                    <p>{stat.description}</p>
                    <Link href={stat.href}>
                      Explore <ArrowRight size={14} />
                    </Link>
                  </div>
                </article>
              ))}
            </div>
          </div>
        </section>

        <RibbonBend from="center" to="center" compact />

        {/* 6. ICE-BLUE ECOSYSTEM STRIP */}
        <section className="ecosystem-strip-wrap marketing-reveal" aria-labelledby="ecosystem-title">
          <div className="ecosystem-strip">
            <h2 id="ecosystem-title">
              Built for <span>high-throughput production telemetry</span>
            </h2>
            <div className="ecosystem-mosaic">
              <div className="mosaic-col">
                <div className="mosaic-card mosaic-tall">
                  <span className="mosaic-brand">ClickHouse</span>
                  <p className="mosaic-quote">
                    Columnar span storage engineered for sub-second filtering by service, status, and duration.
                  </p>
                </div>
              </div>
              <div className="mosaic-col">
                <div className="mosaic-card">
                  <span className="mosaic-brand">Node.js 22</span>
                </div>
                <div className="mosaic-card">
                  <span className="mosaic-brand">Python 3.10+</span>
                </div>
              </div>
              <div className="mosaic-col">
                <div className="mosaic-card mosaic-tall">
                  <div className="mosaic-top-row">
                    <span className="mosaic-brand mosaic-brand-blue">OTLP / HTTP</span>
                    <ArrowUpRight size={15} className="mosaic-arrow" />
                  </div>
                  <strong className="mosaic-stat">Protobuf ingestion</strong>
                </div>
              </div>
              <div className="mosaic-col">
                <div className="mosaic-card">
                  <span className="mosaic-brand">PostgreSQL</span>
                </div>
                <div className="mosaic-card">
                  <span className="mosaic-brand">Prometheus</span>
                </div>
              </div>
              <div className="mosaic-col">
                <div className="mosaic-card mosaic-tall">
                  <span className="mosaic-brand">Tail Sampling</span>
                  <strong className="mosaic-stat">Errors &amp; slow traces</strong>
                </div>
              </div>
            </div>
          </div>
        </section>

        <RibbonBend from="center" to="left" />

        {/* 7. REASONS FLOATING PILL CLOUD (Left spine x=120 -> bends to center x=600) */}
        <section className="ribbon-section reasons-section marketing-reveal" aria-labelledby="reasons-title">
          <RibbonSpine position="left" />
          <div className="section-header">
            <p className="marketing-kicker">REASONS</p>
            <h2 id="reasons-title">
              And if you need a few
              <br />
              more reasons to switch.
            </h2>
            <p className="section-subtitle">
              What engineering teams rely on from their very first trace.
            </p>
          </div>

          <div className="reasons-cloud">
            {reasons.map((item) => (
              <div className="reason-pill" key={item.lead}>
                <span>{item.lead}</span> {item.rest}
              </div>
            ))}
          </div>
        </section>

        <RibbonBend from="left" to="center" />

        {/* 8. FINAL MIDNIGHT NAVY CTA BANNER */}
        <section className="navy-cta-section marketing-reveal" id="integrations" aria-labelledby="integration-title">
          <div className="navy-cta-card">
            <p className="navy-kicker">GET STARTED</p>
            <h2 id="integration-title">Send your first trace in minutes.</h2>
            <p>
              Install the Node.js or Python package, or point any existing OpenTelemetry OTLP
              exporter at your workspace.
            </p>
            <div className="navy-cta-actions">
              <Link className="marketing-button primary-cta hero-cta" href="/workspace?view=integrations">
                View integration setup
                <span className="cta-icon-box" aria-hidden="true">
                  <ArrowUpRight size={15} />
                </span>
              </Link>
              <Link className="marketing-button navy-secondary-cta" href={primaryHref}>
                {workspaceLabel}
              </Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="marketing-footer">
        <Link className="marketing-brand" href="/">
          <span className="brand-mark">
            <Workflow size={18} />
          </span>
          TraceForge
        </Link>
        <div className="footer-links">
          <a href="#platform">Platform</a>
          <a href="#products">Products</a>
          <a href="#architecture">Architecture</a>
          <a href="#integrations">Integrations</a>
        </div>
        <a className="footer-top" href="#top">
          Back to top ↑
        </a>
      </footer>
    </div>
  );
}
