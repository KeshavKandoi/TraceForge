"use client";

import { Activity, ArrowRight, ChevronRight, CircleHelp, Filter, GitBranch, Layers3, PanelLeft, RefreshCw, Network, Search, Settings, SlidersHorizontal, Workflow, X } from "lucide-react";
import Link from "next/link";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { notifySessionChange, sessionChangeKey } from "../session-events";
import Advisor from "./advisor";
import SourceReview from "./source-review";
import Signals from "./signals";
import { apiRequest, sessionRejectedEvent } from "../api-request";
import { liveRefresh, refreshIntervals, RefreshError } from "./live-refresh";
import SettingsForm from "./settings-form";
import Intelligence, { AnalysisRequestError, analyzeTrace, InvestigationPanel, SamplingRecommendations, type Investigation } from "./intelligence";
import IntegrationGuide from "./integration-guide";
import { useTelemetry } from "./telemetry-source";
import SpanTimeline, { TraceSummary } from "./trace-detail";
import { absoluteTime, durationLabel, operationOutcome, traceTiming, type Detail, type OperationContext, type Span } from "./trace-timing";

type Trace = OperationContext & { trace_id: string; start_ns: string; operation: string; root_service?: string | null; services: string[]; duration_ms: number; span_count: number; failed: boolean };
type EdgeMetrics = {retained_calls: string; failed_calls?: string; p95_ms?: number | null; average_ms?: number; trace_id?: string};
type Graph = { nodes: { service: string; label?: string; external?: boolean }[];
  edges: ({source: string; target: string; external?: boolean} & EdgeMetrics)[];
  remote?: ({source: string; destination: string; dependency_kind: string} & EdgeMetrics)[]; truncated: boolean };
type Overview = { summary: { traces: number; failed_traces: number; services: number; p50_ms?: number | null; p95_ms: number | null; p99_ms?: number | null }; trend?: TrendBucket[]; bucket_ms?: number; services?: { name: string; spans: string; failed_spans: string; p95_ms: number }[]; slow_operations?: { name: string; service: string; spans: string; p95_ms: number }[]; recent: Trace[]; source?: string; performance?: Metric };
type TrendBucket = { bucket_ms: number | string; traces: number | string; failed_traces: number | string; p95_ms: number };
type Metric = Record<string, number | null> & { source?: string };
const workspacePages = [
  { name: "Overview", icon: Activity }, { name: "Trace Explorer", icon: Layers3 },
  { name: "Service Map", icon: Network }, { name: "Sampling Studio", icon: SlidersHorizontal }, { name: "Integrations", icon: CircleHelp },
];

const workspaceViews: Record<string, string> = {
  "Trace Explorer": "traces", "Service Map": "services", "Sampling Studio": "sampling",
  Integrations: "integrations", Intelligence: "intelligence",
};

const emptyFilters = { service: "", duration: "", route: "", destination: "" };

type WorkspaceEntry = {
  scroll: number;
  fromExplorer?: boolean;
  list?: {
    minutes: string; search: string; query: string; serviceFilter: string; durationFilter: string;
    appliedFilters: typeof emptyFilters; routeFilter?: string; destinationFilter?: string; hidePreflight?: boolean;
    traceSort: { column: "start" | "duration"; ascending: boolean };
    cursorHistory: string[]; failures: boolean; paused: boolean;
  };
};

export default function Dashboard({ ingestionEndpoint, localPreview, multiUser, initialPage = "Overview" }: {
  ingestionEndpoint: string; localPreview: boolean; multiUser: boolean; initialPage?: string;
}) {
  const { request, demo } = useTelemetry();
  const workspacePath = demo ? "/demo" : "/workspace";
  const accountOverview = multiUser || demo;
  const pages = accountOverview ? [...workspacePages, { name: "Intelligence", icon: Activity }] : workspacePages;
  const visiblePages = demo ? pages.filter(item => item.name !== "Integrations") : pages;
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [serviceFilter, setServiceFilter] = useState("");
  const [durationFilter, setDurationFilter] = useState("");
  const [routeFilter, setRouteFilter] = useState("");
  const [destinationFilter, setDestinationFilter] = useState("");
  const [hidePreflight, setHidePreflight] = useState(false);
  const [draftHidePreflight, setDraftHidePreflight] = useState(false);
  const [appliedFilters, setAppliedFilters] = useState(emptyFilters);
  const [traceSort, setTraceSort] = useState<{ column: "start" | "duration"; ascending: boolean }>({ column: "start", ascending: false });
  const [token, setToken] = useState("");
  const [signedIn, setSignedIn] = useState(false);
  const [sessionLoading, setSessionLoading] = useState(multiUser);
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState<string | null>(null);
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const sessionEmail = useRef("");
  const verifySession = useRef<() => Promise<void>>(async () => {});
  const canView = demo || (multiUser ? signedIn : localPreview || Boolean(token));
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
    let checking: Promise<void> | undefined;
    async function checkSession() {
      try {
        const response = await apiRequest("auth/session", { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 401) {
          setSignedIn(false);
          signInAgain();
          return;
        }
        if (!response.ok) throw new Error();
        const account = await response.json();
        if (typeof account.email !== "string") throw new Error();
        if (controller.signal.aborted) return;
        if (sessionEmail.current && sessionEmail.current !== account.email) {
          setSignedIn(false);
          location.reload();
          return;
        }
        sessionEmail.current = account.email;
        setEmail(account.email);
        setUsername(account.username ?? null);
        setSignedIn(true);
        setAuthError("");
      } catch {
        if (!controller.signal.aborted) setAuthError("Your session could not be checked. Try again.");
      } finally {
        if (!controller.signal.aborted) setSessionLoading(false);
      }
    }
    verifySession.current = () => checking ??= checkSession().finally(() => { checking = undefined; });
    function recheck() {
      if (document.visibilityState === "visible") void verifySession.current();
    }
    function checkRejectedSession() {
      void verifySession.current();
    }
    function sessionChanged(event: StorageEvent) {
      if (event.key === sessionChangeKey) {
        // Supersede any verification that started before the cookie changed.
        location.reload();
      }
    }
    void verifySession.current();
    window.addEventListener("storage", sessionChanged);
    window.addEventListener(sessionRejectedEvent, checkRejectedSession);
    document.addEventListener("visibilitychange", recheck);
    window.addEventListener("online", recheck);
    return () => {
      controller.abort();
      window.removeEventListener("storage", sessionChanged);
      window.removeEventListener(sessionRejectedEvent, checkRejectedSession);
      document.removeEventListener("visibilitychange", recheck);
      window.removeEventListener("online", recheck);
    };
  }, [multiUser]);

  async function signOut() {
    setAuthBusy(true);
    setAuthError("");
    try {
      const response = await apiRequest("auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }, 30_000);
      if (!response.ok) throw new Error();
      notifySessionChange();
      location.replace("/login");
    } catch {
      setAuthError("Could not sign out. Try again.");
    } finally {
      setAuthBusy(false);
    }
  }

  const [scrollTarget, setScrollTarget] = useState<number>();
  useEffect(() => {
    function restore() {
      const params = new URLSearchParams(location.search);
      const id = params.get("trace") ?? "";
      const validTrace = /^[0-9a-f]{32}$/.test(id) ? id : "";
      const view = Object.keys(workspaceViews).find(name => workspaceViews[name] === params.get("view"));
      const entry: WorkspaceEntry | undefined = history.state?.traceforgeWorkspace;
      setPage(validTrace ? "Trace Explorer" : (view === "Intelligence" && !accountOverview || view === "Integrations" && demo) ? "Overview" : view ?? (location.pathname === "/workspace/settings" ? "Settings" : "Overview"));
      setTraceId(validTrace);
      setDetail(previous => previous?.trace_id === validTrace ? previous : undefined);
      setSelected(undefined);
      setPalette(false);
      const list = entry?.list;
      if (list) {
        setMinutes(list.minutes);
        setSearch(list.search);
        setQuery(list.query);
        setServiceFilter(list.serviceFilter);
        setDurationFilter(list.durationFilter);
        setRouteFilter(list.routeFilter ?? "");
        setDestinationFilter(list.destinationFilter ?? "");
        setHidePreflight(list.hidePreflight ?? false);
        setDraftHidePreflight(list.hidePreflight ?? false);
        setAppliedFilters({ ...emptyFilters, ...list.appliedFilters });
        setTraceSort(list.traceSort);
        setCursorHistory(list.cursorHistory);
        setFailures(list.failures);
        setPaused(list.paused);
      }
      setScrollTarget(entry?.scroll ?? 0);
    }
    const previousRestoration = history.scrollRestoration;
    history.scrollRestoration = "manual";
    restore();
    window.addEventListener("popstate", restore);
    function keyboard(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPalette(value => !value);
      }
      if (event.key === "Escape") setPalette(false);
    }
    window.addEventListener("keydown", keyboard);
    return () => {
      history.scrollRestoration = previousRestoration;
      window.removeEventListener("popstate", restore);
      window.removeEventListener("keydown", keyboard);
    };
  }, [initialPage, accountOverview, demo]);

  useEffect(() => {
    if (scrollTarget === undefined || loading || sessionLoading) return;
    function restoreScroll() {
      window.scrollTo(0, scrollTarget ?? 0);
      if (Math.abs(window.scrollY - (scrollTarget ?? 0)) <= 1) setScrollTarget(undefined);
    }
    const observer = new ResizeObserver(restoreScroll);
    observer.observe(document.body);
    const frame = requestAnimationFrame(restoreScroll);
    const timeout = setTimeout(() => setScrollTarget(undefined), 3000);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      clearTimeout(timeout);
    };
  }, [scrollTarget, loading, sessionLoading]);

  const [paused, setPaused] = useState(false);
  const [updated, setUpdated] = useState<number>();
  const [refreshError, setRefreshError] = useState("");
  const loadedPath = useRef("");
  const requestConfig = useRef<{path: string; revision: number; token: string}>(null);
  useEffect(() => {
    if (!demo && !history.state?.traceforgeWorkspace?.list) {
      const preference = localStorage.getItem("traceforge-live-paused");
      setPaused(preference === null ? process.env.NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND === "tinybird" : preference === "1");
    }
  }, [demo]);
  useEffect(() => {
    if (!canView || !refreshIntervals[page] || page === "Integrations") return;
    let path = `traces?minutes=${minutes}&operation=${encodeURIComponent(query)}`;
    if (appliedFilters.service) path += `&service=${encodeURIComponent(appliedFilters.service)}`;
    if (appliedFilters.route) path += `&route=${encodeURIComponent(appliedFilters.route)}`;
    if (appliedFilters.destination) path += `&destination=${encodeURIComponent(appliedFilters.destination)}`;
    if (hidePreflight) path += "&hide_preflight=true";
    if (appliedFilters.duration) path += `&minimum_ms=${encodeURIComponent(appliedFilters.duration)}`;
    if (failures) path += "&error=true";
    if (cursor) path += `&cursor=${encodeURIComponent(cursor)}`;
    if (page === "Overview") path = `${accountOverview ? "overview" : "metrics"}?minutes=${minutes}`;
    if (page === "Service Map") path = `services/graph?minutes=${minutes}`;
    if (page === "Trace Explorer" && traceId) path = `traces/${traceId}`;
    const initial = loadedPath.current !== path;
    const prior = requestConfig.current;
    requestConfig.current = {path, revision, token};
    if (paused && !initial && prior?.path === path && prior.revision === revision && prior.token === token) return;
    if (initial) {
      setLoading(true);
      setError("");
      setUpdated(undefined);
      setWriterUnavailable(false);
    }
    setRefreshError("");
    let checkStorage = initial;
    return liveRefresh(demo || paused || Boolean(cursor && page === "Trace Explorer" && !traceId) ? 0 :
      process.env.NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND === "tinybird" ? 1800000 : refreshIntervals[page], async signal => {
      try {
        const options = { headers: token ? { authorization: `Bearer ${token}` } : undefined, signal, cache: "no-store" as const };
        const response = await request(path, options);
        if (response.status === 401 && multiUser && !signal.aborted) {
          throw new Error("Workspace access could not be verified.");
        }
        if (!response.ok) {
          const result = await response.json().catch(() => null);
          throw new RefreshError(response, typeof result?.detail === "string" ? result.detail : "Request failed");
        }
        const result = await response.json();
        if (signal.aborted) return;
        loadedPath.current = path;
        if (page === "Overview" && accountOverview) setOverview(result);
        else if (page === "Overview") setMetrics(result);
        else if (page === "Service Map") setGraph(result);
        else if (traceId) {
          const trace: Detail = result;
          setDetail(trace);
          setSelected(previous => trace.spans.find(span => span.span_id === previous?.span_id) ?? previous);
        } else {
          const unique = [...new Map<string, Trace>(result.items.map((trace: Trace) => [trace.trace_id, trace])).values()];
          setRows(unique);
          setNext(result.next_cursor ?? "");
          if (unique.length) setWriterUnavailable(false);
          else if (!demo && checkStorage && !cursor && !query && !failures && !Object.values(appliedFilters).some(Boolean) && !hidePreflight) {
            checkStorage = false;
            void apiRequest("ingestion/status", { signal }, 5_000)
              .then(reply => reply.ok ? reply.json() : null)
              .then(status => { if (!signal.aborted) setWriterUnavailable(status?.writerUnavailable === true); })
              .catch(() => {});
          }
        }
        if (!signal.aborted) {
          setUpdated(Date.now());
          setError("");
          setRefreshError("");
        }
      } catch (reason) {
        if (!signal.aborted) {
          const message = reason instanceof RefreshError
            ? reason.status === 429 ? "Rate limited" : reason.status >= 500 ? "Telemetry temporarily unavailable" : "Refresh failed"
            : "Connection unavailable";
          setRefreshError(message);
          if (loadedPath.current !== path) setError(reason instanceof Error ? reason.message : message);
        }
        throw reason;
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    });
  }, [canView, multiUser, accountOverview, demo, request, token, page, minutes, query, revision, traceId, cursor, failures, appliedFilters, hidePreflight, paused]);

  function navigate(name: string, id = "") {
    if (demo && (name === "Settings" || name === "Integrations")) return;
    setPalette(false);
    if (page === name && traceId === id) return;
    const list = {
      minutes, search, query, serviceFilter, durationFilter, routeFilter, destinationFilter, hidePreflight,
      appliedFilters, traceSort, cursorHistory, failures, paused,
    };
    const leaving: WorkspaceEntry = {...history.state?.traceforgeWorkspace, scroll: window.scrollY, list};
    history.replaceState({...history.state, traceforgeWorkspace: leaving}, "");
    const entering: WorkspaceEntry = {scroll: 0, fromExplorer: Boolean(id && page === "Trace Explorer" && !traceId)};
    const view = workspaceViews[name];
    const url = id ? `${workspacePath}?trace=${id}` : name === "Settings" ? "/workspace/settings" :
      view ? `${workspacePath}?view=${view}` : workspacePath;
    history.pushState({traceforgeWorkspace: entering}, "", url);
    setPage(name);
    setTraceId(id);
    setDetail(undefined);
    setSelected(undefined);
    setScrollTarget(0);
  }

  function openTrace(id: string) {
    navigate("Trace Explorer", id);
  }

  function allTraces() {
    if (history.state?.traceforgeWorkspace?.fromExplorer) history.back();
    else navigate("Trace Explorer");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    setPalette(false);
    if (/^[0-9a-f]{32}$/.test(search.trim())) openTrace(search.trim());
    else { navigate("Trace Explorer"); setQuery(search.trim()); setCursorHistory([""]); }
  }

  function applyFilters(event: FormEvent) {
    event.preventDefault();
    setAppliedFilters({ service: serviceFilter.trim(), duration: durationFilter, route: routeFilter.trim(), destination: destinationFilter.trim() });
    setHidePreflight(draftHidePreflight);
    setCursorHistory([""]);
  }

  function resetFilters() {
    setSearch(""); setQuery(""); setServiceFilter(""); setDurationFilter(""); setRouteFilter("");
    setDestinationFilter(""); setHidePreflight(false); setDraftHidePreflight(false);
    setAppliedFilters(emptyFilters); setFailures(false); setCursorHistory([""]);
  }

  function clearFilter(key: keyof typeof emptyFilters, clearDraft: (value: string) => void) {
    setAppliedFilters(previous => ({ ...previous, [key]: "" }));
    clearDraft("");
    setCursorHistory([""]);
  }

  const activeFilters = [
    { label: query && `Search: ${query}`, clear: () => { setSearch(""); setQuery(""); setCursorHistory([""]); } },
    { label: appliedFilters.service && `Service: ${appliedFilters.service}`, clear: () => clearFilter("service", setServiceFilter) },
    { label: appliedFilters.route && `Route: ${appliedFilters.route}`, clear: () => clearFilter("route", setRouteFilter) },
    { label: appliedFilters.destination && `Destination: ${appliedFilters.destination}`, clear: () => clearFilter("destination", setDestinationFilter) },
    { label: appliedFilters.duration && `At least ${appliedFilters.duration} ms`, clear: () => clearFilter("duration", setDurationFilter) },
    { label: hidePreflight && "Preflight and unclassified OPTIONS hidden", clear: () => {
      setHidePreflight(false); setDraftHidePreflight(false); setCursorHistory([""]);
    } },
    { label: failures && "Errors only", clear: () => { setFailures(false); setCursorHistory([""]); } },
  ].filter(item => item.label);

  const sortedRows = traceSort.column === "start" ? (traceSort.ascending ? [...rows].reverse() : rows) :
    [...rows].sort((a, b) => (a.duration_ms - b.duration_ms) * (traceSort.ascending ? 1 : -1));

  return <div className="shell" data-collapsed={sidebarCollapsed}>
    <aside>
      <Link className="brand" href="/"><Workflow size={22}/><strong>TraceForge</strong></Link>
      <div className="workspace"><GitBranch size={16}/> {demo ? "Demo workspace" : localPreview ? "Local preview" : "Workspace"}</div>
      <nav aria-label="Workspace">
        {visiblePages.map(({ name, icon: Icon }) => <button key={name} aria-current={name === page ? "page" : undefined}
          aria-label={name} title={name} onClick={() => navigate(name)}><Icon size={17}/><span>{name}</span></button>)}
      {multiUser && signedIn && <Link className="settings-link" href="/workspace/settings" onClick={event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        navigate("Settings");
      }} aria-current={page === "Settings" ? "page" : undefined}><Settings size={17}/><span>Settings</span></Link>}
      </nav>
      {!signedIn && <Link className="workspace-home" href="/">Back to homepage</Link>}
    </aside>
    <main>
      <header><button type="button" className="sidebar-toggle" onClick={() => setSidebarCollapsed(value => !value)}
        aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!sidebarCollapsed}><PanelLeft size={17}/></button><span>Workspace <ChevronRight size={13}/> <strong>{page}</strong></span>
        <button onClick={() => setPalette(!palette)}><Search size={15}/> Search <kbd>⌘ K</kbd></button>
        {token && <button onClick={() => { setToken(""); setDraft(""); }}>Lock</button>}
      </header>
      <section className="content">
        {demo && <div className="demo-banner">
          <div><strong>Demo workspace</strong>
            <p>Explore synthetic traces, service dependencies and prerecorded AI investigations. No setup required.</p></div>
          <small>Read-only · Model results computed offline</small>
        </div>}
        <div className="title"><div><h1>{page}</h1><p>{page === "Overview" ? (demo ? "Trace activity from the checkout and notification examples." : multiUser ? "Trace activity in your workspace." : "See every dependency. Understand every delay.") :
          page === "Trace Explorer" ? "Search and inspect retained OpenTelemetry spans." :
          page === "Service Map" ? "Instrumented services and observed remote calls in retained traces." :
          page === "Sampling Studio" ? "Estimate trace retention and prepare SDK configuration." :
          page === "Intelligence" ? "Investigate anomalies and incidents in retained traces." :
          page === "Settings" ? "Manage your account and password." : "Install instrumentation and check trace delivery."}</p></div>
          {canView && !["Integrations", "Sampling Studio", "Settings", "Intelligence"].includes(page) && <div className="controls"><select aria-label="Time range" value={minutes}
            onChange={event => { setMinutes(event.target.value); setCursorHistory([""]); }}>
            <option value="15">Last 15 minutes</option><option value="60">Last hour</option>
            <option value="360">Last 6 hours</option><option value="1440">Last 24 hours</option>
          </select><button type="button" title="Refresh now" aria-label="Refresh now" onClick={() => setRevision(value => value + 1)}><RefreshCw size={16}/></button>
            {!demo && <><button type="button" className="live-toggle" aria-pressed={!paused} onClick={() => {
              localStorage.setItem("traceforge-live-paused", paused ? "0" : "1");
              setPaused(!paused);
            }}>{paused ? "Resume live" : "Pause live"}</button>
            <small role="status" className={updated && !paused && !refreshError && !(cursor && !traceId && page === "Trace Explorer") ? "live-active" : ""}>
              {refreshError || (paused ? "Paused" : cursor && !traceId && page === "Trace Explorer" ? "Live on first page" : updated ? "Live" : "Connecting")}
              {updated && ` · ${new Date(updated).toLocaleTimeString()}`}
            </small></>}</div>}
          {page === "Settings" && signedIn && <button disabled={authBusy} onClick={() => void signOut()}>Sign out</button>}
        </div>
        {palette && <form className="panel search" onSubmit={submit}>
          <input autoFocus aria-label="Search traces" placeholder="Search traces" value={search} onChange={event => setSearch(event.target.value)}/>
          <button>Search traces</button>
          {visiblePages.map(({name}) => <button key={name} type="button" onClick={() => navigate(name)}>{name}</button>)}
        </form>}
        {authError && <div role="alert">{authError}{" "}
          {multiUser && <button type="button" onClick={() => {
            if (!signedIn) setSessionLoading(true);
            void verifySession.current();
          }}>Retry session check</button>}
        </div>}
        {sessionLoading ? <p role="status">Checking your session…</p> : multiUser && !signedIn ?
          <Link href="/login">Sign in to your workspace</Link> : page === "Settings" ?
          <SettingsForm email={email} username={username}/> : page === "Intelligence" ? <Intelligence onTrace={openTrace}/> : page === "Sampling Studio" ? <><SamplingLab token={token}/>{accountOverview && <SamplingRecommendations/>}</> : page === "Integrations" ? <IntegrationGuide key={token} endpoint={ingestionEndpoint} token={token} authenticated={signedIn || Boolean(token)} onUnlock={() => navigate("Overview")} onTrace={openTrace}/> : !canView ? <form className="panel login" onSubmit={event => { event.preventDefault(); setToken(draft); setDraft(""); }}>
          <div className="login-icon"><Workflow size={24}/></div>
          <h2>Unlock your workspace</h2><p>Enter the access token configured for this TraceForge instance.</p>
          <label htmlFor="token">Workspace token</label><input id="token" type="password" required value={draft} onChange={event => setDraft(event.target.value)}/>
          <button className="accent">Unlock workspace</button>
        </form> : loading ? <div className="panel skeleton" role="status">Loading telemetry…</div> :
          error ? <div className="panel" role="alert"><p>{error}</p><button onClick={() => setRevision(value => value + 1)}>Retry</button></div> :
          page === "Overview" && accountOverview ? overview && <WorkspaceOverview data={overview} onTrace={openTrace}
            onConnect={() => navigate("Integrations")} onExplore={() => navigate("Trace Explorer")}/> : page === "Overview" ? <div className="metrics">
            {Object.entries({requests:"Requests",errors:"Server errors",throughput:"Requests / sec",average_seconds:"Average latency",
              p50_seconds:"P50 latency",p95_seconds:"P95 latency",p99_seconds:"P99 latency",collector_up:"Collector scrape"}).filter(([key]) => key !== "collector_up" || !metrics.source).map(([key,label]) => {
              const value = metrics[key];
              const display = value == null ? "—" : key === "collector_up" ? (value ? "Up" : "Down") :
                key.endsWith("_seconds") ? `${(value * 1000).toFixed(1)} ms` : value.toLocaleString(undefined, {maximumFractionDigits: 1});
              return <article className="panel metric" key={key}><Activity size={18} aria-hidden="true"/><span>{label}</span><strong>{display}</strong><small>{metrics.source ? "Retained server spans" : "Prometheus"}</small></article>;
            })}
          </div> : page === "Service Map" ? <ServiceDependencies key={minutes} graph={graph} onTrace={openTrace}/> : traceId ? detail?.trace_id === traceId && <TraceInvestigation key={detail.trace_id} detail={detail} selected={selected}
            token={token} onSelect={setSelected} onBack={allTraces} enabled={accountOverview}/> : <>
            {!demo && <Signals key={token} token={token} onTrace={openTrace}/>}
            <div className="trace-toolbar">
              <form className="trace-search" onSubmit={submit}>
                <input aria-label="Search by operation, route, destination or trace ID" placeholder="Search traces"
                  value={search} onChange={event => setSearch(event.target.value)}/>
                <button type="submit"><Search size={15} aria-hidden="true"/> Search</button>
              </form>
              <button type="button" className="trace-filter-toggle" aria-expanded={filtersOpen} aria-controls="trace-filter-fields"
                onClick={() => setFiltersOpen(open => !open)}><Filter size={15} aria-hidden="true"/> Filters</button>
              <label className="checkbox-field trace-errors"><input type="checkbox" checked={failures}
                onChange={event => { setFailures(event.target.checked); setCursorHistory([""]); }}/> Errors only</label>
              <label className="trace-sort">Sort by<select aria-label="Sort by"
                value={`${traceSort.column}:${traceSort.ascending}`} onChange={event => {
                  const [column, ascending] = event.target.value.split(":");
                  setTraceSort({ column: column === "duration" ? "duration" : "start", ascending: ascending === "true" });
                }}>
                <option value="start:false">Newest first</option><option value="start:true">Oldest first</option>
                <option value="duration:false">Slowest first</option><option value="duration:true">Fastest first</option>
              </select></label>
              <form hidden={!filtersOpen} id="trace-filter-fields" onSubmit={applyFilters} className="trace-filter-fields">
                  <label className="field-stack">Service name<input aria-label="Filter by exact service name" maxLength={128} value={serviceFilter} onChange={event => setServiceFilter(event.target.value)}/></label>
                  <label className="field-stack">Route template<input aria-label="Filter by exact route" maxLength={192} value={routeFilter} onChange={event => setRouteFilter(event.target.value)}/></label>
                  <label className="field-stack">Destination host<input aria-label="Filter by exact destination host" maxLength={253} value={destinationFilter} onChange={event => setDestinationFilter(event.target.value)}/></label>
                  <label className="field-stack">Minimum duration (ms)<input aria-label="Minimum duration in milliseconds" type="number" min="0" max="31536000000" step="any" value={durationFilter} onChange={event => setDurationFilter(event.target.value)}/></label>
                  <label className="checkbox-field trace-filter-wide"><input type="checkbox" checked={draftHidePreflight}
                    onChange={event => setDraftHidePreflight(event.target.checked)}/> Hide preflight and unclassified OPTIONS</label>
                  <div className="controls trace-filter-wide">
                    <button type="submit" className="accent">Apply filters</button>
                    <button type="button" onClick={resetFilters}>Clear filters</button>
                  </div>
              </form>
              {!!activeFilters.length && <ul className="active-trace-filters" aria-label="Active filters">
                {activeFilters.map(({label, clear}) => <li key={String(label)}>
                  <button type="button" onClick={clear} aria-label={`Remove filter: ${label}`}><span>{label}</span><X size={14} aria-hidden="true"/></button>
                </li>)}
              </ul>}
            </div>
            <div className="panel table">
              <table className="trace-results"><thead><tr><th>Operation</th><th>Root service</th><th>Services</th>
                <th aria-sort={traceSort.column === "start" ? (traceSort.ascending ? "ascending" : "descending") : "none"}>Start</th>
                <th className="trace-number" aria-sort={traceSort.column === "duration" ? (traceSort.ascending ? "ascending" : "descending") : "none"}>Duration</th>
                <th className="trace-number">Spans</th><th>Status</th></tr></thead>
                <tbody>{sortedRows.map(row => <tr key={row.trace_id} onClick={event => {
                  if ((event.target as Element).closest("button, details")) return;
                  openTrace(row.trace_id);
                }}><td><button onClick={() => openTrace(row.trace_id)}>{row.operation}</button>
                  {row.operation_category && <small className="operation-service">{row.operation_category}</small>}
                  {(row.http_method || row.route || row.destination) && <small className="operation-service">
                    {[row.http_method, row.route, row.destination].filter(Boolean).join(" · ")}
                  </small>}
                  {row.operation_source === "explicit" && <small className="operation-service">Application operation</small>}</td><td>{row.root_service || "—"}</td><td><details className="trace-services"><summary>{row.services.length} {row.services.length === 1 ? "service" : "services"}</summary><ul>{row.services.map(service => <li key={service}>{service}</li>)}</ul></details></td>
                  <td><TraceTime nanos={row.start_ns}/></td><td className="trace-number">{durationLabel(BigInt(Math.round(row.duration_ms * 1e6)))}</td>
                  <td className="trace-number">{row.span_count}</td><td><span className={`trace-status ${row.failed || row.operation_outcome === "failed" ? "is-failed" : ""}`}>{operationOutcome(row.operation_outcome, row.failed, row.http_status)}</span>{row.http_status && <small className="operation-service">HTTP {row.http_status}</small>}</td></tr>)}</tbody></table>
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
  return <time dateTime={started.toISOString()} title={absoluteTime(BigInt(nanos), false)}>{relative}</time>;
}

function DependencyDiagram({graph, selected, onSelect}: {graph: Graph; selected?: string; onSelect: (service: string) => void}) {
  const [zoom, setZoom] = useState(100);
  const [full, setFull] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const positions = new Map<string, {x: number; y: number}>();
  const incoming = new Map(graph.nodes.map(({service}) => [service, 0]));
  const outgoing = new Map<string, string[]>();
  const levels = new Map<string, number>();
  for (const {source, target} of graph.edges) {
    if (!incoming.has(source) || !incoming.has(target) || source === target) continue;
    incoming.set(target, (incoming.get(target) ?? 0) + 1);
    const targets = outgoing.get(source) ?? [];
    targets.push(target);
    outgoing.set(source, targets);
  }
  const pending = [...incoming].filter(([, count]) => count === 0).map(([service]) => service);
  for (let index = 0; index < pending.length; index++) {
    const source = pending[index];
    for (const target of outgoing.get(source) ?? []) {
      levels.set(target, Math.max(levels.get(target) ?? 0, (levels.get(source) ?? 0) + 1));
      const remaining = (incoming.get(target) ?? 1) - 1;
      incoming.set(target, remaining);
      if (remaining === 0) pending.push(target);
    }
  }
  const rowsByLevel = new Map<number, number>();
  for (const {service} of graph.nodes) {
    const level = levels.get(service) ?? 0;
    const row = rowsByLevel.get(level) ?? 0;
    positions.set(service, {x: level * 240 + 32, y: row * 98 + 30});
    rowsByLevel.set(level, row + 1);
  }
  const width = (Math.max(0, ...rowsByLevel.keys()) + 1) * 240;
  const height = Math.max(1, ...rowsByLevel.values()) * 98;
  return <div className={full ? "dependency-diagram expanded-timeline panel" : "dependency-diagram"}
    onKeyDown={event => { if (event.key === "Escape") setFull(false); }}>
    <div className="controls">
      <button onClick={() => setZoom(value => Math.max(40, value - 20))}>Zoom out</button>
      <button onClick={() => setZoom(value => Math.min(200, value + 20))}>Zoom in</button>
      <button onClick={() => { setZoom(Math.max(40, Math.min(100, Math.floor((viewport.current?.clientWidth ?? width) * 100 / width)))); viewport.current?.scrollTo(0, 0); }}>Fit graph</button>
      <button aria-pressed={full} onClick={() => setFull(value => !value)}>{full ? "Exit fullscreen" : "Fullscreen"}</button>
    </div>
    <div ref={viewport} className="dependency-viewport" tabIndex={0} aria-label="Scrollable service graph">
      <svg width={width * zoom / 100} height={height * zoom / 100} viewBox={`0 0 ${width} ${height}`} aria-label="Observed service connections">
        <defs><marker id="dependency-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0 L10 5 L0 10 Z" fill="context-stroke"/>
        </marker></defs>
        {graph.edges.map(edge => {
          const from = positions.get(edge.source), to = positions.get(edge.target);
          if (!from || !to) return null;
          const right = to.x > from.x;
          const x1 = from.x + (right ? 180 : 0), x2 = to.x + (right ? 0 : 180);
          const y1 = from.y + 19, y2 = to.y + 19;
          const bend = Math.max(24, Math.abs(x2-x1)/2);
          const direction = right ? 1 : -1;
          return <path key={JSON.stringify([edge.source, edge.target])} className={Number(edge.failed_calls) > 0 ? "dependency-failed" : ""}
            markerEnd="url(#dependency-arrow)" d={`M${x1},${y1} C${x1+bend*direction},${y1} ${x2-bend*direction},${y2} ${x2},${y2}`}>
            <title>{edge.source} → {edge.target} · {edge.retained_calls} retained calls</title>
          </path>;
        })}
        {graph.nodes.map(({service, label, external}) => {
          const {x,y} = positions.get(service)!;
          return <foreignObject key={service} x={x} y={y} width={180} height={38}>
            <button className={external ? "remote-node" : undefined} aria-pressed={selected === service} title={label ?? service} onClick={() => onSelect(service)}>{label ?? service}</button>
          </foreignObject>;
        })}
      </svg>
    </div>
  </div>;
}

function ServiceDependencies({ graph, onTrace }: { graph?: Graph; onTrace: (id: string) => void }) {
  const [selected, setSelected] = useState("");
  const [filter, setFilter] = useState("all");
  const remoteNames = { http: "External HTTP API", database: "Database", cache: "Cache", remote: "Remote destination" };
  const remoteNodes = new Map<string, {service: string; label: string; external: boolean}>();
  const remoteEdges = (graph?.remote ?? []).map(edge => {
    const target = JSON.stringify([edge.dependency_kind, edge.destination]);
    remoteNodes.set(target, { service: target, label: edge.destination, external: true });
    return { ...edge, target, external: true };
  });
  const visibleEdges = [...(filter === "external" ? [] : graph?.edges ?? []), ...(filter === "internal" ? [] : remoteEdges)];
  const linked = new Set(visibleEdges.flatMap(edge => [edge.source, edge.target]));
  const nodes = [...(graph?.nodes ?? []), ...remoteNodes.values()]
    .filter(node => filter === "all" || linked.has(node.service) || (filter === "internal" && !node.external));
  const service = nodes.find(node => node.service === selected)?.service ?? nodes[0]?.service;
  const edges = visibleEdges.filter(edge => edge.source === service || edge.target === service);
  const label = (id: string) => remoteNodes.get(id)?.label ?? id;
  return <section className="panel dependencies">
    <h2>Observed dependencies</h2>
    <div className="controls">
      <label className="field-stack">Show dependencies<select aria-label="Show dependencies" value={filter} onChange={event => setFilter(event.target.value)}>
        <option value="all">All dependencies</option><option value="internal">Instrumented services</option>
        <option value="external">External dependencies</option>
      </select></label>
      {!!service && <label className="field-stack">Select service or dependency<select aria-label="Select service or dependency" value={service} onChange={event => setSelected(event.target.value)}>
        {nodes.map(node => <option key={node.service} value={node.service}>{node.label ?? node.service}</option>)}
      </select></label>}
    </div>
    <p>Solid nodes are instrumented services. Dashed nodes show calls observed from the client side. Metrics describe retained spans.</p>
    {graph && !!nodes.length && <DependencyDiagram graph={{...graph, nodes, edges: visibleEdges}} selected={service} onSelect={setSelected}/>}
    {edges.length ? <div className="table" tabIndex={0} role="region" aria-label="Retained dependency calls">
      <table><thead><tr><th>Source</th><th>Destination</th><th>Type</th><th>Calls</th><th>Average</th><th>P95</th><th>Errors</th><th>Trace</th></tr></thead>
      <tbody>{edges.map(edge => <tr key={JSON.stringify([edge.source, edge.target])}>
        <td>{label(edge.source)}</td><td>{label(edge.target)}</td>
        <td>{"dependency_kind" in edge ? remoteNames[edge.dependency_kind as keyof typeof remoteNames] : "Instrumented"}</td>
        <td>{Number(edge.retained_calls).toLocaleString()}</td><td>{edge.average_ms != null ? `${edge.average_ms.toFixed(2)} ms` : "—"}</td>
        <td>{edge.p95_ms != null ? `${edge.p95_ms.toFixed(2)} ms` : "Fewer than 20 calls"}</td>
        <td>{Number(edge.failed_calls ?? 0)} ({(100 * Number(edge.failed_calls ?? 0) / Number(edge.retained_calls)).toFixed(1)}%)</td>
        <td>{edge.trace_id && <button onClick={() => onTrace(edge.trace_id!)}>Open recent trace</button>}</td>
      </tr>)}</tbody></table>
    </div> : <p>{graph ? "No matching dependencies were observed in the selected window." : "Loading the service map…"}</p>}
    {graph?.truncated && <p>The service map is capped at 500 entries per dependency type.</p>}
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

function TraceInvestigation({ detail, token, selected, onSelect, onBack, enabled }: {
  detail: Detail; token: string; selected?: Span; onSelect: (span: Span | undefined) => void; onBack: () => void; enabled: boolean;
}) {
  const { request, demo } = useTelemetry();
  const [result, setResult] = useState<Investigation>();
  const [utc, setUtc] = useState(true);
  const timing = useMemo(() => traceTiming(detail.spans, detail.truncated), [detail]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function run() {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    const pollingEnded = "Automatic updates ended while the model was still preparing. Retry analysis to check again.";
    try {
      let current = await analyzeTrace(detail.trace_id, controller.signal, request, demo);
      if (controller.signal.aborted) return;
      setResult(current);
      setBusy(false);
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]);
      for (let attempt = 0; current.model?.state === "preparing" && attempt < 8; attempt++) {
        await new Promise<void>((resolve, reject) => {
          function abort() { clearTimeout(timer); reject(signal.reason); }
          const timer = setTimeout(() => {
            signal.removeEventListener("abort", abort);
            resolve();
          }, Math.min(8000, 1000 * 2 ** attempt));
          if (signal.aborted) abort();
          else signal.addEventListener("abort", abort, {once: true});
        });
        try {
          current = await analyzeTrace(detail.trace_id, signal, request, demo);
          if (!signal.aborted) setResult(current);
        } catch (reason) {
          if (!(reason instanceof AnalysisRequestError) || reason.status !== 429) throw reason;
        }
      }
      if (current.model?.state === "preparing" && !controller.signal.aborted) {
        setError(pollingEnded);
      }
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(reason instanceof Error && reason.name === "TimeoutError"
          ? pollingEnded
          : reason instanceof Error ? reason.message : "Analysis unavailable.");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <div>
    <TraceSummary detail={detail} timing={timing} utc={utc} setUtc={setUtc} onBack={onBack}
      anomaly={result ? (result.anomaly_score === null ? (result.model?.state === "preparing" ? "Preparing model" : "Model score unavailable") : result.anomaly_score < 0 ? "Flagged by Isolation Forest" : "No model anomaly") : undefined}/>
    {detail.truncated && <p>Showing up to 5,000 recorded steps.</p>}
    {enabled && <section className="panel">
      <button className="accent" disabled={busy} onClick={() => void run()}>{busy ? (demo ? "Loading investigation…" : "Analyzing…") : demo ? "View trace investigation" : error || result?.partial_reasons?.length || result?.model?.state === "training_failed" ? "Retry analysis" : "Analyze trace"}</button>
      {error && <p role="alert">{error}</p>}
    </section>}
    {!demo && <Signals key={detail.trace_id + token} token={token} detail={detail} trace={detail.trace_id} onTrace={(_, span) => {
      const recorded = timing.byId.get(span);
      if (recorded) onSelect(recorded);
      else setError("The referenced span is absent from the retained trace.");
    }}/>}
    {!demo && enabled && <Advisor trace={detail.trace_id} ids={Array.from(new Set(detail.evidence?.flatMap(row => row.checks?.map(check => check.rule) ?? [])))}/>}
    {!demo && <SourceReview key={token} token={token}
      frames={Array.from(new Set(detail.evidence?.flatMap(item => Object.values(item.errors).flatMap(error => error.frames)))).filter(frame => /\.(?:py|[mc]?js|ts):/.test(frame)).slice(0, 8)}/>}
    {detail.evidence && <section className="panel">
      <h3>Failure hypotheses</h3>
      {!detail.evidence.length && <p>No failed spans in this sample. An exception may have been handled.</p>}
      {detail.evidence.map(candidate => <details key={candidate.span_id}>
        <summary>{timing.byId.get(candidate.span_id)?.operation} · Evidence score {candidate.score}</summary>
        <p>{candidate.support.join(" · ")}</p>
        {candidate.against.map(note => <p key={note}>{note}</p>)}
        {candidate.missing.length > 0 && <p>Missing {candidate.missing.join(", ")}</p>}
        {Object.entries(candidate.errors).map(([id, error]) => <div key={id}>
          <code>{error.kind} × {error.count} · {id}</code>
          <pre>{error.frames.join("\n")}</pre>
        </div>)}
        {candidate.checks?.map(check => <aside key={check.rule}>
          <h4>Diagnostic check · {check.rule}</h4>
          <p>{check.inspect}</p><p>{check.alternative}</p><p>{check.verify}</p>
        </aside>)}
        <p>Inspect the earliest exception and compare caller deadlines along this possible failure path.</p>
        {candidate.path.map(id => {
          const step = timing.byId.get(id);
          return step && <button key={id} onClick={() => onSelect(step)}>
            {step.service} · {step.operation} · {step.duration_ms.toFixed(2)} ms
          </button>;
        })}
      </details>)}
    </section>}
    <SpanTimeline timing={timing} traceId={detail.trace_id} selected={selected} onSelect={onSelect} onDismiss={() => onSelect(undefined)} critical={result?.graph.critical_span_ids} utc={utc}/>
    {result && <InvestigationPanel result={result} spans={timing.byId} timings={timing.timings} onSpan={id => {
      const match = detail.spans.find(span => span.span_id === id);
      if (match) onSelect(match);
    }}/>}
  </div>;
}

function SamplingLab({ token }: { token: string }) {
  const { request } = useTelemetry();
  const [strategy, setStrategy] = useState("full");
  const [volume, setVolume] = useState(10000);
  const [size, setSize] = useState(8);
  const [head, setHead] = useState(10);
  const [slow, setSlow] = useState(4);
  const [error, setError] = useState(2);
  const [baseline, setBaseline] = useState(10);
  const [wait, setWait] = useState(10);
  const [threshold, setThreshold] = useState(1000);
  const [observed, setObserved] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [loading, setLoading] = useState(false);
  const keep = 1 - (1 - slow / 100) * (1 - error / 100);
  const fraction = strategy === "full" ? 1 : strategy === "head" ? head / 100 : keep + (1 - keep) * baseline / 100;
  const count = (value: number) => Math.round(value).toLocaleString();
  const storage = (value: number) => `${(value / 1024).toFixed(2)} MiB`;
  const sampler = strategy === "head" ? `OTEL_TRACES_SAMPLER=parentbased_traceidratio\nOTEL_TRACES_SAMPLER_ARG=${head / 100}` :
    "OTEL_TRACES_SAMPLER=parentbased_always_on";
  const collector = `processors:
  tail_sampling:
    decision_wait: ${wait}s
    policies:
      - name: errors
        type: status_code
        status_code: {status_codes: [ERROR]}
      - name: slow
        type: latency
        latency: {threshold_ms: ${threshold}}
      - name: normal-traffic
        type: probabilistic
        probabilistic: {sampling_percentage: ${baseline}}`;
  async function populate() {
    setLoading(true);
    setFeedback("");
    try {
      const response = await request("overview?minutes=60", {
        headers: token ? {authorization: `Bearer ${token}`} : undefined,
      });
      if (!response.ok) throw new Error();
      const data: Overview = await response.json();
      if (!data.summary.traces) {
        setFeedback("No retained workspace traces were available in the last hour.");
        return;
      }
      setVolume(Number(data.summary.traces));
      setError(100 * Number(data.summary.failed_traces) / Number(data.summary.traces));
      setObserved(true);
      setFeedback("Loaded the last hour’s retained trace count and failure rate. Size and slow rate remain assumptions.");
    } catch {
      setFeedback("Workspace statistics are unavailable. Enter traffic estimates or try again.");
    } finally { setLoading(false); }
  }
  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); setFeedback("Configuration copied."); }
    catch { setFeedback("Select and copy the configuration manually."); }
  }
  return <section className="panel sampling-studio">
    <h2>Compare sampling strategies</h2>
    <p>Simulator only. Apply a policy in your application or Collector to change what it retains.</p>
    <div className="controls">
      <label className="field-stack">Strategy<select aria-label="Strategy" value={strategy} onChange={event => setStrategy(event.target.value)}>
        <option value="full">Full tracing</option><option value="head">Head sampling</option><option value="tail">Tail sampling</option>
      </select></label>
      <label className="field-stack">{observed ? "Retained traces per hour" : "Requests per hour"}
        <input type="number" min="0" max="100000000" value={volume} onChange={event => {
          setVolume(Math.max(0, Math.min(100000000, Number(event.target.value)))); setObserved(false);
        }}/></label>
      <button disabled={loading} onClick={() => void populate()}>Use retained workspace data</button>
    </div>
    <p>{strategy === "full" ? "Retain all eligible traces. Start here for new integrations and debugging." :
      strategy === "head" ? "Decide at trace creation. This reduces application export volume, and can miss errors that occur after the decision." :
      "Decide after spans arrive. Prioritize errors and slow traces while sampling other traffic. This requires a tail-sampling Collector and buffer capacity."}</p>
    {strategy === "head" && <label className="field-stack">Retain {head}% of new root traces
      <input aria-label="Head sampling percentage" type="range" min="0" max="100" value={head} onChange={event => setHead(Number(event.target.value))}/>
    </label>}
    {observed && <p>Retained data excludes traffic already dropped by sampling. Treat the results as estimates for this sample.</p>}
    <dl className="timing-facts">
      <div><dt>Estimated retained per hour</dt><dd>{count(volume * fraction)}</dd></div>
      <div><dt>Estimated payload per hour</dt><dd>{storage(volume * fraction * size)}</dd></div>
      <div><dt>Estimated payload reduction</dt><dd>{((1 - fraction) * 100).toFixed(1)}%</dd></div>
    </dl>
    {strategy !== "tail" && <>
      <h3>SDK configuration</h3>
      <p>Set these variables on the application process and restart or redeploy. They apply when the TraceForge Python or Node.js SDK creates its provider. If you already use OpenTelemetry or Sentry, configure sampling on that provider. Parent-based sampling honors the upstream decision.</p>
      <pre>{sampler}</pre><button onClick={() => void copy(sampler)}>Copy SDK settings</button>
    </>}
    <details><summary>Advanced settings and deployment</summary>
      <div className="sampling-controls">
        {[
          { label: "Average trace size (KiB)", min: 1, max: 1048576, value: size, set: setSize },
          ...(strategy === "tail" ? [
            { label: "Slow threshold (ms)", min: 1, max: 300000, value: threshold, set: setThreshold },
            { label: "Requests above threshold (%)", min: 0, max: 100, value: slow, set: setSlow },
            { label: "Errors (%)", min: 0, max: 100, value: error, set: setError },
            { label: "Tail decision wait (seconds)", min: 1, max: 300, value: wait, set: setWait },
            { label: "Normal tail retention (%)", min: 0, max: 100, value: baseline, set: setBaseline },
          ] : []),
        ].map(({label, min, max, value, set}) => <label key={label}>{label}<input type="number" min={min} max={max} value={value}
          onChange={event => set(Math.min(max, Math.max(min, Number(event.target.value))))}/></label>)}
      </div>
      <p>Lite applies its own ingest sampling ratio. Set TRACEFORGE_SAMPLING_RATIO=1 on the Lite backend for full Lite retention. Standard mode forwards to a Collector, whose configured processors can further sample traces.</p>
      {strategy === "tail" && <>
        <p>Send full eligible telemetry to a Collector distribution with tail_sampling. Route all spans of each trace to the same Collector instance. Add tail_sampling before batch in the traces pipeline and configure its TraceForge exporter. Size its buffer for peak load and keep a separate downstream sampler off if you want these decisions preserved.</p>
        <pre>{collector}</pre><button onClick={() => void copy(collector)}>Copy Collector processor example</button>
        <p>At this rate, the decision window holds about {count(volume / 3600 * wait)} traces. Estimates assume equal sizes and independent slow and failure rates.</p>
        <a href="https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor">Collector tail-sampling setup</a>
      </>}
    </details>
    <p role="status">{feedback}</p>
  </section>;
}
