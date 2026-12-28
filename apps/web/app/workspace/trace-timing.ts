export type OperationContext = {
  span_name?: string | null;
  operation_category?: string | null;
  operation_source?: "automatic" | "explicit" | "recorded" | null;
  route?: string | null;
  destination?: string | null;
  http_status?: number | null;
  http_method?: string | null;
  handler?: string | null;
  operation_outcome?: string | null;
  business_outcome?: string | null;
  framework_operation?: string | null;
};

export type Span = OperationContext & {
  span_id: string; parent_id: string; service: string; operation: string; kind?: string;
  start_ns: string; end_ns: string; duration_ms: number; failed: boolean;
  attributes?: Record<string, string>; event_names?: string[]; event_times?: string[];
  event_attributes?: Record<string, string>[];
  link_traces?: string[]; link_spans?: string[];
};

export type Detail = {
  evidence?: {
    span_id: string; score: number; path: string[];
    support: string[]; against: string[]; missing: string[];
    checks?: { rule: string; inspect: string; alternative: string; verify: string }[];
    errors: Record<string, { kind: string; frames: string[]; count: number }>;
  }[];
 trace_id: string; spans: Span[]; truncated: boolean };
type Interval = { start: bigint; end: bigint };
const min = (a: bigint, b: bigint) => a < b ? a : b;
const max = (a: bigint, b: bigint) => a > b ? a : b;
const compare = (a: bigint, b: bigint) => a < b ? -1 : a > b ? 1 : 0;

function interval(span: Span): Interval | null {
  if (!/^-?\d+$/.test(span.start_ns) || !/^-?\d+$/.test(span.end_ns)) return null;
  const start = BigInt(span.start_ns), end = BigInt(span.end_ns);
  return end >= start ? { start, end } : null;
}

export function union(intervals: Interval[]) {
  const ordered = [...intervals].sort((a, b) => compare(a.start, b.start));
  let previous: bigint | undefined;
  let coverage = 0n;
  for (const entry of ordered) {
    coverage += max(0n, entry.end - max(entry.start, previous ?? entry.start));
    previous = max(entry.end, previous ?? entry.end);
  }
  return { coverage, first: ordered[0]?.start, last: previous };
}

export function traceTiming(spans: Span[], truncated = false) {
  const byId = new Map(spans.map(span => [span.span_id, span]));
  const ranges = new Map(spans.map(span => [span.span_id, interval(span)]));
  const children = new Map<string, Span[]>();
  const roots: Span[] = [], hierarchyRoots: Span[] = [];
  let missing = 0, skew = 0, invalid = 0;
  let start: bigint | null = null, end: bigint | null = null;
  for (const span of spans) {
    const range = ranges.get(span.span_id);
    if (range) {
      start = start == null ? range.start : min(start, range.start);
      end = end == null ? range.end : max(end, range.end);
    } else invalid++;
    if (!span.parent_id) roots.push(span);
    const parent = byId.get(span.parent_id);
    if (!parent) {
      hierarchyRoots.push(span);
      if (span.parent_id) missing++;
      continue;
    }
    const parentRange = ranges.get(parent.span_id);
    if (range && parentRange && (range.start < parentRange.start || range.end > parentRange.end)) skew++;
    const list = children.get(parent.span_id) ?? [];
    list.push(span);
    children.set(parent.span_id, list);
  }
  const duration = start == null || end == null ? null : end - start;
  const previous = new Map<string, Span>();
  for (const list of children.values()) {
    list.sort((a, b) => compare(ranges.get(a.span_id)?.start ?? 0n, ranges.get(b.span_id)?.start ?? 0n));
    let latest: Span | undefined;
    for (const span of list) {
      if (latest) previous.set(span.span_id, latest);
      const candidate = ranges.get(span.span_id);
      const latestRange = latest && ranges.get(latest.span_id);
      if (candidate && (!latestRange || candidate.end > latestRange.end)) latest = span;
    }
  }
  const entries = spans.map(span => {
    const range = ranges.get(span.span_id);
    const list = children.get(span.span_id) ?? [];
    const parent = ranges.get(span.parent_id);
    const sibling = previous.get(span.span_id);
    const siblingRange = sibling && ranges.get(sibling.span_id);
    const intervals = range ? list.flatMap(child => {
      const childRange = ranges.get(child.span_id);
      if (!childRange) return [];
      const left = max(range.start, childRange.start), right = min(range.end, childRange.end);
      return right > left ? [{ start: left, end: right }] : [];
    }) : [];
    const { coverage, first, last } = union(intervals);
    const inclusive = range ? range.end - range.start : null;
    const overlap = range && siblingRange ? max(0n, min(range.end, siblingRange.end) - max(range.start, siblingRange.start)) : null;
    return {
      span, range, children: list, sibling, overlap,
      parentDelay: range && parent ? range.start - parent.start : null,
      gap: range && siblingRange && siblingRange.end <= range.start ? range.start - siblingRange.end : null,
      startOffset: range && start !== null ? range.start - start : null,
      endOffset: range && start !== null ? range.end - start : null,
      inclusive, exclusive: inclusive === null ? null : inclusive - coverage,
      coverage: range ? coverage : null,
      before: range && first !== undefined ? first - range.start : null,
      after: range && last !== undefined ? range.end - last : null,
      parallel: intervals.reduce((total, child) => total + child.end - child.start, 0n) > coverage,
    };
  });
  const visited = new Set<string>();
  const hierarchy: { id: string; depth: number; parent?: string }[] = [];
  const walk = (root: Span) => {
    const pending: typeof hierarchy = [{ id: root.span_id, depth: 0 }];
    while (pending.length) {
      const item = pending.pop()!;
      if (visited.has(item.id)) continue;
      visited.add(item.id);
      hierarchy.push(item);
      const descendants = children.get(item.id) ?? [];
      for (let i = descendants.length - 1; i >= 0; i--) {
        pending.push({ id: descendants[i].span_id, depth: item.depth + 1, parent: item.id });
      }
    }
  };
  hierarchyRoots.forEach(walk);
  const disconnected = spans.length - visited.size;
  spans.forEach(walk);
  return {
    start, end, duration, roots, missing, skew, invalid, disconnected, truncated, byId, hierarchy,
    parallel: entries.filter(entry => entry.parallel).length,
    timings: new Map(entries.map(entry => [entry.span.span_id, entry])),
  };
}

export type TraceTiming = ReturnType<typeof traceTiming>;
export type SpanTiming = NonNullable<ReturnType<TraceTiming["timings"]["get"]>>;

export function ms(ns: bigint | null) {
  if (ns === null) return "Unavailable";
  const absolute = ns < 0n ? -ns : ns;
  if (absolute > 0n && absolute < 1000n) return durationLabel(ns);
  const micros = (absolute + 500n) / 1000n;
  const fraction = (micros % 1000n).toString().padStart(3, "0").replace(/0+$/, "");
  return `${ns < 0n ? "−" : ""}${micros / 1000n}${fraction ? "." + fraction : ""} ms`;
}

export function absoluteTime(ns: bigint | null, utc: boolean) {
  if (ns === null) return "Unavailable";
  const fraction = ((ns % 1000000000n) + 1000000000n) % 1000000000n;
  const date = new Date(Number((ns - fraction) / 1000000n));
  if (Number.isNaN(date.valueOf())) return "Unavailable";
  const exact = fraction.toString().padStart(9, "0");
  if (utc) return `${date.toISOString().slice(0, 19).replace("T", " ")}.${exact} UTC`;
  return `${date.toLocaleString(undefined, {year:"numeric", month:"short", day:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit", hourCycle:"h23"})}.${exact} local`;
}

export function durationLabel(ns: bigint | null) {
  if (ns === null) return "Unavailable";
  const magnitude = ns < 0n ? -ns : ns;
  if (magnitude < 1000n) return `${ns} ns`;
  const [divisor, unit] = magnitude >= 1000000000n ? [1e9, "s"] :
    magnitude >= 1000000n ? [1e6, "ms"] : [1000, "µs"];
  return `${Number((Number(ns) / divisor).toFixed(3))} ${unit}`;
}

export function timelineTicks(duration: bigint | null, width: number) {
  if (!duration || duration < 1n) return [0n];
  const target = Number(duration) / Math.max(1, Math.floor(width / 96));
  const scale = 10 ** Math.floor(Math.log10(Math.max(1, target)));
  const step = BigInt(Math.round(([1, 2, 5, 10].find(value => value * scale >= target) ?? 10) * scale));
  const ticks = [];
  for (let offset = 0n; offset <= duration; offset += step) ticks.push(offset);
  return ticks;
}

export function compactTimestamp(ns: bigint, utc: boolean) {
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
    second: "2-digit", fractionalSecondDigits: 3, timeZoneName: "short",
    ...(utc && {timeZone:"UTC"}),
  }).format(new Date(Number(ns / 1000000n)));
}


export function operationOutcome(outcome: string | null | undefined, failed: boolean, httpStatus?: number | null) {
  switch (outcome) {
    case "failed": return "Failed";
    case "accepted": return "Accepted";
    case "redirected": return "Redirected";
    case "not_modified": return "Not modified";
    case "http_3xx": return "HTTP 3xx";
    case "http_ok": return "HTTP succeeded";
    case "completed": return "Completed";
    case "execution_completed": return "Execution completed";
    case "cancelled": return "Cancelled";
    default:
      if (failed) return "Trace contains errors";
      if (httpStatus === 202) return "Accepted";
      if (httpStatus != null && httpStatus >= 200 && httpStatus < 300) return "HTTP succeeded";
      return "Outcome unconfirmed";
  }
}
