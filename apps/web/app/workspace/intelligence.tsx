"use client";

import { apiRequest } from "../api-request";

import { useTelemetry } from "./telemetry-source";
import { useEffect, useState } from "react";
import { ms, type Span, type SpanTiming } from "./trace-timing";

type Operation = { service: string; operation: string; operation_id?: string; route?: string; destination?: string };
type OperationCount = Operation & { count: number };
type Resolution = { cause: string; action: string; recovery: string; resolved_ms: number };
type LearnedSolution = {
  solution_id: string; cause: string; action: string; recovery: string; status: string;
  verification_level: string; score: number; accepted_count: number; rejected_count: number;
  patch_diff?: string | null; matched_preconditions?: string[]; framework_version?: string | null;
};
type Incident = Operation & {
  resolution?: Resolution;
  id: string; severity: string; state: string;
  first_ms: number; last_ms: number; observed_in_window?: boolean; retained_trace_count: number; traces: string[]; pattern: string;
  timeline?: { trace_id: string; start_ms: number; duration_ms: number; errors: number }[];
  representative_graph?: Investigation["graph"];
  similar?: { id: string; service: string; operation: string; resolution?: Resolution; matches: string[] }[];
  learned_solutions?: LearnedSolution[];
};
type Model = {
  state: string; version: string; samples: number; minimum_samples: number;
  additional_samples: number; trained_at: string | null; features: string[]; operation_baselines?: number;
};
type Finding = Operation & {
  trace_id: string; start_ms: number; duration_ms: number;
  method: string; actionable?: boolean; reason?: string; http_status?: number; anomaly_score: number | null; errors?: number; baseline?: {samples: number; p95: number | null} | null;
};
type Overview = {
  reliability?: { service: string; samples: number; requests_per_second: number; error_fraction: number;
    p95_ms: number; burn: number; burn_alert: boolean; shift: { state: string }; recovered_in_sample: boolean;
    affected_operations: string[]; max_services_per_failed_trace: number }[];
  generated_at: string; cache_state: "hit" | "joined" | "computed";
  model: Model; anomaly_trend: { start_ms: number; count: number }[]; investigations: { trace_id: string; description: string }[]; incidents: Incident[]; anomalies: Finding[];
  regressions: (Operation & {metric: string; historical_reference: number; elevated_buckets: number})[];
  summary: {retained_traces: number; capped: boolean; operation_frequency: OperationCount[]};
  sampling: {normal_ratio: number; observed: number; priority: number; anomalous: number; estimated_retained: number; assumptions: string; priority_operations?: OperationCount[]};
};
export type Investigation = {
  anomaly_score: number | null;
  significant_issue?: boolean;
  historical_incomplete?: boolean;
  partial_reasons?: string[];
  model?: {state?: string};
  baseline?: {samples: number; p95: number | null};
  graph: {
    duration_ms: number; critical_span_ids: string[]; exclusive_ms: Record<string, number>; limitations: string[];
    parallel_parent_count: number;
    candidate_ranking: {span_id: string; service: string; operation: string; score: number; category: string;
      evidence: string[]; investigate: string; failure_chain: string[]; limitations: string[]}[];
  };
  report: {title: string; text: string}[];
  related_incidents: Incident[];
};

export class AnalysisRequestError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

async function intelligence<T>(request: typeof apiRequest, path: string, options?: RequestInit): Promise<T> {
  const response = await request(`intelligence/${path}`, { cache: "no-store", ...options });
  const data = await response.json().catch(() => null);
  if (response.ok && data === null) throw new AnalysisRequestError(502, "Invalid analysis response. Try again.");
  if (!response.ok) throw new AnalysisRequestError(response.status, response.status === 429
    ? "Analysis is busy. Wait a moment and retry."
    : typeof data?.detail === "string" ? data.detail : "Analysis is temporarily unavailable. Retry shortly.");
  return data;
}

export function analyzeTrace(traceId: string, signal: AbortSignal, request: typeof apiRequest, demo = false) {
  if (demo) return intelligence<Investigation>(request, `traces/${traceId}/analyze`, { signal });
  return intelligence<Investigation>(request, `traces/${traceId}/analyze`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", signal,
  });
}

export function InvestigationPanel({ result, spans, timings, onSpan }: {
  result: Investigation; spans: Map<string, Span>; timings: Map<string, SpanTiming>; onSpan: (id: string) => void;
}) {
  const significant = result.significant_issue ?? ([...spans.values()].some(span => span.failed) ||
    (result.anomaly_score !== null && result.anomaly_score < 0));
  const candidates = significant ? result.graph.candidate_ranking : [];
  const supported = candidates.filter(candidate => candidate.score > 0 && candidate.evidence.length > 0);
  const unsupported = candidates.filter(candidate => candidate.score <= 0 || !candidate.evidence.length);
  return <section className="panel investigation-report">
    <h2>Trace investigation</h2>
    {!!result.partial_reasons?.length && <div role="status">
      <strong>Partial analysis</strong>
      <ul>{result.partial_reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
    </div>}
    {result.model?.state === "preparing" && <p role="status">Preparing model. Recorded span findings and available historical data are shown below.</p>}
    {result.model?.state === "training_failed" && <p role="alert">Model training failed. Recorded findings are available. Retry analysis shortly.</p>}
    {result.model?.state === "ready" && result.anomaly_score !== null && <p>Model ready</p>}
    {result.model?.state === "insufficient_data" && <p>There are too few historical samples for a model score. Recorded span findings are available below.</p>}
    {!significant && <p className="timing-badge">{result.historical_incomplete ? "No recorded failure detected. Historical anomaly assessment is incomplete." : "No significant issue detected"}</p>}
    <div className="investigation-metrics">
      <div><small>Isolation Forest score</small><strong>{result.anomaly_score?.toFixed(3) ?? "Unavailable"}</strong></div>
      <div><small>Historical P95</small><strong>{result.baseline && result.baseline.samples >= 40 && result.baseline.p95 !== null ? `${result.baseline.p95.toFixed(2)} ms` : result.model?.state === "unavailable" ? "Unavailable" : "Insufficient history"}</strong></div>
      <div><small>Parallel parents</small><strong>{result.graph.parallel_parent_count}</strong></div>
    </div>
    {supported.map((candidate, position) => {
      const timing = timings.get(candidate.span_id);
      return <article className="investigation-candidate" key={candidate.span_id}>
        <small>{position === 0 ? (candidate.category === "origin candidate" ? "Primary suspected origin" : "Primary timing contributor") : "Alternative candidate"}</small>
        <h3><button onClick={() => onSpan(candidate.span_id)}>{candidate.service} · {candidate.operation}</button></h3>
        <p>{candidate.score.toFixed(1)} evidence points · Inclusive {ms(timing?.inclusive ?? null)} · Exclusive {ms(timing?.exclusive ?? null)}</p>
        {candidate.failure_chain.length > 1 && <div className="controls">
          <span>Recorded failure chain</span>
          {candidate.failure_chain.map(id => {
            const span = spans.get(id);
            return span ? <button className="failure-chain-node" key={id} onClick={() => onSpan(id)}>{span.service} · {span.operation}<small>{span.kind?.toUpperCase()} · {span.failed ? "Failed" : "No error"}</small></button> :
              <span key={id}>Span unavailable</span>;
          })}
        </div>}
        <details><summary>Supporting evidence</summary>
          <ul>{candidate.evidence.map(item => <li key={item}>{item}</li>)}</ul>
          <p>{candidate.investigate} {candidate.limitations.join(". ")}</p>
        </details>
      </article>;
    })}
    {significant && !supported.length && <p>Evidence is insufficient to rank a contributor.</p>}
    <details><summary>Diagnostic report and limitations</summary>
      {!!unsupported.length && <ul>{unsupported.map(candidate => <li key={candidate.span_id}>
        <button onClick={() => onSpan(candidate.span_id)}>{candidate.service} · {candidate.operation}</button>
        <small> Insufficient ranking evidence</small>
      </li>)}</ul>}
      <p>Ranking points are heuristic evidence. Timestamp and parent relationships do not prove blocking or causation.</p>
      {result.related_incidents.length > 0 && <p>Related incidents · {result.related_incidents.map(item => item.operation).join(", ")}</p>}
      {result.report.filter(item => significant || item.title !== "Primary suspected contributor").map(item =>
        <div key={item.title}><h3>{item.title}</h3><p>{item.text}</p></div>)}
    </details>
  </section>;
}

function OperationCounts({ items }: { items: OperationCount[] }) {
  return <ul>{items.map(item => <li key={item.operation_id ?? JSON.stringify([item.service, item.operation])}>
    {item.operation} · {[item.service, item.route, item.destination].filter(Boolean).join(" · ")} · {item.count} retained traces
  </li>)}</ul>;
}

const WINDOWS = {
  "30": "Last 30 minutes", "60": "Last hour", "360": "Last 6 hours", "1440": "Last 24 hours",
};

function OverviewSkeleton() {
  return <div aria-hidden="true">
    <div className="metrics intelligence-metrics">
      {["Retained traces analyzed", "Actionable findings", "Open incidents in window", "Sustained regressions"].map(label =>
        <section className="panel metric" key={label}><span>{label}</span><div className="analysis-placeholder short" /></section>)}
    </div>
    <div className="intelligence-grid">
      {["Model readiness", "Anomaly activity", "Anomalous traces", "Incidents"].map(title =>
        <section className="panel" key={title}><h2>{title}</h2>
          <div className="analysis-placeholder" /><div className="analysis-placeholder short" />
        </section>)}
    </div>
  </div>;
}

export default function Intelligence({ onTrace }: { onTrace: (traceId: string) => void }) {
  const { request, demo } = useTelemetry();
  const [selection, setSelection] = useState<{ minutes: keyof typeof WINDOWS; refresh: boolean }>({ minutes: "60", refresh: false });
  const { minutes, refresh } = selection;
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ window: keyof typeof WINDOWS; data: Overview }>();
  const data = result?.data;
  const canDetectAnomalies = data?.model.state === "ready" && data.summary.retained_traces > 0;
  const canAssessRegressions = !!data?.model.operation_baselines && data.summary.retained_traces > 0;
  const previousWindow = !!result && result.window !== minutes;
  const refreshAnalysis = () => {
    setSelection({ minutes, refresh: true });
  };
  const [incidentId, setIncidentId] = useState("");
  const [incident, setIncident] = useState<Incident>();
  const [filter, setFilter] = useState("");
  const [incidentState, setIncidentState] = useState("");
  const [severity, setSeverity] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setBusy(true);
    if (incidentId) {
      setIncident(undefined);
      intelligence<Incident>(request, `incidents/${incidentId}`, { signal: controller.signal })
        .then(value => { if (!controller.signal.aborted) setIncident(value); }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    } else {
      intelligence<Overview>(request, `overview?minutes=${minutes}&refresh=${refresh}`, { signal: controller.signal })
        .then(value => { if (!controller.signal.aborted) setResult({ window: minutes, data: value }); }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    }
    return () => controller.abort();
  }, [selection, minutes, refresh, revision, incidentId, request]);

  async function updateState(state: string, resolution?: Record<string, unknown>) {
    if (demo || !incident) return;
    setBusy(true);
    setError("");
    try {
      await intelligence(request, `incidents/${incident.id}/state`, { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state, resolution }) });
      setRevision(value => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Update failed.");
      setBusy(false);
    }
  }

  return <>
    <div className="controls intelligence-controls">
      {incidentId ? <button onClick={() => {
        setSelection({ minutes, refresh: false });
        setIncidentId("");
      }}>All incidents</button> : <>
        <div className="analysis-window">
          <label htmlFor="intelligence-window">Analysis window</label>
          <select id="intelligence-window" value={minutes} onChange={event => {
            setBusy(true);
            setSelection({ minutes: event.target.value as keyof typeof WINDOWS, refresh: false });
          }}>
            {Object.entries(WINDOWS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        {!demo && <button disabled={busy} onClick={refreshAnalysis}>Refresh analysis</button>}
      </>}
    </div>
    {error && <div className="panel analysis-error">
      <p role="alert">{error}</p>
      <button onClick={incidentId ? () => setRevision(value => value + 1) : refreshAnalysis}>Retry</button>
    </div>}
    <p role="status" className="analysis-status">
      {busy ? (incidentId ? "Loading incident…" : demo ? "Loading prerecorded findings…" : `Analyzing retained telemetry for ${WINDOWS[minutes].toLowerCase()}…`) :
        !error && !incidentId && result ? (demo ? "Prerecorded findings for synthetic telemetry." : data?.cache_state === "hit" ? "Cached analysis ready." : "Analysis ready.") : ""}
      {!incidentId && result && <> {previousWindow ? `Showing previous window: ${WINDOWS[result.window]}.` :
        busy || error ? "Showing the last completed analysis." : ""} {data?.generated_at &&
          <>Completed <time dateTime={data.generated_at}>{new Date(data.generated_at).toLocaleString()}</time>.</>}</>}
    </p>
    {!incidentId && !data && busy && <OverviewSkeleton />}
    {incidentId ? incident && <section className="panel">
      <h2>{incident.operation}</h2>
      <p>{incident.service} · {incident.severity} · {incident.state}</p>
      <p>{incident.pattern} · {incident.retained_trace_count} retained traces in the incident record.</p>
      <p>First observed {new Date(incident.first_ms).toLocaleString()} · Last observed {new Date(incident.last_ms).toLocaleString()}</p>
      {!demo && <div className="controls">{["open", "acknowledged", "resolved"].filter(state => state !== incident.state).map(state =>
        <button key={state} disabled={busy} onClick={() => void updateState(state)}>
          {state === "open" ? "Reopen" : state === "resolved" ? "Resolve" : "Acknowledge"}
        </button>)}</div>}
      {incident.resolution && <p>Operator report · {incident.resolution.cause} · {incident.resolution.action} · {incident.resolution.recovery} · {new Date(incident.resolution.resolved_ms).toLocaleString()}</p>}
      {!demo && incident.state !== "resolved" && <details>
        <summary>Record recovery evidence</summary>
        <form key={incident.id} onSubmit={event => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          void updateState("resolved", { cause: String(form.get("cause")), action: String(form.get("action")), recovery: String(form.get("recovery")) });
        }}>
          {Object.entries({
            cause: ["dependency timeout", "connection exhaustion", "deployment regression", "slow query", "retry storm", "resource saturation", "other"],
            action: ["rollback", "release resources", "adjust timeout", "bound retries", "optimize query", "scale capacity", "other"],
            recovery: ["error rate recovered", "latency recovered", "reproduction passed", "operator observation"]
          }).map(([name, options]) => <label key={name}>{name}
            <select name={name} defaultValue="" required><option disabled value="">Select {name}</option>
              {options.map(option => <option key={option}>{option}</option>)}
            </select>
          </label>)}
          <button disabled={busy}>Resolve with operator evidence</button>
        </form>
        <form onSubmit={event => {
          event.preventDefault();
          try {
            const submission = JSON.parse(String(new FormData(event.currentTarget).get("signed")));
            if (submission?.verification_level !== "behaviorally_verified" || !submission.receipt?.signature ||
                !submission.patch_diff?.trim()) throw Error();
            void updateState("resolved", submission);
          } catch {
            setError("Paste the reviewed resolution JSON with the signed runner receipt and patch diff.");
          }
        }}>
          <label>Reviewed resolution with verifier receipt
            <textarea name="signed" rows={5} maxLength={64000} spellCheck={false} autoComplete="off" required />
          </label>
          <p>The API checks the signature for this workspace and incident before recording the recovery.</p>
          <button disabled={busy}>Validate receipt and resolve</button>
        </form>
      </details>}
      {incident.representative_graph && <>
        <h3>Candidate causes in the latest retained trace</h3>
        <p>Affected services {incident.representative_graph.candidate_ranking.map(item => item.service)
          .filter((service, index, names) => names.indexOf(service) === index).join(", ") || "Unavailable"}.</p>
        <ul>{incident.representative_graph.candidate_ranking.map(item =>
          <li key={item.span_id}>{item.service} · {item.operation} · {item.score} evidence points. {item.investigate}</li>)}</ul>
      </>}
      {!!incident.timeline?.length && <div className="table">
        <h3>Observed timeline</h3>
        <table><thead><tr><th>Observed time</th><th>Duration</th><th>Failed spans</th></tr></thead>
        <tbody>{incident.timeline.slice(-12).map(event => <tr key={event.trace_id}>
          <td><button onClick={() => onTrace(event.trace_id)}>{new Date(event.start_ms).toLocaleString()}</button></td>
          <td>{event.duration_ms.toFixed(1)} ms</td><td>{event.errors}</td>
        </tr>)}</tbody></table>
      </div>}
      <h3>Representative traces</h3>
      <ul className="intelligence-list">{incident.traces.slice(0, 12).map(trace => <li key={trace}>
        <button onClick={() => onTrace(trace)}>{trace}</button>
      </li>)}</ul>
      <h3>Similar incidents</h3>
      {!incident.similar?.length && <p>No similar incidents within the available history.</p>}
      {incident.similar?.map(item => <p key={item.id}><button onClick={() => setIncidentId(item.id)}>
        {item.service} · {item.operation}
      </button> Matching {item.matches.join(", ")}
        {item.resolution && <span> · Operator-reported recovery · {item.resolution.cause} · {item.resolution.action} · {item.resolution.recovery}</span>}</p>)}
      <h3>Learned solutions</h3>
      {!incident.learned_solutions?.length && <p>No verified historical solutions match the current preconditions.</p>}
      {incident.learned_solutions?.map(sol => <article className="panel" key={sol.solution_id}>
        <p><strong>{sol.cause}</strong> → {sol.action} ({sol.verification_level}, score {sol.score.toFixed(2)})</p>
        <small>Recovery: {sol.recovery} · Accepted {sol.accepted_count} · Rejected {sol.rejected_count}{sol.framework_version ? ` · v${sol.framework_version}` : ""}</small>
        {sol.patch_diff && <pre>{sol.patch_diff}</pre>}
        {!demo && <div className="controls">
          <button disabled={busy} onClick={() => {
            setBusy(true);
            void intelligence(request, `solutions/${sol.solution_id}/feedback`, {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ verdict: "accepted", recovery: sol.recovery }),
            }).then(() => setRevision(v => v + 1)).catch(reason => {
              setError(reason instanceof Error ? reason.message : "Feedback failed.");
              setBusy(false);
            });
          }}>Mark helpful</button>
          <button disabled={busy} onClick={() => {
            setBusy(true);
            void intelligence(request, `solutions/${sol.solution_id}/feedback`, {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ verdict: "rejected", recovery: "issue persisted after applying fix" }),
            }).then(() => setRevision(v => v + 1)).catch(reason => {
              setError(reason instanceof Error ? reason.message : "Feedback failed.");
              setBusy(false);
            });
          }}>Mark unhelpful</button>
        </div>}
      </article>)}
    </section> : data && <>
      <div className="metrics intelligence-metrics">
        {[
          ["Retained traces analyzed", `${data.summary.retained_traces}${data.summary.capped ? " (sample capped)" : ""}`],
          ["Actionable findings", canDetectAnomalies || data.anomalies.some(item => item.actionable) ?
            data.anomalies.filter(item => item.actionable !== false).length : "Unavailable"],
          ["Open incidents in window", data.incidents.filter(item => item.state === "open" && item.observed_in_window !== false).length],
          ["Sustained regressions", canAssessRegressions ? data.regressions.length : "Unavailable"],
        ].map(([label, value]) => <section className="panel metric" key={label}><span>{label}</span><strong>{value}</strong></section>)}
      </div>
      {!!data.reliability?.length && <section className="panel">
        <h3>Service health · retained traces · 99.9% objective</h3>
        <p>Rate is observed traces per second. Burn is the error fraction divided by the allowed 0.1%. Sampling can bias both.</p>
        {data.reliability.map(row => <details key={row.service}>
          <summary>{row.service} · {row.requests_per_second.toFixed(3)}/s · {(100*row.error_fraction).toFixed(2)}% errors · p95 {row.p95_ms.toFixed(1)} ms</summary>
          {row.burn_alert && <p role="alert">High budget burn in both windows</p>}
          <p>{row.samples} observations · {row.burn}× burn · {row.shift.state.replaceAll("_"," ")}
            {row.recovered_in_sample && " · Recent sample recovered"}</p>
          <p>Largest failed trace · {row.max_services_per_failed_trace} services. {row.affected_operations.join(", ")}</p>
        </details>)}
      </section>}
      <div className="intelligence-grid">
      <section className="panel">
        <h2>Model readiness</h2>
        <p>Isolation Forest · {data.model.state === "ready" ? "Ready" : "Insufficient history"} · {data.model.samples} historical samples · {data.model.operation_baselines ?? 0} operation baselines ready</p>
        {data.model.trained_at ? <p>Last trained {new Date(data.model.trained_at).toLocaleString()}</p> :
          <p>{demo ? "Fit and scoring were performed offline for this sample." : `At least ${data.model.additional_samples} more historical samples are needed to train this model.`}</p>}
        <small>{data.model.features.join(" · ")} · Clustering uses DBSCAN. Cold-start findings require observed failures or adequate statistical history.</small>
      </section>
      <section className="panel wide-panel">
        <h2>Incidents</h2>
        <div className="controls">
          <input aria-label="Search incidents" placeholder="Search service or operation" value={filter} onChange={event => setFilter(event.target.value)}/>
          <select aria-label="Incident status" value={incidentState} onChange={event => setIncidentState(event.target.value)}>
            <option value="">All statuses</option><option value="open">Open</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved</option>
          </select>
          <select aria-label="Incident severity" value={severity} onChange={event => setSeverity(event.target.value)}>
            <option value="">All severities</option><option value="high">High</option><option value="warning">Warning</option>
          </select>
        </div>
        {data.incidents.length > 0 && <div className="table" tabIndex={0} role="region" aria-label="Incident results"><table>
          <thead><tr><th>Incident</th><th>Severity</th><th>Status</th><th>Retained traces</th><th>First observed</th><th>Last observed</th></tr></thead>
          <tbody>{data.incidents.filter(item => (!severity || item.severity === severity) && (!incidentState || item.state === incidentState)
            && `${item.service} ${item.operation}`.toLowerCase().includes(filter.toLowerCase())).map(item => <tr key={item.id}>
            <td><button onClick={() => setIncidentId(item.id)}>{item.service} · {item.operation}</button></td>
            <td><span className={`severity-badge ${item.severity === "high" ? "severity-high" : ""}`}>{item.severity}</span></td>
            <td>{item.state}<small>{item.observed_in_window === false ? "Historical" : "Observed in window"}</small></td><td>{item.retained_trace_count}</td><td>{new Date(item.first_ms).toLocaleString()}</td><td>{new Date(item.last_ms).toLocaleString()}</td>
          </tr>)}</tbody>
        </table></div>}
        {!data.incidents.length && <p>No clustered incidents yet.</p>}
      </section>
      <section className="panel">
        <h2>Anomaly activity</h2>
        <p>Operational findings and statistical novelty per 15-minute bucket.</p>
        {data.anomaly_trend.length ? <div className="overview-duration-chart">
          {data.anomaly_trend.map(bucket => <button key={bucket.start_ms}
            title={`${bucket.count} findings`} onClick={() => {
              const trace = data.anomalies.find(item => item.start_ms >= bucket.start_ms && item.start_ms < bucket.start_ms + 900000);
              if (trace) onTrace(trace.trace_id);
            }}>
            <span>{new Date(bucket.start_ms).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"})}</span>
            <span className="duration-track"><span className="duration-fill"
              style={{ width: `${bucket.count * 100 / Math.max(...data.anomaly_trend.map(item => item.count))}%` }}/></span>
            <span>{bucket.count}</span>
          </button>)}
        </div> : <p>{canDetectAnomalies ? "No anomalies to chart." : "Anomaly detection needs current telemetry and a trained model."}</p>}
        <h3>Most observed operations</h3>
        {!!data.summary.operation_frequency.length && <OperationCounts items={data.summary.operation_frequency}/>}
      </section>
      <section className="panel">
        <h2>Recent investigations</h2>
        {!data.investigations.length && <p>Analyze a trace to start an investigation.</p>}
        {!!data.investigations.length && <div className="table"><table>
          <thead><tr><th>Trace</th><th>Finding</th></tr></thead>
          <tbody>{data.investigations.map(item => <tr key={item.trace_id}>
            <td><button onClick={() => onTrace(item.trace_id)}>{item.trace_id}</button></td><td>{item.description}</td>
          </tr>)}</tbody>
        </table></div>}
      </section>
      <section className="panel wide-panel">
        <h2>Anomalous traces</h2>
        {!data.anomalies.length && <p>{canDetectAnomalies ? "No anomalies were detected in this retained sample." : "Anomaly detection is unavailable for this sample."}</p>}
        {!!data.anomalies.length && <div className="table" tabIndex={0} role="region" aria-label="Anomalous trace results"><table>
          <thead><tr><th>Operation</th><th>Observed</th><th>Historical P95</th><th>Detection</th><th>Recorded status</th></tr></thead>
          <tbody>{data.anomalies.slice(0, 24).map(item => <tr key={item.trace_id}>
            <td><button onClick={() => onTrace(item.trace_id)}>{item.operation}</button><small>{[item.service, item.route, item.destination].filter(Boolean).join(" · ")}</small></td>
            <td>{item.duration_ms.toFixed(2)} ms</td>
            <td>{item.baseline && item.baseline.samples >= 40 && item.baseline.p95 !== null ? `${item.baseline.p95.toFixed(2)} ms` : "Insufficient history"}</td>
            <td>{item.actionable === false ? "Statistical novelty" : item.method.replaceAll("_", " ")}{item.reason && <small>{item.reason}</small>}{item.anomaly_score != null && <small>Score {item.anomaly_score.toFixed(3)}</small>}</td>
            <td>{item.http_status ? `HTTP ${item.http_status}` : item.errors == null ? "Unavailable" : item.errors ? "Failed" : "No error recorded"}</td>
          </tr>)}</tbody></table></div>}
      </section>
      <section className="panel">
        <h2>Sustained performance changes</h2>
        {!data.regressions.length && <p>{canAssessRegressions ? "No sustained changes met the evidence threshold." : "Regression detection needs comparable operation history and current telemetry."}</p>}
        <ul>{data.regressions.map(item => <li key={JSON.stringify([item.operation_id ?? item.service, item.operation, item.metric])}>
          {[item.service, item.operation, item.route, item.destination].filter(Boolean).join(" · ")} · {item.metric.replaceAll("_", " ")} · {item.elevated_buckets} elevated windows.
          {" "}Historical {item.metric === "error_rate" ? `error rate ${(item.historical_reference*100).toFixed(1)}%`
            : `P95 ${item.historical_reference.toFixed(2)} ms`}
        </li>)}</ul>
      </section>
      <SamplingRecommendations data={data.sampling}/>
      </div>
    </>}
  </>;
}

export function SamplingRecommendations({ data }: { data?: Overview["sampling"] }) {
  const { request } = useTelemetry();
  const [observed, setObserved] = useState(data);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const recommendation = data ?? observed;
  async function estimate() {
    setBusy(true);
    setError("");
    try {
      setObserved(await intelligence<Overview["sampling"]>(request, "sampling/recommendations"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Recommendation unavailable.");
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel">
    <h2>Sampling recommendation</h2>
    {!data && <button disabled={busy} onClick={() => void estimate()}>{busy ? "Estimating…" : "Estimate from retained traces"}</button>}
    {error && <p role="alert">{error}</p>}
    {recommendation && (recommendation.observed ? <>
      <p>Keep observed priority traces and sample {(recommendation.normal_ratio*100).toFixed(0)}% of normal traffic.</p>
      <meter className="sampling-meter" aria-label="Estimated retained fraction" min={0} max={recommendation.observed} value={recommendation.estimated_retained}/>
      <p>Estimated retention {recommendation.estimated_retained} / {recommendation.observed}, a reduction of {((1-recommendation.estimated_retained/recommendation.observed)*100).toFixed(1)}%. Priority traces {recommendation.priority}, including {recommendation.anomalous} anomalies.</p>
      <small>{recommendation.assumptions}</small>
      {!!recommendation.priority_operations?.length && <>
        <h3>Priority operations</h3>
        <OperationCounts items={recommendation.priority_operations}/>
      </>}
    </> : <p>Send retained telemetry before estimating a sampling policy.</p>)}
  </section>;
}
