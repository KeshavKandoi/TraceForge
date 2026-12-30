import type { Detail, Span } from "./trace-timing";
import { useMemo, useRef, useState, useEffect } from "react";
import { apiRequest } from "../api-request";

type Signal = {
  Service: string; Revision: string; Trace: string; Span: string; Signal: string;
  Label: string; Severity: number; Fingerprint: string; minute: string;
  low: number; high: number; mean: number; samples: string;
};

// Join only against the authorized trace already loaded by the server.
function correlate(detail: Detail, rows: Signal[]) {
  const byId = new Map(detail.spans.map(span => [span.span_id, span]));
  const edges = new Map<string, { span: Span; logs: Set<string>; metrics: Set<string> }>();
  for (const row of rows) {
    const isLog = row.Signal === "log";
    const linked = row.Trace === detail.trace_id && row.Span && byId.get(row.Span);
    const minute = Date.parse(row.minute.replace(" ", "T").replace(/Z?$/, "Z"));
    if (!Number.isFinite(minute)) continue;
    for (const span of linked ? [linked] : detail.spans) {
      if (span.service !== row.Service || (!linked && isLog) || (row.Trace && row.Trace !== detail.trace_id)) continue;
      if (row.Span && row.Span !== span.span_id) continue;
      if (Number(span.start_ns) / 1e6 >= minute + 60000 || Number(span.end_ns) / 1e6 < minute) continue;
      if (isLog && row.Severity < 17) continue;
      const edge = edges.get(span.span_id) ?? {span, logs: new Set<string>(), metrics: new Set<string>()};
      if (isLog) edge.logs.add(row.Label);
      else edge.metrics.add(row.Label);
      edges.set(span.span_id, edge);
    }
  }
  // Independent signal types count once. Service-minute overlap never establishes failure.
  return (detail.evidence ?? []).flatMap(candidate => {
    const edge = edges.get(candidate.span_id);
    if (!edge) return [];
    const support = Number(edge.span.failed) + Number(edge.logs.size > 0) + Number(edge.metrics.size > 0);
    return [{...edge, support}];
  }).sort((a, b) => b.support - a.support).slice(0, 8);
}

export default function Signals({ trace, onTrace, token, detail }: { detail?: Detail; token: string; trace?: string; onTrace: (id: string, span: string) => void }) {
  const [rows, setRows] = useState<Signal[]>([]);
  const links = useMemo(() => detail ? correlate(detail, rows) : [], [detail, rows]);
  const [status, setStatus] = useState("");
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function load(level: number) {
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    setRows([]);
    setStatus("Loading signals…");
    try {
      const response = await apiRequest(`signals?trace_id=${trace || ""}&severity=${level}`, { signal: current.signal, headers: token ? { authorization: `Bearer ${token}` } : undefined });
      if (!response.ok) throw Error();
      const result = await response.json();
      if (current.signal.aborted) return;
      setRows(result.items);
      setStatus(result.truncated ? "Showing the latest 100 groups." : result.items.length ? "" : "No matching signals.");
    } catch {
      if (!current.signal.aborted) setStatus("Signals unavailable. Check signal storage and retry.");
    }
  }

  return <section className="panel">
    <h3>{trace ? "Trace logs and service metrics" : "Logs and metrics · last hour"}</h3>
    <p>Metrics share a service and minute with recorded activity. Values summarize reported samples.</p>
    <button onClick={() => void load(0)}>Load all levels</button>
    <button onClick={() => void load(17)}>Errors and metrics</button>
    <p role="status">{status}</p>
    {detail && links.length > 0 && <section>
      <h4>Evidence linked to failure hypotheses</h4>
      <p>Ordered by signal coverage. A metric in the same service minute can belong to another request.</p>
      {links.map(({span, logs, metrics, support}) => <details key={span.span_id}>
        <summary>{span.service} · {span.operation} · {support} signal types</summary>
        {logs.size > 0 && <p>Span-linked errors · {[...logs].join(", ")}</p>}
        {metrics.size > 0 && <p>Concurrent metrics · {[...metrics].join(", ")}</p>}
        <button onClick={() => onTrace(detail.trace_id, span.span_id)}>Inspect span</button>
      </details>)}
    </section>}
    {rows.map((row, index) => <details key={index}>
      <summary>{row.minute} · {row.Service} · {row.Label} × {row.samples}</summary>
      <p>{row.Signal === "log" ? `Severity ${row.Severity}` : `${row.Signal} · min ${row.low} · mean ${row.mean} · max ${row.high}`}</p>
      <p>Version {row.Revision} · Group {row.Fingerprint}</p>
      {row.Trace && (!trace || row.Span) && <button onClick={() => onTrace(row.Trace, row.Span)}>{trace ? "Inspect recorded step" : "Open trace " + row.Trace} · {row.Span}</button>}
    </details>)}
  </section>;
}
