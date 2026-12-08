import fixtures from "./fixtures.json";
import type { Detail, Span } from "../workspace/trace-timing";

function percentile(values: number[], percentile: number) {
  return [...values].sort((a, b) => a - b)[Math.max(0, Math.ceil(values.length * percentile) - 1)] ?? null;
}

export function createDemoTelemetry(now: number) {
  // Keep relative intervals and parent IDs intact while making fixed examples recent.
  const base = BigInt(now) * 1_000_000n;
  const traces: Detail[] = fixtures.traces.map(trace => ({
    ...trace,
    spans: trace.spans.map(span => ({ ...span, operation_source: span.operation_source as Span["operation_source"],
      attributes: span.attributes as Span["attributes"],
      start_ns: String(base + BigInt(span.start_ns)), end_ns: String(base + BigInt(span.end_ns)) })),
  }));
  const incidents = fixtures.incidents.map(item => ({
    ...item, observed_in_window: true, first_ms: now + item.first_ms, last_ms: now + item.last_ms,
    timeline: item.timeline.map(event => ({ ...event, start_ms: now + event.start_ms })),
  }));
  const rows = traces.map(trace => {
    const root = trace.spans[0];
    return { ...root, trace_id: trace.trace_id, root_service: root.service, span_count: trace.spans.length,
      services: [...new Set(trace.spans.map(span => span.service))], failed: trace.spans.some(span => span.failed) };
  });
  const start = (row: typeof rows[number]) => Number(BigInt(row.start_ns) / 1_000_000n);
  const findings = fixtures.findings.map(item => ({ ...item, start_ms: now + item.start_ms }));
  const model = { state: "ready", version: "isolation-forest-1", samples: fixtures.history_size, minimum_samples: 40,
    additional_samples: 0, trained_at: null, features: fixtures.features, operation_baselines: 3 };
  const duration = rows.map(row => row.duration_ms);
  const failed = rows.filter(row => row.failed).length;
  const allSpans = traces.flatMap(trace => trace.spans);
  const services = [...new Set(allSpans.map(span => span.service))];
  const frequency = [...new Set(rows.map(row => row.operation))].map(operation => ({
    operation, service: rows.find(row => row.operation === operation)!.service,
    count: rows.filter(row => row.operation === operation).length,
  }));
  const priority = findings.filter(item => item.actionable);
  const sampling = { normal_ratio: .25, observed: rows.length, priority: priority.length, anomalous: priority.length,
    estimated_retained: Math.round(priority.length + (rows.length - priority.length) * .25),
    assumptions: "Illustrative policy for the retained synthetic sample. Keep priority traces and sample 25% of the rest." };
  const edgeGroups = new Map<string, { source: string; target: string; kind?: string; calls: Span[]; trace_id: string }>();
  for (const trace of traces) {
    for (const span of trace.spans) {
      const parent = trace.spans.find(candidate => candidate.span_id === span.parent_id);
      if (!parent) continue;
      const kind = span.destination ? "http" : span.operation_category === "Database" ? "database" : undefined;
      if (!kind && parent.service === span.service) continue;
      const source = parent.service;
      const target = span.destination ?? (kind === "database" ? "postgresql" : span.service);
      const key = JSON.stringify([source, target, kind]);
      const group = edgeGroups.get(key) ?? { source, target, kind, calls: [], trace_id: trace.trace_id };
      group.calls.push(span);
      edgeGroups.set(key, group);
    }
  }
  const edges = [...edgeGroups.values()].map(({ calls, ...edge }) => ({
    ...edge, retained_calls: String(calls.length), failed_calls: String(calls.filter(call => call.failed).length),
    average_ms: calls.reduce((sum, call) => sum + call.duration_ms, 0) / calls.length,
    p95_ms: calls.length >= 20 ? percentile(calls.map(call => call.duration_ms), .95) : null,
  }));
  const graph = { nodes: services.map(service => ({ service })),
    edges: edges.filter(edge => !edge.kind),
    remote: edges.filter(edge => edge.kind).map(edge => ({ ...edge, dependency_kind: edge.kind, destination: edge.target })),
    truncated: false,
  };

  return async (path: string, options?: RequestInit): Promise<Response> => {
    options?.signal?.throwIfAborted();
    if (options?.method && options.method !== "GET") return Response.json({ detail: "Demo workspace is read-only." }, { status: 405 });
    const [route, query] = path.split("?", 2);
    const params = new URLSearchParams(query);
    const groupWidth = params.get("minutes") === "15" ? 120_000 : 300_000;
    const bucket = (time: number) => now - Math.ceil((now - time) / groupWidth) * groupWidth;
    if (route === "overview") {
      const trend = [...new Set(rows.map(row => bucket(start(row))))].sort((a, b) => a - b).map(bucket_ms => {
        const items = rows.filter(row => bucket(start(row)) === bucket_ms);
        return { bucket_ms, traces: items.length, failed_traces: items.filter(item => item.failed).length,
          p95_ms: percentile(items.map(item => item.duration_ms), .95) };
      });
      const requests = rows.filter(row => row.kind === "Server");
      return Response.json({
        summary: { traces: rows.length, failed_traces: failed, services: services.length,
          p50_ms: percentile(duration, .5), p95_ms: percentile(duration, .95), p99_ms: percentile(duration, .99) },
        trend, bucket_ms: groupWidth, recent: rows.slice(0, 8),
        performance: { requests: requests.length, errors: requests.filter(row => row.failed).length,
          throughput: requests.length / (Number(params.get("minutes") ?? 60) * 60),
          ...Object.fromEntries([.5, .95, .99].map(p => [`p${p * 100}_seconds`, (percentile(requests.map(row => row.duration_ms), p) ?? 0) / 1000])) },
        services: services.map(name => {
          const spans = allSpans.filter(span => span.service === name);
          return { name, spans: spans.length, failed_spans: spans.filter(span => span.failed).length,
            p95_ms: percentile(spans.map(span => span.duration_ms), .95) };
        }),
      });
    }
    if (route === "services/graph") return Response.json(graph);
    if (route === "traces") {
      const operation = params.get("operation")?.trim().toLowerCase() ?? "";
      return Response.json({ items: rows.filter(row => {
        if (params.get("error") === "true" && !row.failed || row.duration_ms < Number(params.get("minimum_ms") ?? 0)) return false;
        return traces.find(trace => trace.trace_id === row.trace_id)!.spans.some(span =>
          (!params.get("service") || span.service === params.get("service")) &&
          (!params.get("route") || span.route === params.get("route")) &&
          (!params.get("destination") || span.destination === params.get("destination")?.toLowerCase()) &&
          [span.operation, span.route, span.destination].some(text => (text ?? "").toLowerCase().includes(operation)));
      }) });
    }
    const traceMatch = /^traces\/([a-f0-9]{32})$/.exec(route);
    const detail = traceMatch && traces.find(trace => trace.trace_id === traceMatch[1]);
    if (detail) return Response.json(detail);
    if (route === "intelligence/overview") return Response.json({ cache_state: "hit", model, anomalies: findings, incidents, sampling,
      anomaly_trend: [...new Set(findings.map(item => bucket(item.start_ms)))].sort((a, b) => a - b).map(start_ms => ({
        start_ms, count: findings.filter(item => bucket(item.start_ms) === start_ms).length,
      })),
      investigations: priority.map(item => ({ trace_id: item.trace_id, description: item.reason })), regressions: [],
      summary: { retained_traces: rows.length, capped: false, operation_frequency: frequency },
    });
    if (route === "intelligence/sampling/recommendations") return Response.json(sampling);
    const incidentMatch = /^intelligence\/incidents\/([a-f0-9]{24})$/.exec(route);
    const incident = incidentMatch && incidents.find(item => item.id === incidentMatch[1]);
    const investigations = fixtures.investigations as Record<string, typeof fixtures.investigations[keyof typeof fixtures.investigations]>;
    if (incident) return Response.json({ ...incident, representative_graph: investigations[incident.traces.at(-1)!]?.graph });
    const analysisMatch = /^intelligence\/traces\/([a-f0-9]{32})\/analyze$/.exec(route);
    const analysis = analysisMatch && investigations[analysisMatch[1]];
    if (analysis) return Response.json({ ...analysis, related_incidents: incidents.filter(item => item.traces.includes(analysis.trace_id)) });
    return Response.json({ detail: "That item is unavailable in the demo workspace." }, { status: 404 });
  };
}
