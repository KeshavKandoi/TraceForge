"use client";

import { useEffect, useState } from "react";

type Incident = {
  id: string; service: string; operation: string; severity: string; state: string;
  first_ms: number; last_ms: number; retained_trace_count: number; traces: string[]; pattern: string;
  timeline?: { trace_id: string; start_ms: number; duration_ms: number; errors: number }[];
  representative_graph?: Investigation["graph"];
  similar?: { id: string; service: string; operation: string; matches: string[] }[];
};
type Model = {
  state: string; version: string; samples: number; minimum_samples: number;
  additional_samples: number; trained_at: string | null; features: string[]; operation_baselines?: number;
};
type Finding = {
  trace_id: string; service: string; operation: string; start_ms: number; duration_ms: number;
  method: string; anomaly_score: number | null;
};
type Overview = {
  model: Model; anomaly_trend: { start_ms: number; count: number }[]; investigations: { trace_id: string; description: string }[]; incidents: Incident[]; anomalies: Finding[];
  regressions: {service: string; operation: string; metric: string; historical_reference: number; elevated_buckets: number}[];
  summary: {retained_traces: number; capped: boolean; operation_frequency: {operation: string; count: number}[]};
  sampling: {normal_ratio: number; observed: number; priority: number; anomalous: number; estimated_retained: number; assumptions: string};
};
export type Investigation = {
  anomaly_score: number | null;
  graph: {
    duration_ms: number; critical_span_ids: string[]; exclusive_ms: Record<string, number>; limitations: string[];
    parallel_parent_count: number;
    candidate_ranking: {span_id: string; service: string; operation: string; score: number; category: string;
      evidence: string[]; investigate: string; failure_chain: string[]; limitations: string[]}[];
  };
  report: {title: string; text: string}[];
  related_incidents: Incident[];
};

async function intelligence<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/intelligence/${path}`, { cache: "no-store", ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Analysis unavailable.");
  return data;
}

export function analyzeTrace(traceId: string, signal: AbortSignal) {
  return intelligence<Investigation>(`traces/${traceId}/analyze`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", signal,
  });
}

export function InvestigationPanel({ result, onSpan }: { result: Investigation; onSpan: (id: string) => void }) {
  return <section className="panel">
    <h2>Trace investigation</h2>
    <p>Isolation Forest score {result.anomaly_score?.toFixed(3) ?? "unavailable"}. Negative scores flag unusual patterns. Ranking scores below measure heuristic evidence.</p>
    <p>{result.graph.parallel_parent_count} parent spans with overlapping children. Highlighted spans form an observed timing lineage.</p>
    <ol className="intelligence-list">{result.graph.candidate_ranking.map(candidate => <li key={candidate.span_id}>
      <button type="button" onClick={() => onSpan(candidate.span_id)}>{candidate.service} · {candidate.operation}</button>
      <p>{candidate.category} · {candidate.score.toFixed(1)} evidence points</p>
      <ul>{candidate.evidence.map(item => <li key={item}>{item}</li>)}</ul>
      {candidate.failure_chain.length > 1 && <div className="controls">
        <span>Recorded failure chain</span>
        {candidate.failure_chain.map(id => <button type="button" key={id} onClick={() => onSpan(id)}>{id}</button>)}
      </div>}
      <p>{candidate.investigate} {candidate.limitations.join(". ")}</p>
    </li>)}</ol>
    {result.related_incidents.length > 0 && <p>Related incidents {result.related_incidents.map(item => item.operation).join(", ")}</p>}
    {result.report.map(item => <div key={item.title}><h3>{item.title}</h3><p>{item.text}</p></div>)}
  </section>;
}

export default function Intelligence({ onTrace }: { onTrace: (traceId: string) => void }) {
  const [minutes, setMinutes] = useState("60");
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState<Overview>();
  const [incidentId, setIncidentId] = useState("");
  const [incident, setIncident] = useState<Incident>();
  const [filter, setFilter] = useState("");
  const [severity, setSeverity] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setBusy(true);
    if (incidentId) {
      setIncident(undefined);
      intelligence<Incident>(`incidents/${incidentId}`, { signal: controller.signal })
        .then(setIncident).catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    } else {
      intelligence<Overview>(`overview?minutes=${minutes}`, { signal: controller.signal })
        .then(setData).catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    }
    return () => controller.abort();
  }, [minutes, revision, incidentId]);

  async function updateState(state: string) {
    if (!incident) return;
    setBusy(true);
    setError("");
    try {
      await intelligence(`incidents/${incident.id}/state`, { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state }) });
      setRevision(value => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Update failed.");
      setBusy(false);
    }
  }

  return <>
    <div className="controls">
      {incidentId ? <button onClick={() => setIncidentId("")}>All incidents</button> : <>
        <label>Analysis window <select value={minutes} onChange={event => setMinutes(event.target.value)}>
          <option value="30">Last 30 minutes</option><option value="60">Last hour</option>
          <option value="360">Last 6 hours</option><option value="1440">Last 24 hours</option>
        </select></label>
        <button disabled={busy} onClick={() => setRevision(value => value + 1)}>Refresh analysis</button>
      </>}
    </div>
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Analyzing retained telemetry…</p>}
    {incidentId ? incident && <section className="panel">
      <h2>{incident.operation}</h2>
      <p>{incident.service} · {incident.severity} · {incident.state}</p>
      <p>{incident.pattern} · {incident.retained_trace_count} retained traces in the incident record.</p>
      <p>First observed {new Date(incident.first_ms).toLocaleString()} · Last observed {new Date(incident.last_ms).toLocaleString()}</p>
      <div className="controls">{["open", "acknowledged", "resolved"].filter(state => state !== incident.state).map(state =>
        <button key={state} disabled={busy} onClick={() => void updateState(state)}>
          {state === "open" ? "Reopen" : state === "resolved" ? "Resolve" : "Acknowledge"}
        </button>)}</div>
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
      </button> Matching {item.matches.join(", ")}</p>)}
    </section> : data && <>
      <div className="metrics intelligence-metrics">
        {[
          ["Retained traces analyzed", `${data.summary.retained_traces}${data.summary.capped ? " (sample capped)" : ""}`],
          ["Detected anomalies", data.anomalies.length],
          ["Open incidents", data.incidents.filter(item => item.state === "open").length],
          ["Sustained regressions", data.regressions.length],
        ].map(([label, value]) => <section className="panel metric" key={label}><span>{label}</span><strong>{value}</strong></section>)}
      </div>
      <section className="panel">
        <h2>Model readiness</h2>
        <p>Isolation Forest · {data.model.samples} historical samples · {data.model.operation_baselines ?? 0} operation baselines ready</p>
        {data.model.trained_at ? <p>Last trained {new Date(data.model.trained_at).toLocaleString()}</p> :
          <p>At least {data.model.additional_samples} more historical samples are needed to train this model.</p>}
        <small>{data.model.features.join(" · ")} · Clustering uses DBSCAN. Cold-start findings require observed failures or adequate statistical history.</small>
      </section>
      <section className="panel">
        <h2>Incidents</h2>
        <div className="controls">
          <input aria-label="Search incidents" placeholder="Search service or operation" value={filter} onChange={event => setFilter(event.target.value)}/>
          <select aria-label="Incident severity" value={severity} onChange={event => setSeverity(event.target.value)}>
            <option value="">All severities</option><option value="high">High</option><option value="warning">Warning</option>
          </select>
        </div>
        <ul className="intelligence-list">{data.incidents.filter(item => (!severity || item.severity === severity)
          && `${item.service} ${item.operation}`.toLowerCase().includes(filter.toLowerCase())).map(item => <li key={item.id}>
          <button onClick={() => setIncidentId(item.id)}>{item.service} · {item.operation}</button>
          <small>{item.state} · {item.severity} · {item.retained_trace_count} traces</small>
        </li>)}</ul>
        {!data.incidents.length && <p>No clustered incidents yet.</p>}
      </section>
      <section className="panel">
        <h2>Anomaly activity</h2>
        <p>Detected anomalies per 15-minute bucket in the retained sample.</p>
        {data.anomaly_trend.length ? <div className="overview-duration-chart">
          {data.anomaly_trend.map(bucket => <button key={bucket.start_ms}
            title={`${bucket.count} detected anomalies`} onClick={() => {
              const trace = data.anomalies.find(item => item.start_ms >= bucket.start_ms && item.start_ms < bucket.start_ms + 900000);
              if (trace) onTrace(trace.trace_id);
            }}>
            <span>{new Date(bucket.start_ms).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"})}</span>
            <span className="duration-track"><span className="duration-fill"
              style={{ width: `${bucket.count * 100 / Math.max(...data.anomaly_trend.map(item => item.count))}%` }}/></span>
            <span>{bucket.count}</span>
          </button>)}
        </div> : <p>No anomalies available for the chart.</p>}
        <h3>Most observed operations</h3>
        {!!data.summary.operation_frequency.length && <ul>{data.summary.operation_frequency.map(item =>
          <li key={item.operation}>{item.operation} · {item.count} retained traces</li>)}</ul>}
      </section>
      <section className="panel">
        <h2>Recent investigations</h2>
        {!data.investigations.length && <p>Analyze a trace to start an investigation.</p>}
        <ul className="intelligence-list">{data.investigations.map(item => <li key={item.trace_id}>
          <button onClick={() => onTrace(item.trace_id)}>{item.trace_id}</button><small>{item.description}</small>
        </li>)}</ul>
      </section>
      <section className="panel">
        <h2>Anomalous traces</h2>
        {!data.anomalies.length && <p>No anomalies were detected in the retained analysis sample.</p>}
        <ul className="intelligence-list">{data.anomalies.slice(0, 24).map(item =>
          <li key={item.trace_id}><button onClick={() => onTrace(item.trace_id)}>{item.service} · {item.operation}</button>
            <small>{item.duration_ms.toFixed(1)} ms · {item.method.replaceAll("_", " ")}</small></li>)}</ul>
      </section>
      <section className="panel">
        <h2>Sustained performance changes</h2>
        {!data.regressions.length && <p>No sustained changes met the evidence threshold.</p>}
        <ul>{data.regressions.map(item => <li key={JSON.stringify([item.service, item.operation, item.metric])}>
          {item.service} · {item.operation} · {item.metric.replaceAll("_", " ")} · {item.elevated_buckets} elevated windows.
          {" "}Historical {item.metric === "error_rate" ? `error rate ${(item.historical_reference*100).toFixed(1)}%`
            : `P95 ${item.historical_reference.toFixed(2)} ms`}
        </li>)}</ul>
      </section>
      <SamplingRecommendations data={data.sampling}/>
    </>}
  </>;
}

export function SamplingRecommendations({ data }: { data?: Overview["sampling"] }) {
  const [observed, setObserved] = useState(data);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const recommendation = data ?? observed;
  async function estimate() {
    setBusy(true);
    setError("");
    try {
      setObserved(await intelligence<Overview["sampling"]>("sampling/recommendations"));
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
      <p>Estimated retention {recommendation.estimated_retained} / {recommendation.observed}, a reduction of {((1-recommendation.estimated_retained/recommendation.observed)*100).toFixed(1)}%. Priority traces {recommendation.priority}, including {recommendation.anomalous} anomalies.</p>
      <small>{recommendation.assumptions}</small>
    </> : <p>Send retained telemetry before estimating a sampling policy.</p>)}
  </section>;
}
