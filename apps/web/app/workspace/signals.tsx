import { useRef, useState, useEffect } from "react";
import { apiRequest } from "../api-request";

type Signal = {
  Service: string; Revision: string; Trace: string; Span: string; Signal: string;
  Label: string; Severity: number; Fingerprint: string; minute: string;
  low: number; high: number; mean: number; samples: string;
};

export default function Signals({ trace, onTrace, token }: { token: string; trace?: string; onTrace: (id: string, span: string) => void }) {
  const [rows, setRows] = useState<Signal[]>([]);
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
    {rows.map((row, index) => <details key={index}>
      <summary>{row.minute} · {row.Service} · {row.Label} × {row.samples}</summary>
      <p>{row.Signal === "log" ? `Severity ${row.Severity}` : `${row.Signal} · min ${row.low} · mean ${row.mean} · max ${row.high}`}</p>
      <p>Version {row.Revision} · Group {row.Fingerprint}</p>
      {row.Trace && (!trace || row.Span) && <button onClick={() => onTrace(row.Trace, row.Span)}>{trace ? "Inspect recorded step" : "Open trace " + row.Trace} · {row.Span}</button>}
    </details>)}
  </section>;
}
