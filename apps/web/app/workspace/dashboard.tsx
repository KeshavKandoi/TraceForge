"use client";

import { Activity, ChevronRight, CircleHelp, GitBranch, Layers3, Network, Search, Settings, SlidersHorizontal, Workflow } from "lucide-react";
import Link from "next/link";
import { scaleLinear } from "d3-scale";
import { FormEvent, useEffect, useState } from "react";
import SettingsForm from "./settings-form";

type Trace = { trace_id: string; start_ns: string; operation: string; services: string[]; duration_ms: number; span_count: number; failed: boolean };
type Span = { span_id: string; parent_id: string; service: string; operation: string; start_ns: string; end_ns: string; duration_ms: number; failed: boolean; attributes?: Record<string, string> };
type Detail = { trace_id: string; spans: Span[]; truncated: boolean };
type Graph = { nodes: { service: string }[]; edges: {source: string; target: string; retained_calls: string}[]; truncated: boolean };
type Overview = { summary: { traces: number; failed_traces: number; services: number; p95_ms: number | null }; recent: Trace[]; source?: string; performance?: Metric };
type Metric = Record<string, number | null> & { source?: string };
const pages = [
  { name: "Overview", icon: Activity }, { name: "Trace Explorer", icon: Layers3 },
  { name: "Service Map", icon: Network }, { name: "Sampling Studio", icon: SlidersHorizontal }, { name: "Integrations", icon: CircleHelp },
];

export default function Dashboard({ ingestionEndpoint, localPreview, multiUser, initialPage = "Overview" }: {
  ingestionEndpoint: string; localPreview: boolean; multiUser: boolean; initialPage?: string;
}) {
  const [token, setToken] = useState("");
  const [signedIn, setSignedIn] = useState(false);
  const [sessionLoading, setSessionLoading] = useState(multiUser);
  const [email, setEmail] = useState("");
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const canView = multiUser ? signedIn : localPreview || Boolean(token);
  const [draft, setDraft] = useState("");
  const [page, setPage] = useState(initialPage);
  const [minutes, setMinutes] = useState("60");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [revision, setRevision] = useState(0);
  const [palette, setPalette] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [writerUnavailable, setWriterUnavailable] = useState(false);
  const [rows, setRows] = useState<Trace[]>([]);
  const [overview, setOverview] = useState<Overview>();
  const [metrics, setMetrics] = useState<Metric>({});
  const [graph, setGraph] = useState<Graph>();
  const [detail, setDetail] = useState<Detail>();
  const [selected, setSelected] = useState<Span>();
  const [traceId, setTraceId] = useState("");
  const [cursor, setCursor] = useState("");
  const [next, setNext] = useState("");
  const [failures, setFailures] = useState(false);

  function signInAgain() {
    location.replace(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
  }

  useEffect(() => {
    if (!multiUser) return;
    const controller = new AbortController();
    async function checkSession() {
      try {
        const response = await fetch("/api/auth/session", { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 401) {
          signInAgain();
          return;
        }
        if (!response.ok) throw new Error();
        const account = await response.json();
        if (!controller.signal.aborted) {
          setEmail(account.email);
          setSignedIn(true);
        }
      } catch {
        if (!controller.signal.aborted) setAuthError("Could not check your session. Refresh to try again.");
      } finally {
        if (!controller.signal.aborted) setSessionLoading(false);
      }
    }
    void checkSession();
    return () => controller.abort();
  }, [multiUser]);

  async function signOut() {
    setAuthBusy(true);
    setAuthError("");
    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      if (!response.ok) throw new Error();
      location.replace("/login");
    } catch {
      setAuthError("Could not sign out. Try again.");
    } finally {
      setAuthBusy(false);
    }
  }

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const id = params.get("trace");
    if (params.get("view") === "integrations") setPage("Integrations");
    if (id && /^[0-9a-f]{32}$/.test(id)) { setTraceId(id); setPage("Trace Explorer"); }
    function keyboard(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPalette(value => !value);
      }
      if (event.key === "Escape") setPalette(false);
    }
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  }, []);

  useEffect(() => {
    if (!canView || page === "Integrations" || page === "Sampling Studio" || page === "Settings") return;
    const controller = new AbortController();
    let path = `traces?minutes=${minutes}&operation=${encodeURIComponent(query)}`;
    if (failures) path += "&error=true";
    if (cursor) path += `&cursor=${encodeURIComponent(cursor)}`;
    if (page === "Overview") path = `${multiUser ? "overview" : "metrics"}?minutes=${minutes}`;
    if (page === "Service Map") path = `services/graph?minutes=${minutes}`;
    if (page === "Trace Explorer" && traceId) path = `traces/${traceId}`;
    setLoading(true);
    setError("");
    setWriterUnavailable(false);
    fetch(`/api/${path}`, { headers: token ? { authorization: `Bearer ${token}` } : undefined, signal: controller.signal })
      .then(async response => {
        const result = await response.json();
        if (response.status === 401 && multiUser && !controller.signal.aborted) signInAgain();
        if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Request failed");
        if (controller.signal.aborted) return;
        if (page === "Overview" && multiUser) setOverview(result);
        else if (page === "Overview") setMetrics(result);
        else if (page === "Service Map") setGraph(result);
        else if (traceId) {
          const trace: Detail = result;
          setDetail(trace);
          setSelected(previous => trace.spans.find(span => span.span_id === previous?.span_id)
            ?? trace.spans.find(span => span.failed) ?? trace.spans[0]);
        }
        else {
          setRows(result.items);
          setNext(result.next_cursor ?? "");
          if (!result.items.length && !cursor && !query && !failures) {
            void fetch("/api/ingestion/status", { signal: controller.signal, cache: "no-store" })
              .then(response => response.json())
              .then(status => {
                if (!controller.signal.aborted) setWriterUnavailable(status.writerUnavailable === true);
              }).catch(() => {});
          }
        }
      })
      .catch(reason => { if (!controller.signal.aborted) setError(String(reason.message)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [canView, multiUser, token, page, minutes, query, revision, traceId, cursor, failures]);

  function openTrace(id: string) {
    setPage("Trace Explorer");
    setTraceId(id);
    setDetail(undefined);
    setSelected(undefined);
    history.replaceState(null, "", id ? `/workspace?trace=${id}` : "/workspace");
  }

  function navigate(name: string) {
    openTrace("");
    setPage(name);
    setPalette(false);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    setPalette(false);
    if (/^[0-9a-f]{32}$/.test(search.trim())) openTrace(search.trim());
    else { navigate("Trace Explorer"); setQuery(search.trim()); setCursor(""); }
  }

  return <div className="shell">
    <aside>
      <Link className="brand" href="/"><Workflow size={22}/><strong>TraceForge</strong></Link>
      <div className="workspace"><GitBranch size={16}/> {localPreview ? "Local preview" : "Workspace"}</div>
      <nav aria-label="Workspace">
        {pages.map(({ name, icon: Icon }) => <button key={name} aria-current={name === page ? "page" : undefined}
          onClick={() => navigate(name)}><Icon size={17}/>{name}</button>)}
      {multiUser && signedIn && <Link className="settings-link" href="/workspace/settings" aria-current={page === "Settings" ? "page" : undefined}><Settings size={17}/> Settings</Link>}
      </nav>
      <Link className="workspace-home" href="/">Back to homepage</Link>
    </aside>
    <main>
      <header><span>Workspace <ChevronRight size={13}/> <strong>{page}</strong></span>
        <button onClick={() => setPalette(!palette)}><Search size={15}/> Search <kbd>⌘ K</kbd></button>
        {token && <button onClick={() => { setToken(""); setDraft(""); }}>Lock</button>}
        {signedIn && <button disabled={authBusy} onClick={() => void signOut()}>Sign out</button>}
      </header>
      <section className="content">
        <div className="title"><div><h1>{page}</h1><p>{page === "Overview" ? (multiUser ? "Trace activity in your workspace." : "See every dependency. Understand every delay.") :
          page === "Trace Explorer" ? "Search and inspect retained OpenTelemetry spans." :
          page === "Service Map" ? "Cross-service parent and child spans in retained traces." :
          page === "Sampling Studio" ? "Estimate trace retention and prepare SDK configuration." :
          page === "Settings" ? "Manage your account and password." : "Connect an OpenTelemetry application to your Collector."}</p></div>
          {canView && !["Integrations", "Sampling Studio", "Settings"].includes(page) && <div className="controls"><select aria-label="Time range" value={minutes}
            onChange={event => { setMinutes(event.target.value); setCursor(""); }}>
            <option value="15">Last 15 minutes</option><option value="60">Last hour</option>
            <option value="360">Last 6 hours</option><option value="1440">Last 24 hours</option>
          </select><button onClick={() => setRevision(value => value + 1)}>Refresh</button></div>}
        </div>
        {palette && <form className="panel search" onSubmit={submit}>
          <input autoFocus aria-label="Search traces" placeholder="Search traces" value={search} onChange={event => setSearch(event.target.value)}/>
          <button>Search traces</button>
          {pages.map(({name}) => <button key={name} type="button" onClick={() => navigate(name)}>{name}</button>)}
        </form>}
        {authError && <p role="alert">{authError}</p>}
        {sessionLoading ? <p role="status">Checking your session…</p> : multiUser && !signedIn ?
          <Link href="/login">Sign in to your workspace</Link> : page === "Settings" ?
          <SettingsForm email={email}/> : page === "Sampling Studio" ? <SamplingLab/> : page === "Integrations" ? <IntegrationGuide key={token} endpoint={ingestionEndpoint} token={token} authenticated={signedIn || Boolean(token)} onUnlock={() => navigate("Overview")} onExplore={() => navigate("Trace Explorer")}/> : !canView ? <form className="panel login" onSubmit={event => { event.preventDefault(); setToken(draft); setDraft(""); }}>
          <div className="login-icon"><Workflow size={24}/></div>
          <h2>Unlock your workspace</h2><p>Enter the access token configured for this TraceForge instance.</p>
          <label htmlFor="token">Workspace token</label><input id="token" type="password" required value={draft} onChange={event => setDraft(event.target.value)}/>
          <button className="accent">Unlock workspace</button>
        </form> : loading ? <div className="panel skeleton" role="status">Loading telemetry…</div> :
          error ? <div className="panel" role="alert"><p>{error}</p><button onClick={() => setRevision(value => value + 1)}>Retry</button></div> :
          page === "Overview" && multiUser ? overview && <WorkspaceOverview data={overview} onTrace={openTrace}
            onConnect={() => navigate("Integrations")} onExplore={() => navigate("Trace Explorer")}/> : page === "Overview" ? <div className="metrics">
            {Object.entries({requests:"Requests",errors:"Server errors",throughput:"Requests / sec",average_seconds:"Average latency",
              p50_seconds:"P50 latency",p95_seconds:"P95 latency",p99_seconds:"P99 latency",collector_up:"Collector scrape"}).filter(([key]) => key !== "collector_up" || !metrics.source).map(([key,label]) => {
              const value = metrics[key];
              const display = value == null ? "—" : key === "collector_up" ? (value ? "Up" : "Down") :
                key.endsWith("_seconds") ? `${(value * 1000).toFixed(1)} ms` : value.toLocaleString(undefined, {maximumFractionDigits: 1});
              return <article className="panel metric" key={key}><Activity size={18} aria-hidden="true"/><span>{label}</span><strong>{display}</strong><small>{metrics.source ? "Retained server spans" : "Prometheus"}</small></article>;
            })}
          </div> : page === "Service Map" ? <div className="panel">
            <h2>Observed dependencies</h2>
            {graph?.nodes.length ? <p>{graph.nodes.map(node => node.service).join(" · ")}</p> : <p>No services in the selected window.</p>}
            {graph?.edges.map(edge => <div className="edge" key={JSON.stringify([edge.source,edge.target])}>{edge.source}
              <ChevronRight size={16}/>{edge.target}<small>{edge.retained_calls} retained calls</small></div>)}
            {graph?.truncated && <p>Showing the first 500 services and dependencies.</p>}
          </div> : traceId ? detail && <div>
            <TraceHeader key={detail.trace_id} detail={detail} onBack={() => openTrace("")}/>
            {detail.truncated && <p>Showing up to 5,000 recorded steps.</p>}
            <Waterfall detail={detail} selected={selected} onSelect={setSelected}/>
            {selected && <StepDetails key={selected.span_id} span={selected}/>}
          </div> : <>
            <form className="controls filters" onSubmit={submit}><input aria-label="Search by operation or trace ID" placeholder="Search traces"
              value={search} onChange={event => setSearch(event.target.value)}/><button>Search</button>
              <label><input type="checkbox" checked={failures} onChange={event => { setFailures(event.target.checked); setCursor(""); }}/> Errors only</label></form>
            <div className="panel table">
              <table><thead><tr><th>Operation</th><th>Services</th><th>Start</th><th>Duration</th><th>Steps</th><th>Status</th></tr></thead>
                <tbody>{rows.map(row => <tr key={row.trace_id}><td><button onClick={() => openTrace(row.trace_id)}>{row.operation}</button></td><td>{row.services.join(", ")}</td>
                  <td>{new Date(Number(BigInt(row.start_ns) / 1000000n)).toLocaleTimeString()}</td><td>{row.duration_ms.toFixed(2)} ms</td>
                  <td>{row.span_count}</td><td className={row.failed ? "failed" : ""}>{row.failed ? "Error" : "No error recorded"}</td></tr>)}</tbody></table>
              {!rows.length && (writerUnavailable
                ? <p role="status">Trace ingestion is currently unavailable. ClickHouse writer access needs attention.</p>
                : <p>No retained traces match these filters.</p>)}
            </div>
            <div className="controls pagination">{cursor && <button onClick={() => setCursor("")}>First page</button>}
              {next && <button onClick={() => setCursor(next)}>Next page</button>}</div>
          </>}
      </section>
    </main>
  </div>;
}

function TraceHeader({ detail, onBack }: { detail: Detail; onBack: () => void }) {
  const [copyStatus, setCopyStatus] = useState("");
  const root = detail.spans.find(span => !span.parent_id) ?? detail.spans[0];

  async function copy(value: string, label: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopyStatus(`${label} copied`);
    } catch {
      setCopyStatus("Clipboard unavailable");
    }
  }

  return <section className="panel trace-summary">
    <div className="controls trace-header">
      <button onClick={onBack}>All traces</button>
      <button onClick={() => void copy(location.href, "Trace link")}>Copy trace link</button>
      <small role="status">{copyStatus}</small>
    </div>
    <h2>{root?.operation ?? "Trace details"}</h2>
    <p>{detail.spans.length.toLocaleString()} recorded {detail.spans.length === 1 ? "step" : "steps"}</p>
    <details>
      <summary>Trace reference</summary>
      <div className="controls trace-reference"><code>{detail.trace_id}</code>
        <button onClick={() => void copy(detail.trace_id, "Trace ID")}>Copy trace ID</button>
      </div>
    </details>
  </section>;
}

function StepDetails({ span }: { span: Span }) {
  const failure = span.attributes?.["delivery.failure_reason"];
  const failureLabel = failure?.replaceAll("_", " ").replace(/^./, character => character.toUpperCase());

  return <section className="panel step-detail">
    <h2>{span.operation}</h2>
    <dl>
      <div><dt>Service</dt><dd>{span.service}</dd></div>
      <div><dt>Duration</dt><dd>{span.duration_ms.toFixed(2)} ms</dd></div>
      <div><dt>Status</dt><dd className={span.failed ? "failed" : undefined}>{span.failed ? "Failed" : "No error recorded"}</dd></div>
    </dl>
    {span.failed && failureLabel && <p className="failed"><strong>Failure reason</strong> · {failureLabel}</p>}
    <details><summary>Technical details</summary><pre>{JSON.stringify(span, null, 2)}</pre></details>
  </section>;
}

function WorkspaceOverview({ data, onTrace, onConnect, onExplore }: {
  data: Overview; onTrace: (id: string) => void; onConnect: () => void; onExplore: () => void;
}) {
  const { summary, recent } = data;
  const cards = [
    { label: "Traces", value: Number(summary.traces).toLocaleString(), icon: Layers3 },
    { label: "Failed traces", value: Number(summary.failed_traces).toLocaleString(), icon: Activity },
    { label: "Services", value: Number(summary.services).toLocaleString(), icon: Network },
    { label: "P95 trace duration", value: summary.p95_ms == null ? "—" : `${summary.p95_ms.toFixed(2)} ms`, icon: Activity },
  ];

  return <>
    <div className="metrics overview-metrics">
      {cards.map(({ label, value, icon: Icon }) => <article className="panel metric" key={label}>
        <Icon size={18} aria-hidden="true"/><span>{label}</span><strong>{value}</strong>
      </article>)}
    </div>
    {data.performance && <section className="panel">
      <h2>Lite request performance</h2>
      <p>Based on retained server spans in this workspace.</p>
      <div className="metrics overview-metrics">
        {[
          ["Observed requests", Number(data.performance.requests).toLocaleString()],
          ["Observed errors", Number(data.performance.errors).toLocaleString()],
          ["Request rate", `${Number(data.performance.throughput).toFixed(2)}/s`],
          ["P95 request latency", data.performance.p95_seconds == null
            ? "—" : `${(data.performance.p95_seconds * 1000).toFixed(2)} ms`],
        ].map(([label, value]) => <article className="panel metric" key={label}>
          <span>{label}</span><strong>{value}</strong>
        </article>)}
      </div>
    </section>}
    <section className="panel table">
      <div className="controls overview-heading"><h2>Recent traces</h2><button onClick={onExplore}>Open Trace Explorer</button></div>
      {recent.length ? <table>
        <thead><tr><th>Operation</th><th>Services</th><th>Duration</th><th>Status</th></tr></thead>
        <tbody>{recent.map(trace => <tr key={trace.trace_id}>
          <td><button onClick={() => onTrace(trace.trace_id)}>{trace.operation}</button></td>
          <td>{trace.services.join(", ")}</td><td>{trace.duration_ms.toFixed(2)} ms</td>
          <td className={trace.failed ? "failed" : undefined}>{trace.failed ? "Error" : "No error recorded"}</td>
        </tr>)}</tbody>
      </table> : <><p>No traces in this time range. Try a wider range or send a request to your app.</p>
        <button className="accent" onClick={onConnect}>Connect an app</button></>}
    </section>
  </>;
}

function IntegrationGuide({ endpoint, token, authenticated, onUnlock, onExplore }: {
  endpoint: string; token: string; authenticated: boolean; onUnlock: () => void; onExplore: () => void;
}) {
  const [credential, setCredential] = useState("");
  const [language, setLanguage] = useState<"node" | "python" | "otel">("node");
  const [nodeSetup, setNodeSetup] = useState<"plain" | "preinstalled">("plain");
  const [downloadOrigin, setDownloadOrigin] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  const [delivery, setDelivery] = useState<{ connected: boolean; latest_span_start_ms: string | null } | null>();
  // Enable each entry only after installation from its public registry is verified.
  const published: { node: string | null; python: string | null } = {
    node: null,
    python: null,
  };
  const release = language === "otel" ? null : published[language];
  const available = language !== "python" || Boolean(release);
  const plainNode = language === "node" && nodeSetup === "plain" && !release;

  useEffect(() => { setDownloadOrigin(window.location.origin); }, []);

  async function refreshDelivery(signal?: AbortSignal) {
    try {
      const response = await fetch("/api/integrations/status", {
        headers: token ? { authorization: `Bearer ${token}` } : undefined,
        cache: "no-store", signal,
      });
      if (!response.ok) throw new Error();
      setDelivery(await response.json());
    } catch {
      if (!signal?.aborted) setDelivery(null);
    }
  }

  useEffect(() => {
    if (!authenticated) return;
    const controller = new AbortController();
    void refreshDelivery(controller.signal);
    return () => controller.abort();
  }, [authenticated, token]);

  const runtimeSettings = ["OTEL_SERVICE_NAME=my-app", "TRACEFORGE_LOG_EXPORTS=1",
    ...(language === "node" && (release || nodeSetup === "plain")
      ? [`NODE_OPTIONS="--require=${release ? "@keshavkandoi/traceforge-node" : "./.traceforge/preload.cjs"}"`] : []),
  ];
  const otelSettings = (key: string) => [
    "OTEL_SERVICE_NAME=my-app",
    "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf",
    `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${endpoint}`,
    `OTEL_EXPORTER_OTLP_TRACES_HEADERS=authorization=Bearer%20${key}`,
    "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=none",
    "OTEL_METRICS_EXPORTER=none",
    "OTEL_LOGS_EXPORTER=none",
  ].join("\n");
  const dsn = credential && `TRACEFORGE_DSN='${endpoint.replaceAll("'", "%27")}#${encodeURIComponent(credential).replaceAll("'", "%27")}'`;
  const environment = language === "otel" ? otelSettings(encodeURIComponent(credential)) : [dsn, ...runtimeSettings].join("\n");
  const install = [
    "mkdir -p .traceforge",
    "npm install --prefix .traceforge --no-save --no-package-lock --ignore-scripts @opentelemetry/api@1.10.0 @opentelemetry/instrumentation-http@0.301.2 @opentelemetry/otlp-transformer@0.301.2 @opentelemetry/resources@3.1.1 @opentelemetry/sdk-node@0.301.2 @opentelemetry/sdk-trace@3.1.1 @opentelemetry/instrumentation-express@0.73.0 @opentelemetry/instrumentation-pg@0.78.0",
    `curl -fsSL '${downloadOrigin}/traceforge.cjs' -o .traceforge/preload.cjs`,
  ].join(" &&\n");

  async function loadDsn() {
    setLoading(true);
    setStatus("");
    try {
      const response = await fetch("/api/integrations/ingestion-key", {
        headers: token ? { authorization: `Bearer ${token}` } : undefined, cache: "no-store",
      });
      if (!response.ok) {
        setStatus(response.status === 401 ? "Unlock the workspace with a valid token." : "Ingestion credentials are unavailable.");
        return;
      }
      const { key } = await response.json();
      setCredential(key);
    } catch {
      setStatus("Could not load the connection URL.");
    } finally {
      setLoading(false);
    }
  }

  async function copyDsn() {
    try {
      await navigator.clipboard.writeText(environment);
      setStatus("Copied");
    } catch {
      setStatus("Clipboard unavailable. Try copying the connection URL from the masked field and adding the other settings manually.");
    }
  }

  return <article className="panel guide">
    <h2>Connect an app</h2>
    <div className="controls">
      <label>Language{" "}
        <select value={language} onChange={event => {
          const value = event.target.value;
          if (value === "node" || value === "python" || value === "otel") setLanguage(value);
          setStatus("");
        }}>
          <option value="node">Node.js</option>
          <option value="python">Python</option>
          <option value="otel">Existing OpenTelemetry</option>
        </select>
      </label>
      {authenticated && <button type="button" onClick={() => void refreshDelivery()}>Refresh delivery status</button>}
    </div>
    {authenticated && <p role="status">
      {delivery === undefined ? "Checking trace delivery…" : delivery === null ? "Trace delivery status is unavailable." :
        delivery.connected && delivery.latest_span_start_ms
          ? `Traces received in this workspace. Latest span started ${new Date(Number(delivery.latest_span_start_ms)).toLocaleString()}.`
          : "No retained traces in this workspace yet."}
    </p>}
    {language === "node" && !release && <label>Node.js setup{" "}
      <select value={nodeSetup} onChange={event => {
        setNodeSetup(event.target.value === "preinstalled" ? "preinstalled" : "plain");
        setStatus("");
      }}>
        <option value="plain">Existing Node.js 22 app</option>
        <option value="preinstalled">TraceForge runtime already installed</option>
      </select>
    </label>}
    {!available && <p>The Python package has not been published. Use Existing OpenTelemetry if your app already exports traces.</p>}
    {available && <>
      {release && <pre>{language === "python" ? "pip install traceforge-observability" : "npm install @keshavkandoi/traceforge-node"}</pre>}
      {plainNode && <details><summary>Install the Node.js runtime</summary>
        <p>Run this in the app’s startup directory or during your hosting build.</p>
        {downloadOrigin && <pre>{install}</pre>}
      </details>}
      <p>Copy these settings into your app’s server environment. Set <code>my-app</code> to the name you want in Trace Explorer.</p>
      <pre>{language === "otel" ? otelSettings("YOUR_WORKSPACE_KEY")
        : ["TRACEFORGE_DSN='<workspace connection URL>'", ...runtimeSettings].join("\n")}</pre>
      {endpoint.startsWith("http:") && <p>This connection URL is for apps running on the same machine as the TraceForge API.</p>}
      {!endpoint ? <p role="status">A public HTTPS ingestion endpoint is required to connect remote apps.</p> :
        !authenticated ? <button className="accent" type="button" onClick={onUnlock}>Unlock workspace to get settings</button> :
        <div className="controls">
          {credential ? <>
            <input aria-label="Workspace connection secret" readOnly value={language === "otel" ? credential : dsn}
              type="password" onFocus={event => event.target.select()}/>
            <button className="accent" type="button" onClick={() => void copyDsn()}>Copy environment variables</button>
          </> : <button className="accent" type="button" disabled={loading} onClick={() => void loadDsn()}>
            {loading ? "Loading…" : "Get workspace settings"}
          </button>}
        </div>}
      {language === "node" && <p>Keep your usual start command when your host injects the environment before Node starts. For a local file, run <code>node --env-file=.env server.js</code> with your actual entry file. Append the preload to any existing <code>NODE_OPTIONS</code>.</p>}
      {language === "python" && <pre>traceforge-run uvicorn main:app</pre>}
      {language === "otel" && <p>Start the app with its existing OpenTelemetry instrumentation enabled.</p>}
      <p>Send an HTTP request after startup, then refresh delivery status. If traces are missing, check for a runtime startup message, invalid credentials, or an export failure in app logs.</p>
    </>}
    <p role="status">{status}</p>
    <button type="button" onClick={onExplore}>Open Trace Explorer</button>
    <details><summary>Local development endpoints</summary>
      <pre>{`OTLP/HTTP  http://localhost:4318/v1/traces
OTLP/gRPC  localhost:4317
Zipkin     http://localhost:9411/api/v2/spans`}</pre>
    </details>
  </article>;
}

function Waterfall({ detail, selected, onSelect }: { detail: Detail; selected?: Span; onSelect: (span: Span) => void }) {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [zoom, setZoom] = useState(1);
  const spans = new Map(detail.spans.map(span => [span.span_id, span]));
  const children = new Map<string, Span[]>();
  for (const span of detail.spans) {
    const siblings = children.get(span.parent_id) ?? [];
    siblings.push(span);
    children.set(span.parent_id, siblings);
  }
  const visited = new Set<string>();
  const rows: { span: Span; depth: number; hidden: boolean }[] = [];
  function walk(root: Span) {
    const queue = [{ span: root, depth: 0, hidden: false }];
    while (queue.length) {
      const row = queue.pop()!;
      if (visited.has(row.span.span_id)) continue;
      visited.add(row.span.span_id);
      rows.push(row);
      const descendants = children.get(row.span.span_id) ?? [];
      for (let index = descendants.length - 1; index >= 0; index--) {
        queue.push({span: descendants[index], depth: row.depth + 1, hidden: row.hidden || collapsed.has(row.span.span_id)});
      }
    }
  }
  for (const span of detail.spans) if (!spans.has(span.parent_id)) walk(span);
  for (const span of detail.spans) walk(span);
  const origin = BigInt(detail.spans[0]?.start_ns ?? "0");
  const relative = (value: string) => Number(BigInt(value) - origin) / 1e6;
  const extent = Math.max(0.01, ...detail.spans.map(span => relative(span.end_ns)));
  const scale = scaleLinear().domain([0, extent]).range([0, 100]);
  return <section className="panel waterfall">
    <div className="controls"><h2>Trace timeline</h2><label>Zoom <input type="range" min="1" max="8" value={zoom}
      onChange={event => setZoom(Number(event.target.value))}/></label></div>
    <div className="timeline-scroll">
      <div style={{width: `${zoom * 100}%`}}>
        <div className="span-row"><strong>Operation</strong><div className="ruler">{[0,.25,.5,.75,1].map(fraction =>
          <small key={fraction}>{(extent * fraction).toFixed(1)} ms</small>)}</div></div>
        {rows.filter(row => !row.hidden).map(({span,depth}) => <div className="span-row" key={span.span_id}>
          <div className="span-label" style={{paddingLeft: Math.min(depth, 12) * 12}}>
            {children.has(span.span_id) && <button aria-label={collapsed.has(span.span_id) ? "Expand nested steps" : "Collapse nested steps"}
              aria-expanded={!collapsed.has(span.span_id)} onClick={() => {
                const newCollapsed = new Set(collapsed);
                if (newCollapsed.has(span.span_id)) newCollapsed.delete(span.span_id); else newCollapsed.add(span.span_id);
                setCollapsed(newCollapsed);
              }}>{collapsed.has(span.span_id) ? "+" : "−"}</button>}
            <button aria-pressed={selected?.span_id === span.span_id} onClick={() => onSelect(span)} title={span.operation}>
              {span.operation}<small>{span.service}{span.parent_id && !spans.has(span.parent_id) ? " · Previous step unavailable" : ""}</small></button>
          </div>
          <div className="track"><div className={span.failed ? "bar danger" : "bar"} title={`${span.duration_ms.toFixed(2)} ms`}
            style={{left: `${scale(relative(span.start_ns))}%`, width: `${scale(span.duration_ms)}%`}}/></div>
        </div>)}
      </div>
    </div>
  </section>;
}

function SamplingLab() {
  const [volume, setVolume] = useState(10000);
  const [size, setSize] = useState(8);
  const [head, setHead] = useState(10);
  const [slow, setSlow] = useState(4);
  const [error, setError] = useState(2);
  const [baseline, setBaseline] = useState(10);
  const [wait, setWait] = useState(10);
  const [threshold, setThreshold] = useState(1000);
  // The model assumes statistical independence between slow and failed requests.
  const keep = 1 - (1 - slow / 100) * (1 - error / 100);
  const policies = [
    { label: "No sampling", fraction: 1 },
    { label: "Head sampling", fraction: head / 100 },
    { label: "Tail sampling", fraction: keep + (1 - keep) * baseline / 100 },
  ];
  const count = (value: number) => Math.round(value).toLocaleString();
  const storage = (value: number) => `${(value / 1024).toFixed(2)} MiB`;
  return <>
    <section className="panel">
      <h2>Sampling simulation</h2>
      <p>Estimates use a one-hour window, equal trace sizes, and independent slow and error rates.</p>
      <div className="sampling-controls">
        {[
          { label: "Requests per hour", min: 0, max: 100000000, value: volume, set: setVolume },
          { label: "Average trace size (KiB)", min: 1, max: 1048576, value: size, set: setSize },
          { label: "Slow threshold (ms)", min: 1, max: 300000, value: threshold, set: setThreshold },
          { label: "Requests above threshold (%)", min: 0, max: 100, value: slow, set: setSlow },
          { label: "Errors (%)", min: 0, max: 100, value: error, set: setError },
          { label: "Tail decision wait (seconds)", min: 1, max: 300, value: wait, set: setWait },
        ].map(({label, min, max, value, set}) => <label key={label}>{label}<input type="number" min={min} max={max} value={value}
          onChange={event => set(Math.min(max, Math.max(min, Number(event.target.value))))}/></label>)}
        <label>Head retention ({head}%)<input type="range" min="0" max="100" value={head} onChange={event => setHead(Number(event.target.value))}/></label>
        <label>Normal tail retention ({baseline}%)<input type="range" min="0" max="100" value={baseline}
          onChange={event => setBaseline(Number(event.target.value))}/></label>
      </div>
    </section>
    <div className="panel table"><table><thead><tr><th>Mode</th><th>Selected</th><th>Discarded</th><th>Export payload</th><th>Payload saved</th></tr></thead>
      <tbody>{policies.map(({ label, fraction }) => <tr key={label}><td>{label}</td><td>{count(volume * fraction)}</td>
        <td>{count(volume * (1 - fraction))}</td><td>{storage(volume * fraction * size)}</td>
        <td>{((1 - fraction) * 100).toFixed(1)}%</td></tr>)}</tbody></table></div>
    <section className="panel"><h2>Tail buffer estimate</h2><p>{count(volume / 3600 * wait)} traces in the decision window, about {storage(volume / 3600 * wait * size)} of trace payload. Database compression, Collector object overhead, and burst traffic can change actual usage.</p></section>
    <section className="panel"><h2>SDK configuration</h2><p>Set these variables in the application environment and restart the application. Deployment is manual.</p>
      <pre>{`OTEL_TRACES_SAMPLER=parentbased_traceidratio
OTEL_TRACES_SAMPLER_ARG=${head / 100}`}</pre></section>
  </>;
}
