"use client";

import { ChevronsDown, ChevronsUp, Columns3, Ellipsis, GitFork, Maximize, Minimize, ScanLine, Search, ZoomIn, ZoomOut } from "lucide-react";
import { useMemo, useRef, useState, type ReactNode } from "react";
import { absoluteTime, compactTimestamp, durationLabel, operationOutcome, timelineTicks, ms, type Detail, type Span, type SpanTiming, type TraceTiming } from "./trace-timing";

const tabs = ["Overview", "Timing", "Attributes", "Relationships", "Errors", "Events"] as const;
const colors = ["#6848ce", "#157e80", "#2f69b4", "#946323", "#527746", "#a74483"];

function Stamp({value, utc}: {value: bigint | null; utc: boolean}) {
  return value === null ? "Unavailable" : <time title={absoluteTime(value, utc)}>{compactTimestamp(value, utc)}</time>;
}

function Duration({value}: {value: bigint | null}) {
  return <span title={ms(value)}>{durationLabel(value)}</span>;
}

function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl className="timing-facts">{items.map(([name, value]) =>
    <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

function Copy({ value, label }: { value: string | (() => string); label: string }) {
  const [feedback, setFeedback] = useState("");
  return <button type="button" onClick={async () => {
    try { await navigator.clipboard.writeText(typeof value === "function" ? value() : value); setFeedback("Copied"); }
    catch { setFeedback("Copy failed"); }
  }}>{feedback || `Copy ${label}`}</button>;
}

export function TraceSummary({ detail, timing, utc, setUtc, onBack, anomaly }: {
  detail: Detail; timing: TraceTiming; utc: boolean; setUtc: (utc: boolean) => void; onBack: () => void; anomaly?: string;
}) {
  const root = timing.roots[0];
  const failures = detail.spans.filter(span => span.failed).length;
  const rootDuration = root ? timing.timings.get(root.span_id)?.inclusive : null;
  const limitations = [
    timing.truncated && "Result truncated",
    timing.missing > 0 && `${timing.missing} missing parents`,
    timing.skew > 0 && `${timing.skew} child spans outside parent bounds`,
    timing.roots.length !== 1 && `${timing.roots.length} recorded roots`,
    timing.disconnected > 0 && `${timing.disconnected} spans in cyclic components`,
    timing.invalid > 0 && `${timing.invalid} invalid intervals`,
  ].filter(Boolean);
  return <section className="panel timing-summary">
    <div className="controls">
      <button onClick={onBack}>All traces</button>
      <code>{detail.trace_id}</code><Copy value={detail.trace_id} label="trace ID"/>
      <Copy value={() => location.href} label="trace link"/>
      <label className="timing-zone field-stack">Time zone<select value={utc ? "utc" : "local"} onChange={event => setUtc(event.target.value === "utc")}>
        <option value="utc">UTC</option><option value="local">Local</option>
      </select></label>
    </div>
    <h2>{root?.operation ?? "Trace details"}</h2>
    <Facts items={[
      ["Root service", root?.service ?? "Unavailable"],
      ["Observed duration", <Duration value={timing.duration}/>],
      ...(rootDuration != null && rootDuration !== timing.duration && timing.roots.length === 1 ? [["Root request", <Duration value={rootDuration}/>] as [string, ReactNode]] : []),
      ["Spans · services", `${detail.spans.length} · ${new Set(detail.spans.map(span => span.service)).size}`],
      ["Status", failures ? `${failures} failed spans` : "No error recorded"],

      ["Recorded start", <Stamp value={timing.start} utc={utc}/>],
      ["Recorded end", <Stamp value={timing.end} utc={utc}/>],
    ]}/>
    {limitations.length > 0 && <p className="timing-warning">{limitations.join(" · ")}</p>}
    <details><summary>Technical details</summary><p>{anomaly ?? "Analysis unavailable"}</p>
      <p>{absoluteTime(timing.start, utc)} → {absoluteTime(timing.end, utc)}</p>
    </details>
  </section>;
}

function SpanInspector({ entry, timing, traceId, utc, onSelect, onDismiss }: {
  entry: SpanTiming; timing: TraceTiming; traceId: string; utc: boolean; onSelect: (span: Span) => void; onDismiss: () => void;
}) {
  const [tab, setTab] = useState<typeof tabs[number]>("Timing");
  const { span } = entry;
  const parent = timing.byId.get(span.parent_id);
  const siblings = parent ? timing.timings.get(parent.span_id)?.children ?? [] : [];
  const overlaps = siblings.flatMap(sibling => {
    const interval = timing.timings.get(sibling.span_id)?.range;
    if (sibling.span_id === span.span_id || !interval || !entry.range) return [];
    const start = interval.start > entry.range.start ? interval.start : entry.range.start;
    const end = interval.end < entry.range.end ? interval.end : entry.range.end;
    return end > start ? [{ sibling, duration: end - start }] : [];
  });
  const failure = span.attributes?.["delivery.failure_reason"];
  const share = entry.inclusive !== null && timing.duration
    ? `${(Number(entry.inclusive * 10000n / timing.duration) / 100).toFixed(2)}%` : "Unavailable";

  return <aside className="panel timing-inspector" aria-label="Span inspector">
    <div className="controls inspector-heading"><h2>{span.operation}</h2><button onClick={onDismiss}>Close inspector</button></div><p>{span.service} · {span.kind?.toUpperCase() || "Kind unavailable"}</p>
    <div className="controls timing-tabs" aria-label="Inspector sections">
      {tabs.map(item => <button key={item} aria-pressed={tab === item} onClick={() => setTab(item)}>{item}</button>)}
    </div>
    {tab === "Overview" && <>
      <Facts items={[
        ["Outcome", operationOutcome(span.operation_outcome, span.failed, span.http_status)],
        ...(span.operation_category === "Background job" ? [
          ["Scheduler", span.attributes?.["traceforge.job.system"] ?? "Unavailable"],
          ["Business outcome", span.business_outcome === "completed" ? "Completion confirmed" :
            span.business_outcome === "failed" ? "Failure recorded" : "Unconfirmed"],
        ] as [string, string][] : []),
        ...(span.http_status ? [["HTTP status", String(span.http_status)] as [string, string]] : []),
        ...(span.operation_category ? [["Operation type", span.operation_category] as [string, string]] : []),
        ["Naming", span.operation_source === "explicit" ? "Application-defined" :
          span.operation_source === "automatic" ? "Identified from telemetry" : "Recorded span name"],
        ...(span.span_name ? [["Recorded span name", span.span_name] as [string, string]] : []),
        ...(span.http_method ? [["HTTP method", span.http_method] as [string, string]] : []),
        ...(span.route ? [["Route or redacted path", span.route] as [string, string]] : []),
        ...(span.handler ? [["Framework handler", span.handler] as [string, string]] : []),
        ...(span.destination ? [["Destination", span.destination] as [string, string]] : []),
        ["Inclusive", ms(entry.inclusive)], ["Trace envelope share", share],
      ]}/>
      {([[span.span_id, "span ID"], [span.parent_id, "parent span ID"], [traceId, "trace ID"]] as const).map(([id, label]) =>
        <div className="controls timing-identifier" key={label}><code>{id || "Unavailable"}</code>{id && <Copy value={id} label={label}/>}</div>)}
    </>}
    {tab === "Timing" && <>
      <Facts items={[
        ["Absolute start", <Stamp value={entry.range?.start ?? null} utc={utc}/>],
        ["Absolute end", <Stamp value={entry.range?.end ?? null} utc={utc}/>],
        ["Start offset", ms(entry.startOffset)], ["End offset", ms(entry.endOffset)],
        ["Inclusive", ms(entry.inclusive)], ["Exclusive", ms(entry.exclusive)],
        ["Recorded child coverage", ms(entry.coverage)],
        ...(entry.parentDelay !== null ? [["Parent-to-child start delay", ms(entry.parentDelay)] as [string, ReactNode]] : []),


        ["Share of trace envelope", share],
      ]}/>
      <details><summary>Exact timestamps and timing relationships</summary>
        {entry.range && <div className="controls"><Copy label="start timestamp" value={absoluteTime(entry.range.start, utc)}/><Copy label="end timestamp" value={absoluteTime(entry.range.end, utc)}/></div>}
        <Facts items={([["Before first child", entry.before], ["After last child", entry.after], ["Sibling gap", entry.gap], ["Sibling overlap", entry.overlap]] as const)
          .flatMap(([label, value]) => value === null ? [] : [[label, ms(value)] as [string, ReactNode]])}/>
      </details>
      {parent?.kind?.toLowerCase() === "client" && span.kind?.toLowerCase() === "server" &&
        <p>Recorded client-to-server start difference · {ms(entry.parentDelay)}. Clock skew can affect this comparison.</p>}
      {entry.sibling && <p>Earlier sibling with latest end time · {entry.sibling.operation}</p>}
      <p className="timing-note">Exclusive time excludes the union of recorded child intervals within this span. Timestamp differences can reflect clock skew or asynchronous work.</p>
    </>}
    {tab === "Attributes" && (Object.keys(span.attributes ?? {}).length
      ? <Facts items={Object.entries(span.attributes ?? {})}/> : <p>No recorded span attributes.</p>)}
    {tab === "Relationships" && <>
      <h3>Parent</h3>
      {parent ? <button onClick={() => onSelect(parent)}>{parent.service} · {parent.operation}</button> :
        <p>{span.parent_id ? "Parent span unavailable." : "No recorded parent."}</p>}
      <h3>Recorded children</h3>
      {entry.children.length ? <ul>{entry.children.map(child => <li key={child.span_id}>
        <button onClick={() => onSelect(child)}>{child.service} · {child.operation}</button></li>)}</ul> : <p>No recorded children.</p>}
      {!!span.link_traces?.length && <>
        <h3>Recorded span links</h3>
        <ul>{span.link_traces.map((id, index) => /^[a-f0-9]{32}$/.test(id) &&
          <li key={`${id}-${index}`}><a href={`/workspace?trace=${id}`}>{id}</a>{span.link_spans?.[index] && <code> · {span.link_spans[index]}</code>}</li>)}</ul>
      </>}
      <h3>Overlapping siblings</h3>
      {overlaps.length ? <ul>{overlaps.map(({ sibling, duration }) =>
        <li key={sibling.span_id}><button onClick={() => onSelect(sibling)}>{sibling.operation} · {ms(duration)}</button></li>)}</ul> :
        <p>No recorded overlap with a sibling.</p>}
    </>}
    {tab === "Errors" && <p>{span.failed ? (failure || "Span recorded an error status.") : "No error status recorded."}</p>}
    {tab === "Events" && (span.event_names?.length ? <ul>{span.event_names.map((event, i) =>
      <li key={i}><strong>{event}</strong>{span.event_times?.[i] && <div>{span.event_times[i]} (stored)</div>}
        {span.event_attributes?.[i] && <Facts items={Object.entries(span.event_attributes[i])}/>}</li>)}</ul> : <p>No recorded events.</p>)}
  </aside>;
}

function ExecutionBreakdown({timing, onSelect}: {timing: TraceTiming; onSelect: (span: Span) => void}) {
  const [groupByService, setGroupByService] = useState(true);
  const groups = new Map<string, {inclusive: bigint; exclusive: bigint; span?: Span}>();
  for (const entry of timing.timings.values()) {
    if (entry.exclusive === null || entry.inclusive === null) continue;
    const key = groupByService ? entry.span.service : JSON.stringify([entry.span.service, entry.span.operation]);
    const group = groups.get(key) ?? {inclusive: 0n, exclusive: 0n, span: entry.span};
    group.inclusive += entry.inclusive;
    group.exclusive += entry.exclusive;
    groups.set(key, group);
  }
  const entries = [...groups.values()].sort((a, b) => a.exclusive === b.exclusive ? 0 : a.exclusive > b.exclusive ? -1 : 1);
  const total = entries.reduce((sum, entry) => sum + entry.exclusive, 0n);
  return <details className="panel breakdown-panel">
    <summary>Execution breakdown</summary>
    <p>Exclusive time summed across recorded spans measures cumulative work. Concurrent branches can contribute at the same time. Observed elapsed time was <Duration value={timing.duration}/>.</p>
    <div className="controls">
      <button aria-pressed={groupByService} onClick={() => setGroupByService(true)}>By service</button>
      <button aria-pressed={!groupByService} onClick={() => setGroupByService(false)}>By operation</button>
    </div>
    <div className="table"><table>
      <thead><tr><th>{groupByService ? "Service" : "Operation"}</th><th>Inclusive sum</th><th>Exclusive sum</th><th>Share of exclusive work</th></tr></thead>
      <tbody>{entries.map(({span, inclusive, exclusive}, index) => {
        if (!span) return null;
        const share = total > 0n ? Number(exclusive * 1000n / total) / 10 : 0;
        const name = groupByService ? span.service : `${span.service} · ${span.operation}`;
        return <tr key={name}><td>{groupByService ? name : <button onClick={() => onSelect(span)}>{name}</button>}
          {index === 0 && exclusive > 0n && <small>Largest contributor</small>}</td>
          <td><Duration value={inclusive}/></td><td><Duration value={exclusive}/></td>
          <td><meter min={0} max={100} value={share} aria-label={`${name} share`}/> {share.toFixed(1)}%</td></tr>;
      })}</tbody>
    </table></div>
    {!entries.length && <p>No valid timing intervals were recorded.</p>}
  </details>;
}

export default function SpanTimeline({ timing, traceId, selected, onSelect, onDismiss, critical, utc }: {
  timing: TraceTiming; traceId: string; selected?: Span; onSelect: (span: Span) => void; onDismiss: () => void; critical?: string[]; utc: boolean;
}) {
  const [hideFramework, setHideFramework] = useState(false);
  const [view, setView] = useState<"waterfall" | "table">("waterfall");
  const [zoom, setZoom] = useState(1);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState("");
  const [service, setService] = useState("");
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [relationships, setRelationships] = useState(false);
  const [sort, setSort] = useState({column: 3, descending: false});
  const viewport = useRef<HTMLDivElement>(null);
  const [full, setFull] = useState(false);
  const [extra, setExtra] = useState(false);
  const timelineWidth = 430 * zoom;
  const matches = (span: Span) => `${span.operation} ${span.span_name ?? ""} ${span.route ?? ""} ${span.destination ?? ""} ${span.service} ${span.span_id}`.toLowerCase().includes(search.trim().toLowerCase());
  const services = useMemo(() => [...new Set([...timing.byId.values()].map(span => span.service))], [timing]);
  const palette = new Map(services.map(name => {
    let hash = 0;
    for (const letter of name) hash = (31 * hash + letter.charCodeAt(0)) >>> 0;
    return [name, colors[hash % colors.length]];
  }));
  const marked = new Set(critical);
  const percent = (value: bigint | null) => value !== null && timing.duration ? Number(value) / Number(timing.duration) * 100 : 0;
  const opened = new Set<string>();
  let parent = selected && timing.byId.get(selected.parent_id);
  while (parent && !opened.has(parent.span_id)) {
    opened.add(parent.span_id);
    parent = timing.byId.get(parent.parent_id);
  }
  const hidden = new Set<string>();
  const rows = timing.hierarchy.filter(row => {
    const concealed = !!row.parent && ((closed.has(row.parent) && !opened.has(row.parent)) || hidden.has(row.parent));
    if (concealed) hidden.add(row.id);
    const span = timing.byId.get(row.id)!;
    const frameworkLeaf = span.framework_operation && !timing.timings.get(row.id)?.children.length;
    return !(hideFramework && frameworkLeaf && selected?.span_id !== row.id) &&
      (search.trim() ? matches(span) : !concealed);
  });
  const hierarchy = new Map(rows.map(row => [row.id, row]));
  const lastChild = new Map(rows.map(row => [row.parent, row.id]));
  const ticks = timelineTicks(timing.duration, timelineWidth);
  const grid = ticks.slice(1).flatMap(tick => {
    const position = percent(tick) + "%";
    return percent(tick) < 100 ? ["transparent " + position, "var(--line) " + position,
      "var(--line) calc(" + position + " + 1px)", "transparent calc(" + position + " + 1px)"] : [];
  });
  const gridBackground = grid.length ? "linear-gradient(to right, " + grid.join(",") + ")" : undefined;
  function connector(id: string, depth: number, parentId: string) {
    const x = Math.min(depth - 1, 4) * 9 + 5;
    let path = `M${x},0 V50 M${x},50 H46`;
    if (lastChild.get(parentId) !== id) path += ` M${x},50 V100`;
    let ancestor = hierarchy.get(parentId);
    for (let lane = Math.min(depth - 2, 3); lane >= 0 && ancestor?.parent; lane--) {
      if (lastChild.get(ancestor.parent) !== ancestor.id) path += ` M${lane * 9 + 5},0 V100`;
      ancestor = hierarchy.get(ancestor.parent);
    }
    return path;
  }
  const columns = ["Service", "Operation", "Kind", "Absolute start", "Absolute end", "Start offset", "End offset", "Inclusive", "Exclusive", "Status", ...(relationships ? ["Parent delay", "Sibling gap", "Sibling overlap"] : [])];
  const raw = (e: SpanTiming) => [e.span.service, e.span.operation, e.span.kind ?? "", e.range?.start, e.range?.end, e.startOffset, e.endOffset, e.inclusive, e.exclusive, e.span.failed ? "Failed" : "No error recorded", e.parentDelay, e.gap, e.overlap];
  const filtered = view === "table" ? [...timing.timings.values()].filter(({span}) =>
    (!service || span.service === service) && (!errorsOnly || span.failed) &&
    `${span.operation} ${span.span_name ?? ""} ${span.route ?? ""} ${span.destination ?? ""} ${span.service} ${span.span_id}`.toLowerCase().includes(search.toLowerCase())
  ).sort((a, b) => {
    const left = raw(a)[sort.column], right = raw(b)[sort.column];
    if (left == null || right == null) return left == null ? (right == null ? 0 : 1) : -1;
    const result = left < right ? -1 : left > right ? 1 : 0;
    return sort.descending ? -result : result;
  }) : [];
  const picked = selected && timing.timings.get(selected.span_id);
  function hideBranches(collapse: boolean) {
    if (collapse) onDismiss();
    setSearch("");
    setClosed(collapse ? new Set(timing.timings.keys()) : new Set());
  }

  return <div className="timing-layout">
    <section className={`panel timeline-panel${full ? " expanded-timeline" : ""}`} onKeyDown={event => { if (event.key === "Escape") setFull(false); }}>
      <div className="controls timeline-controls">
        <h2>Recorded execution</h2>
        <button aria-pressed={view === "waterfall"} onClick={() => setView("waterfall")}>Waterfall</button>
        <button aria-pressed={view === "table"} onClick={() => setView("table")}>Span table</button>
      </div>
      {timing.parallel > 0 && <p className="timing-badge">{timing.parallel} {timing.parallel === 1 ? "parent span" : "parent spans"} with overlapping branches</p>}
      {view === "waterfall" ? <>
        <div className="waterfall-toolbar" aria-label="Waterfall controls">
          <label className="waterfall-search"><Search size={15} aria-hidden="true"/>
            <input aria-label="Find spans in waterfall" placeholder="Find spans" value={search} onChange={event => setSearch(event.target.value)}/>
          </label>
          <label><input type="checkbox" checked={hideFramework} onChange={event => setHideFramework(event.target.checked)}/> Hide ASGI transport spans</label>
          <div className="waterfall-group" role="group" aria-label="Timeline zoom">
            <button aria-label="Zoom out" title="Zoom out" disabled={zoom <= 1} onClick={() => setZoom(value => Math.max(1, value / 2))}><ZoomOut size={16}/></button>
            <span className="waterfall-zoom" aria-live="polite">{zoom}×</span>
            <button aria-label="Zoom in" title="Zoom in" disabled={zoom >= 16} onClick={() => setZoom(value => Math.min(16, value * 2))}><ZoomIn size={16}/></button>
            <button aria-label="Fit to trace" title="Fit to trace" onClick={() => {setZoom(1); viewport.current?.scrollTo({left:0, top:0});}}><ScanLine size={16}/></button>
          </div>
          <div className="waterfall-group waterfall-hierarchy-controls" role="group" aria-label="Span hierarchy">
            <button aria-label="Expand all" title="Expand all" onClick={() => hideBranches(false)}><ChevronsDown size={16}/></button>
            <button aria-label="Collapse all" title="Collapse all" onClick={() => hideBranches(true)}><ChevronsUp size={16}/></button>
          </div>
          <button className="waterfall-columns" aria-label="Timing columns" title="Toggle timing columns" aria-pressed={extra} onClick={() => setExtra(value => !value)}><Columns3 size={16}/></button>
          <button aria-label={full ? "Exit fullscreen" : "Fullscreen"} title={full ? "Exit fullscreen" : "Fullscreen"} aria-pressed={full} onClick={() => setFull(value => !value)}>{full ? <Minimize size={16}/> : <Maximize size={16}/>}</button>
          <details className="waterfall-overflow">
            <summary aria-label="More waterfall controls" title="More waterfall controls"><Ellipsis size={17}/></summary>
            <div>
              <button onClick={() => hideBranches(false)}>Expand all</button>
              <button onClick={() => hideBranches(true)}>Collapse all</button>
              <button aria-pressed={extra} onClick={() => setExtra(value => !value)}>Timing columns</button>
            </div>
          </details>
        </div>
        <ul className="timeline-legend" aria-label="Service colors">{services.map(name => <li key={name}><i style={{background:palette.get(name)}}/>{name}</li>)}</ul>
        <p className="waterfall-scroll-hint">Scroll sideways to see durations and the timeline.</p>
        <div className={`timing-scroll${extra ? " with-offsets" : ""}`} ref={viewport} tabIndex={0} aria-label="Scrollable span timeline">
          <div style={{ minWidth: "calc(var(--waterfall-fixed) + " + (timelineWidth + (extra ? 110 : 0)) + "px)" }}>
            <div className="timing-row timing-ruler">
              <span aria-hidden="true"/><strong>Operation</strong><strong>Duration</strong>{extra && <strong>Start / end</strong>}
              <div className="ruler">{ticks.map(step =>
                <small key={String(step)} style={{left:`${percent(step)}%`}}>{step === 0n ? "0 ms" : durationLabel(step)}</small>)}</div>
            </div>
            {rows.map(({id, depth, parent}, index) => {
              const entry = timing.timings.get(id)!;
              const {span} = entry;
              const left = percent(entry.startOffset), width = percent(entry.inclusive);
              return <div key={id} className={`timing-row${selected?.span_id === id ? " timing-selected" : ""}${marked.has(id) ? " critical-span" : ""}`}>
                <div className="waterfall-tree" title={parent ? `Depth ${depth} · Parent ${timing.byId.get(parent)?.operation ?? "unavailable"}` : "Root branch"}>
                  {parent && <svg aria-hidden="true" viewBox="0 0 70 100" preserveAspectRatio="none">
                    <path d={connector(id, depth, parent)} vectorEffect="non-scaling-stroke"/>
                  </svg>}
                  {entry.children.length > 0 && <button aria-label={closed.has(id) && !opened.has(id) ? "Expand children" : "Collapse children"}
                    aria-expanded={!closed.has(id) || opened.has(id)} onClick={() => {
                      const next = new Set(closed);
                      if (next.has(id) && !opened.has(id)) next.delete(id);
                      else {
                        next.add(id);
                        if (opened.has(id)) onSelect(span);
                      }
                      setClosed(next);
                    }}>{closed.has(id) && !opened.has(id) ? "+" : "−"}</button>}
                </div>
                <div className="timing-operation">
                  <button data-index={index} title={span.operation + " · " + span.service} aria-pressed={selected?.span_id === id} onClick={() => onSelect(span)}
                    onKeyDown={event => {
                      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
                      event.preventDefault();
                      const next = index + (event.key === "ArrowDown" ? 1 : -1);
                      viewport.current?.querySelector<HTMLButtonElement>(`[data-index="${next}"]`)?.focus();
                    }}>
                    <span>{span.operation}</span>
                    <small className="waterfall-metadata">
                      <span className="waterfall-service"><i style={{background:palette.get(span.service)}}/>{span.service}</span>
                      <span className="waterfall-kind">{span.kind?.toUpperCase() || "—"}</span>
                      {span.http_status && <span>HTTP {span.http_status}</span>}
                      {Boolean(span.failed) && <span className="failed waterfall-failure">Failed</span>}
                      {entry.parallel && <span className="waterfall-parallel" title="Overlapping children"><GitFork size={13} aria-hidden="true"/> <span>Parallel</span></span>}
                    </small>
                  </button>
                </div>
                <div className="timing-numbers"><Duration value={entry.inclusive}/>{extra && <small>Exclusive <Duration value={entry.exclusive}/></small>}</div>
                {extra && <div className="timing-numbers"><Duration value={entry.startOffset}/><br/><Duration value={entry.endOffset}/></div>}
                <div className="timing-track" style={{backgroundImage:gridBackground}} title={`${span.operation} · ${ms(entry.inclusive)} inclusive · ${ms(entry.exclusive)} exclusive`}>
                  {entry.range && (width > 0 ?
                    <div className={`timing-bar${span.failed ? " timing-failed" : ""}`}
                      style={{left:`${left}%`, width:`${width}%`, backgroundColor:palette.get(span.service)}}><span>{durationLabel(entry.inclusive)}</span></div> :
                    <div className="timing-marker" aria-label="Zero duration marker" style={{left:`${left}%`, backgroundColor:palette.get(span.service)}}/>)}
                </div>
              </div>;
            })}
          </div>
        </div>
      </> : <>
        <div className="controls timing-controls">
          <input aria-label="Search spans" placeholder="Search spans" value={search} onChange={event => setSearch(event.target.value)}/>
          <select aria-label="Filter spans by service" value={service} onChange={event => setService(event.target.value)}>
            <option value="">All services</option>{services.map(name => <option key={name}>{name}</option>)}
          </select>
          <label><input type="checkbox" checked={errorsOnly} onChange={event => setErrorsOnly(event.target.checked)}/> Errors only</label>
        </div>
        <label className="timing-table-toggle"><input type="checkbox" checked={relationships} onChange={event => {
          setRelationships(event.target.checked);
          if (!event.target.checked && sort.column >= 10) setSort({column:3, descending:false});
        }}/> Show timing relationships</label>
        <div className="timing-scroll">
          <table><thead><tr>{columns.map((label, index) =>
            <th key={label} aria-sort={sort.column === index ? (sort.descending ? "descending" : "ascending") : "none"}>
              <button onClick={() => setSort({column:index, descending:sort.column === index && !sort.descending})}>{label}</button>
            </th>)}</tr></thead>
          <tbody>{filtered.map(entry => <tr key={entry.span.span_id} className={entry.span.span_id === selected?.span_id ? "timing-selected" : ""}>
            <td>{entry.span.service}</td><td><button onClick={() => onSelect(entry.span)}>{entry.span.operation}</button></td>
            <td>{entry.span.kind?.toUpperCase() || "Unavailable"}</td>
            <td>{absoluteTime(entry.range?.start ?? null, utc)}</td><td>{absoluteTime(entry.range?.end ?? null, utc)}</td>
            <td>{ms(entry.startOffset)}</td><td>{ms(entry.endOffset)}</td><td>{ms(entry.inclusive)}</td><td>{ms(entry.exclusive)}</td>
            <td>{entry.span.failed ? "Failed" : "No error recorded"}</td>
            {relationships && <><td>{ms(entry.parentDelay)}</td><td>{ms(entry.gap)}</td><td>{ms(entry.overlap)}</td></>}
          </tr>)}</tbody></table>
        </div>
        {!filtered.length && <p>No spans match the filters.</p>}
      </>}
    </section>
    {timing.parallel > 0 && <details className="panel breakdown-panel">
      <summary>Parallel execution · {timing.parallel} {timing.parallel === 1 ? "parent" : "parents"}</summary>
      <p>Recorded sibling intervals overlap in the same trace envelope. These intervals show concurrency. Blocking and network latency require additional evidence.</p>
      <div className="table"><table><thead><tr><th>Parent</th><th>Branch</th><th>Start</th><th>End</th><th>Overlap with earlier sibling</th></tr></thead>
      <tbody>{[...timing.timings.values()].filter(entry => entry.parallel).flatMap(parent => parent.children.map(span => {
        const branch = timing.timings.get(span.span_id)!;
        return <tr key={span.span_id}><td>{parent.span.operation}</td><td><button onClick={() => onSelect(span)}>{span.service} · {span.operation}</button></td>
          <td><Duration value={branch.startOffset}/></td><td><Duration value={branch.endOffset}/></td><td><Duration value={branch.overlap}/></td></tr>;
      }))}</tbody></table></div>
    </details>}
    {picked && <SpanInspector onDismiss={onDismiss} key={picked.span.span_id} entry={picked} timing={timing} traceId={traceId} utc={utc} onSelect={onSelect}/>}
    <ExecutionBreakdown timing={timing} onSelect={onSelect}/>
  </div>;
}
