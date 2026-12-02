"use client";

import { Activity, ArrowRight, ChevronRight, CircleHelp, GitBranch, Layers3, PanelLeft, Network, Search, Settings, SlidersHorizontal, Workflow } from "lucide-react";
import Link from "next/link";
import { scaleLinear } from "d3-scale";
import { FormEvent, useEffect, useRef, useState } from "react";
import SettingsForm from "./settings-form";
import Intelligence, { analyzeTrace, InvestigationPanel, SamplingRecommendations, type Investigation } from "./intelligence";
import IntegrationGuide from "./integration-guide";

type Trace = { trace_id: string; start_ns: string; operation: string; services: string[]; duration_ms: number; span_count: number; failed: boolean };
type Span = { span_id: string; parent_id: string; service: string; operation: string; start_ns: string; end_ns: string; duration_ms: number; failed: boolean; attributes?: Record<string, string> };
type Detail = { trace_id: string; spans: Span[]; truncated: boolean };
type Graph = { nodes: { service: string }[]; edges: {source: string; target: string; retained_calls: string; failed_calls?: string; p95_ms?: number}[]; truncated: boolean };
type Overview = { summary: { traces: number; failed_traces: number; services: number; p50_ms?: number | null; p95_ms: number | null; p99_ms?: number | null }; trend?: TrendBucket[]; bucket_ms?: number; services?: { name: string; spans: string; failed_spans: string; p95_ms: number }[]; slow_operations?: { name: string; service: string; spans: string; p95_ms: number }[]; recent: Trace[]; source?: string; performance?: Metric };
type TrendBucket = { bucket_ms: number | string; traces: number | string; failed_traces: number | string; p95_ms: number };
type Metric = Record<string, number | null> & { source?: string };
const workspacePages = [
  { name: "Overview", icon: Activity }, { name: "Trace Explorer", icon: Layers3 },
  { name: "Service Map", icon: Network }, { name: "Sampling Studio", icon: SlidersHorizontal }, { name: "Integrations", icon: CircleHelp },
];

export default function Dashboard({ ingestionEndpoint, localPreview, multiUser, initialPage = "Overview" }: {
  ingestionEndpoint: string; localPreview: boolean; multiUser: boolean; initialPage?: string;
}) {
  const pages = multiUser ? [...workspacePages, { name: "Intelligence", icon: Activity }] : workspacePages;
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [serviceFilter, setServiceFilter] = useState("");
  const [durationFilter, setDurationFilter] = useState("");
  const [appliedFilters, setAppliedFilters] = useState({service: "", duration: ""});
  const [traceSort, setTraceSort] = useState<{ column: "start" | "duration"; ascending: boolean }>({ column: "start", ascending: false });
  const [token, setToken] = useState("");
  const [signedIn, setSignedIn] = useState(false);
  const [sessionLoading, setSessionLoading] = useState(multiUser);
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState<string | null>(null);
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
  const [cursorHistory, setCursorHistory] = useState([""]);
  const cursor = cursorHistory.at(-1) ?? "";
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
          setUsername(account.username ?? null);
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
    if (!canView || page === "Integrations" || page === "Sampling Studio" || page === "Settings" || page === "Intelligence") return;
    const controller = new AbortController();
    let path = `traces?minutes=${minutes}&operation=${encodeURIComponent(query)}`;
    if (appliedFilters.service) path += `&service=${encodeURIComponent(appliedFilters.service)}`;
    if (appliedFilters.duration) path += `&minimum_ms=${encodeURIComponent(appliedFilters.duration)}`;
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
          if (!result.items.length && !cursor && !query && !failures && !appliedFilters.service && !appliedFilters.duration) {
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
  }, [canView, multiUser, token, page, minutes, query, revision, traceId, cursor, failures, appliedFilters]);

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
    else { navigate("Trace Explorer"); setQuery(search.trim()); setAppliedFilters({service: serviceFilter.trim(), duration: durationFilter}); setCursorHistory([""]); }
  }

  const sortedRows = traceSort.column === "start" ? (traceSort.ascending ? [...rows].reverse() : rows) :
    [...rows].sort((a, b) => (a.duration_ms - b.duration_ms) * (traceSort.ascending ? 1 : -1));
  const changeTraceSort = (column: "start" | "duration") => {
    setTraceSort(previous => ({ column, ascending: previous.column === column && !previous.ascending }));
  };

  const parts = (username || email.split("@")[0]).match(/[\p{L}\p{N}]+/gu) ?? [];
  const initials = (parts.length > 1 ? parts.slice(0, 2).map(part => Array.from(part)[0]).join("")
    : Array.from(parts[0] ?? "TF").slice(0, 2).join("")).toUpperCase();

  return <div className="shell" data-collapsed={sidebarCollapsed}>
    <aside>
      <Link className="brand" href="/"><Workflow size={22}/><strong>TraceForge</strong></Link>
      <div className="workspace"><GitBranch size={16}/> {localPreview ? "Local preview" : "Workspace"}</div>
      <nav aria-label="Workspace">
        {pages.map(({ name, icon: Icon }) => <button key={name} aria-current={name === page ? "page" : undefined}
          aria-label={name} title={name} onClick={() => navigate(name)}><Icon size={17}/><span>{name}</span></button>)}
      {multiUser && signedIn && <Link className="settings-link" href="/workspace/settings" aria-current={page === "Settings" ? "page" : undefined}><Settings size={17}/><span>Settings</span></Link>}
      </nav>
      {signedIn ? <Link className="workspace-avatar" href="/workspace/settings" aria-label="Account settings" title={username || email}>
        {initials}
      </Link> : <Link className="workspace-home" href="/">Back to homepage</Link>}
    </aside>
    <main>
      <header><button type="button" className="sidebar-toggle" onClick={() => setSidebarCollapsed(value => !value)}
        aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!sidebarCollapsed}><PanelLeft size={17}/></button><span>Workspace <ChevronRight size={13}/> <strong>{page}</strong></span>
        <button onClick={() => setPalette(!palette)}><Search size={15}/> Search <kbd>⌘ K</kbd></button>
        {token && <button onClick={() => { setToken(""); setDraft(""); }}>Lock</button>}
      </header>
      <section className="content">
        <div className="title"><div><h1>{page}</h1><p>{page === "Overview" ? (multiUser ? "Trace activity in your workspace." : "See every dependency. Understand every delay.") :
          page === "Trace Explorer" ? "Search and inspect retained OpenTelemetry spans." :
          page === "Service Map" ? "Cross-service parent and child spans in retained traces." :
          page === "Sampling Studio" ? "Estimate trace retention and prepare SDK configuration." :
          page === "Intelligence" ? "Investigate anomalies and incidents in retained traces." :
          page === "Settings" ? "Manage your account and password." : "Install instrumentation and check trace delivery."}</p></div>
          {canView && !["Integrations", "Sampling Studio", "Settings", "Intelligence"].includes(page) && <div className="controls"><select aria-label="Time range" value={minutes}
            onChange={event => { setMinutes(event.target.value); setCursorHistory([""]); }}>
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
          <SettingsForm email={email} username={username} signingOut={authBusy} onSignOut={() => void signOut()}/> : page === "Intelligence" ? <Intelligence onTrace={openTrace}/> : page === "Sampling Studio" ? <><SamplingLab/>{multiUser && <SamplingRecommendations/>}</> : page === "Integrations" ? <IntegrationGuide key={token} endpoint={ingestionEndpoint} token={token} authenticated={signedIn || Boolean(token)} onUnlock={() => navigate("Overview")} onExplore={() => navigate("Trace Explorer")}/> : !canView ? <form className="panel login" onSubmit={event => { event.preventDefault(); setToken(draft); setDraft(""); }}>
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
          </div> : page === "Service Map" ? <ServiceDependencies key={minutes} graph={graph}/> : traceId ? detail && <TraceInvestigation key={detail.trace_id} detail={detail} selected={selected}
            onSelect={setSelected} onBack={() => openTrace("")} enabled={multiUser}/> : <>
            <form className="controls filters" onSubmit={submit}><input aria-label="Search by operation or trace ID" placeholder="Search traces"
              value={search} onChange={event => setSearch(event.target.value)}/>
              <input aria-label="Filter by exact service name" placeholder="Service name" maxLength={128} value={serviceFilter} onChange={event => setServiceFilter(event.target.value)}/>
              <input aria-label="Minimum duration in milliseconds" placeholder="Min duration (ms)" type="number" min="0" max="31536000000" step="any" value={durationFilter} onChange={event => setDurationFilter(event.target.value)}/>
              <button>Apply filters</button>
              <label><input type="checkbox" checked={failures} onChange={event => { setFailures(event.target.checked); setCursorHistory([""]); }}/> Errors only</label></form>
            <div className="panel table">
              <table><thead><tr><th>Operation</th><th>Services</th>
                {(["start", "duration"] as const).map(column => <th key={column} aria-sort={traceSort.column === column ?
                  (traceSort.ascending ? "ascending" : "descending") : "none"}>
                  <button title="Sort the current page" onClick={() => changeTraceSort(column)}>
                    {column === "start" ? "Start" : "Duration"} {traceSort.column === column && (traceSort.ascending ? "↑" : "↓")}
                  </button>
                </th>)}
                <th>Spans</th><th>Status</th></tr></thead>
                <tbody>{sortedRows.map(row => <tr key={row.trace_id}><td><button onClick={() => openTrace(row.trace_id)}>{row.operation}</button></td><td>{row.services.join(", ")}</td>
                  <td><TraceTime nanos={row.start_ns}/></td><td>{row.duration_ms.toFixed(2)} ms</td>
                  <td>{row.span_count}</td><td className={row.failed ? "failed" : ""}>{row.failed ? "Error" : "No error recorded"}</td></tr>)}</tbody></table>
              {!rows.length && (writerUnavailable
                ? <p role="status">Trace ingestion is currently unavailable. ClickHouse writer access needs attention.</p>
                : <p>No retained traces match these filters.</p>)}
            </div>
            <div className="controls pagination">{cursor && <button onClick={() => setCursorHistory(history => history.slice(0, -1))}>Previous page</button>}
              {(cursor || next) && <small>Page {cursorHistory.length}</small>}
              {next && <button onClick={() => setCursorHistory(history => [...history, next])}>Next page</button>}</div>
          </>}
      </section>
    </main>
  </div>;
}

function TraceTime({ nanos }: { nanos: string }) {
  const started = new Date(Number(BigInt(nanos) / 1000000n));
  const minutes = Math.round((started.getTime() - Date.now()) / 60000);
  const relative = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" })
    .format(Math.abs(minutes) < 60 ? minutes : Math.round(minutes / 60), Math.abs(minutes) < 60 ? "minute" : "hour");
  return <time dateTime={started.toISOString()} title={started.toLocaleString()}>{relative}</time>;
}

function ServiceDependencies({ graph }: { graph?: Graph }) {
  const [selected, setSelected] = useState("");
  const [zoom, setZoom] = useState(100);
  const service = graph?.nodes.find(node => node.service === selected)?.service ?? graph?.nodes[0]?.service;
  const edges = graph?.edges.filter(edge => edge.source === service || edge.target === service) ?? [];

  return <section className="panel dependencies">
    <h2>Observed dependencies</h2>
    {service ? <>
      <div className="controls">
        <label>Service <select value={service} onChange={event => setSelected(event.target.value)}>
          {graph?.nodes.map(node => <option key={node.service}>{node.service}</option>)}
        </select></label>
        {edges.length > 0 && <label>Zoom <input type="range" min="100" max="200" value={zoom}
          onChange={event => setZoom(Number(event.target.value))}/></label>}
      </div>
      <p>Showing direct dependencies from retained parent and child spans.</p>
      {edges.length ? <div className="dependency-scroll" tabIndex={0} aria-label="Dependency diagram">
        <ul style={{ minWidth: `${zoom}%` }}>{edges.map(edge => <li key={JSON.stringify([edge.source, edge.target])}>
          <button type="button" aria-pressed={service === edge.source} onClick={() => setSelected(edge.source)}>{edge.source}</button>
          <span className="dependency-edge"><span>{Number(edge.retained_calls).toLocaleString()} retained calls
            {edge.failed_calls != null && <small>{(100 * Number(edge.failed_calls) / Number(edge.retained_calls)).toFixed(1)}% failed</small>}
            {edge.p95_ms != null && <small>P95 {edge.p95_ms.toFixed(2)} ms</small>}
          </span><ArrowRight size={18} aria-label="calls"/></span>
          <button type="button" aria-pressed={service === edge.target} onClick={() => setSelected(edge.target)}>{edge.target}</button>
        </li>)}</ul>
      </div> : <p>No cross-service calls were observed for {service} in this window.</p>}
      {graph?.truncated && <p>Showing up to 500 services and dependencies.</p>}
    </> : <p>No services were observed in the selected window.</p>}
  </section>;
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
  const [copied, setCopied] = useState(false);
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
    <details><summary>Span attributes and identifiers</summary>
      <div className="controls trace-reference"><code>{span.span_id}</code>
        <button onClick={async () => {
          try { await navigator.clipboard.writeText(span.span_id); setCopied(true); }
          catch { setCopied(false); }
        }}>{copied ? "Span ID copied" : "Copy span ID"}</button>
      </div>
      <pre>{JSON.stringify(span, null, 2)}</pre>
    </details>
  </section>;
}

function ActivityTrend({ buckets, width }: { buckets: TrendBucket[]; width: number }) {
  const [metric, setMetric] = useState<"traces" | "failed_traces" | "p95_ms">("traces");
  const [focused, setFocused] = useState<number>();
  const peak = Math.max(0, ...buckets.map(bucket => Number(bucket[metric])));
  const scaleMax = peak || 1;
  const first = Number(buckets[0]?.bucket_ms ?? 0);
  const last = Number(buckets.at(-1)?.bucket_ms ?? first);
  const active = buckets.find(bucket => Number(bucket.bucket_ms) === focused);
  const count = Math.round((last - first) / width) + 1;
  const times = count > 0 && count <= 30 ? Array.from({ length: count }, (_, index) => first + index * width) :
    buckets.map(bucket => Number(bucket.bucket_ms));
  const formatTime = (timestamp: number | string) => new Date(Number(timestamp)).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return <section className="panel">
    <div className="controls overview-heading"><h2>Retained trace activity</h2>
      <select aria-label="Trend metric" value={metric} onChange={event => {
        const value = event.target.value;
        if (value === "traces" || value === "failed_traces" || value === "p95_ms") setMetric(value);
      }}>
        <option value="traces">Traces</option><option value="failed_traces">Failed traces</option><option value="p95_ms">P95 duration (ms)</option>
      </select>
    </div>
    {buckets.length ? <>
      <p>{width / 60000}-minute buckets · peak {peak.toLocaleString(undefined, { maximumFractionDigits: 2 })}{metric === "p95_ms" ? " ms" : ""}</p>
      <div className="trend-bars" aria-label="Trend by time bucket">
        {times.map(time => {
          const bucket = buckets.find(item => Number(item.bucket_ms) === time);
          const value = bucket ? Number(bucket[metric]) : 0;
          const label = `${formatTime(time)} · ${bucket ? value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + (metric === "p95_ms" ? " ms" : "") : "No retained traces"}`;
          return <button key={time} type="button" title={label} aria-label={label} aria-pressed={focused === time} onClick={() => setFocused(time)}>
            <span style={{ height: `${Math.max(1, value / scaleMax * 100)}%` }}/>
          </button>;
        })}
      </div>
      <div className="trend-axis"><small>{formatTime(first)}</small><small>{formatTime(last)}</small></div>
      <p role="status">{active ? `${formatTime(active.bucket_ms)} · ${Number(active.traces)} traces · ${Number(active.failed_traces)} failed · P95 ${active.p95_ms.toFixed(2)} ms` : "Select a time bucket to inspect it."}</p>
    </> : <p>No retained traces in this time range.</p>}
  </section>;
}

function WorkspaceOverview({ data, onTrace, onConnect, onExplore }: {
  data: Overview; onTrace: (id: string) => void; onConnect: () => void; onExplore: () => void;
}) {
  const { summary, recent } = data;
  const cards = [
    { label: "Retained traces", value: Number(summary.traces).toLocaleString(), icon: Layers3 },
    { label: "Failed traces", value: Number(summary.failed_traces).toLocaleString(), icon: Activity },
    { label: "Observed services", value: Number(summary.services).toLocaleString(), icon: Network },
    { label: "Trace error rate", value: Number(summary.traces) ? `${(100 * Number(summary.failed_traces) / Number(summary.traces)).toFixed(1)}%` : "—", icon: Activity },
    ...(["P50", "P95", "P99"] as const).map(percentile => {
      const value = summary[`${percentile.toLowerCase() as "p50" | "p95" | "p99"}_ms`];
      return { label: `${percentile} trace duration`, value: value == null ? "—" : `${value.toFixed(2)} ms`, icon: Activity };
    }),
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
          ...(["P50", "P95", "P99"] as const).map(percentile => {
            const value = data.performance?.[`${percentile.toLowerCase()}_seconds`];
            return [`${percentile} request latency`, value == null ? "—" : `${(value * 1000).toFixed(2)} ms`];
          }),
        ].map(([label, value]) => <article className="panel metric" key={label}>
          <span>{label}</span><strong>{value}</strong>
        </article>)}
      </div>
    </section>}
    {data.trend && data.bucket_ms && <ActivityTrend buckets={data.trend} width={data.bucket_ms}/>}
    {recent.length > 0 && <section className="panel">
      <h2>Recent trace durations</h2>
      <p>Duration in milliseconds for the latest retained traces.</p>
      <div className="overview-duration-chart">
        {recent.map(trace => <button key={trace.trace_id} type="button" onClick={() => onTrace(trace.trace_id)}
          title={`${trace.operation} · ${trace.duration_ms.toFixed(2)} ms`}>
          <span>{trace.operation}</span>
          <span className="duration-track"><span className={trace.failed ? "duration-fill failed-fill" : "duration-fill"}
            style={{ width: `${trace.duration_ms / Math.max(0.01, ...recent.map(item => item.duration_ms)) * 100}%` }}/></span>
          <span>{trace.duration_ms.toFixed(2)} ms</span>
        </button>)}
      </div>
    </section>}
    <div className="overview-breakdowns">
      {data.services && <section className="panel table">
        <h2>Service performance</h2>
        {data.services.length ? <table>
          <thead><tr><th>Service</th><th>Retained spans</th><th>Failed</th><th>P95</th></tr></thead>
          <tbody>{data.services.map(service => <tr key={service.name}>
            <td>{service.name}</td><td>{Number(service.spans).toLocaleString()}</td>
            <td>{(100 * Number(service.failed_spans) / Number(service.spans)).toFixed(1)}%</td>
            <td>{service.p95_ms.toFixed(2)} ms</td>
          </tr>)}</tbody>
        </table> : <p>No service spans in this window.</p>}
      </section>}
      {data.slow_operations && <section className="panel table">
        <h2>Slowest operations by P95</h2>
        {data.slow_operations.length ? <table>
          <thead><tr><th>Operation</th><th>Retained spans</th><th>P95</th></tr></thead>
          <tbody>{data.slow_operations.map(operation => <tr key={JSON.stringify([operation.service, operation.name])}>
            <td>{operation.name}<small className="operation-service">{operation.service}</small></td>
            <td>{Number(operation.spans).toLocaleString()}</td><td>{operation.p95_ms.toFixed(2)} ms</td>
          </tr>)}</tbody>
        </table> : <p>No operations in this window.</p>}
      </section>}
    </div>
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

function TraceInvestigation({ detail, selected, onSelect, onBack, enabled }: {
  detail: Detail; selected?: Span; onSelect: (span: Span) => void; onBack: () => void; enabled: boolean;
}) {
  const [result, setResult] = useState<Investigation>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function run() {
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    try {
      setResult(await analyzeTrace(detail.trace_id, controller.signal));
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Analysis unavailable.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <div>
    <TraceHeader detail={detail} onBack={onBack}/>
    {detail.truncated && <p>Showing up to 5,000 recorded steps.</p>}
    {enabled && <section className="panel">
      <button className="accent" disabled={busy} onClick={() => void run()}>{busy ? "Analyzing…" : "Analyze trace"}</button>
      {error && <p role="alert">{error}</p>}
    </section>}
    <Waterfall detail={detail} selected={selected} onSelect={onSelect} critical={result?.graph.critical_span_ids}/>
    {selected && <StepDetails key={selected.span_id} span={selected}/>}
    {result && <InvestigationPanel result={result} onSpan={id => {
      const match = detail.spans.find(span => span.span_id === id);
      if (match) onSelect(match);
    }}/>}
  </div>;
}

function Waterfall({ detail, selected, onSelect, critical }: { detail: Detail; selected?: Span; onSelect: (span: Span) => void; critical?: string[] }) {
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
  const services = [...new Set(detail.spans.map(span => span.service))];
  const serviceColors = ["#7656d6", "#238b91", "#3975ba", "#9b6a2c", "#527a48"];
  return <section className="panel waterfall">
    <div className="controls"><h2>Trace timeline</h2><label>Zoom <input type="range" min="1" max="8" value={zoom}
      onChange={event => setZoom(Number(event.target.value))}/></label></div>
    <div className="timeline-scroll">
      <div style={{width: `${zoom * 100}%`}}>
        <div className="span-row"><strong>Operation</strong><div className="ruler">{[0,.25,.5,.75,1].map(fraction =>
          <small key={fraction}>{(extent * fraction).toFixed(1)} ms</small>)}</div></div>
        {rows.filter(row => !row.hidden).map(({span,depth}) => <div className={critical?.includes(span.span_id) ? "span-row critical-span" : "span-row"} key={span.span_id}>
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
            style={{left: `${scale(relative(span.start_ns))}%`, width: `${scale(span.duration_ms)}%`, backgroundColor: span.failed ? undefined : serviceColors[services.indexOf(span.service) % serviceColors.length]}}/></div>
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
      <p>Head sampling decides at trace start using the configured ratio. Tail sampling waits for spans and can retain failed or slow traces before sampling the remainder.</p>
      <p>This estimate uses one hour of traffic, equal trace sizes, and independent slow and error rates. The controls model a policy without applying it.</p>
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
    <section className="panel"><h2>SDK configuration</h2><p>Use these variables with an OpenTelemetry SDK that supports environment-based sampling. Restart the application to apply the ratio.</p>
      <pre>{`OTEL_TRACES_SAMPLER=parentbased_traceidratio
OTEL_TRACES_SAMPLER_ARG=${head / 100}`}</pre></section>
  </>;
}
