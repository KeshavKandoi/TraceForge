const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const path = require("node:path");
const ts = require("../apps/web/node_modules/typescript");

const source = readFileSync(path.join(__dirname, "../apps/web/app/workspace/trace-timing.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
const timingModule = { exports: {} };
new Function("exports", compiled.outputText)(timingModule.exports);
const { traceTiming, absoluteTime, ms } = timingModule.exports;
const epoch = 1796100000123456789n;
const span = (id, parent, start, end) => ({
  span_id:id, parent_id:parent, service:id, operation:"test", failed:false,
  start_ns:String(epoch+BigInt(start)*1000000n), end_ns:String(epoch+BigInt(end)*1000000n),
});

test("nested union coverage, sequential gaps, parallel overlap and exact offsets", () => {
  const trace = traceTiming([
    span("late", "root", 75, 90), span("nested", "first", 15, 30), span("root", "", 0, 100),
    span("parallel", "root", 20, 62), span("first", "root", 10, 50),
  ]);
  assert.equal(trace.duration, 100000000n);
  assert.equal(trace.timings.get("root").coverage, 67000000n);
  assert.equal(trace.timings.get("root").exclusive, 33000000n);
  assert.equal(trace.timings.get("first").exclusive, 25000000n);
  assert.equal(trace.timings.get("parallel").overlap, 30000000n);
  assert.equal(trace.timings.get("parallel").gap, null);
  assert.equal(trace.timings.get("late").gap, 13000000n);
  assert.equal(trace.timings.get("nested").parentDelay, 5000000n);
  assert.equal(trace.timings.get("root").before, 10000000n);
  assert.equal(trace.timings.get("root").after, 10000000n);
  assert.equal(trace.parallel, 1);
  assert.match(absoluteTime(trace.start, true), /\.123456789 UTC$/);
  assert.equal(ms(1n), "1 ns");
  assert.equal(ms(999999999n), "1000 ms");
  assert.equal(ms(-1234567n), "−1.235 ms");
});

test("orphan spans, multiple roots, partial and out-of-envelope child timing", () => {
  const trace = traceTiming([
    span("root", "", 2, 10), span("skew", "root", 0, 13), span("other", "", 0, 20),
    span("orphan", "unknown", 9, 15), span("zero", "other", 5, 5), span("invalid", "root", 20, 3),
  ], true);
  assert.equal(trace.duration, 20000000n);
  assert.equal(trace.missing, 1);
  assert.equal(trace.roots.length, 2);
  assert.equal(trace.skew, 1);
  assert.equal(trace.invalid, 1);
  assert.equal(trace.truncated, true);
  assert.equal(trace.timings.get("root").exclusive, 0n);
  assert.equal(trace.timings.get("skew").parentDelay, -2000000n);
  assert.equal(trace.timings.get("zero").inclusive, 0n);
  assert.equal(trace.timings.get("invalid").exclusive, null);
});

test("large and cyclic traces traverse without losing rows or exhausting the stack", () => {
  const spans = Array.from({length:4998}, (_, i) => span(String(i), i ? String(i-1) : "", 0, 1));
  spans.push(span("cycle1", "cycle2", 0, 1), span("cycle2", "cycle1", 0, 1));
  const trace = traceTiming(spans);
  assert.equal(trace.hierarchy.length, 5000);
  assert.equal(trace.disconnected, 2);
  assert.equal(trace.duration, 1000000n);
});

test("compact numbers preserve small nonzero spans and ruler ticks are bounded", () => {
  const { durationLabel, timelineTicks, compactTimestamp } = timingModule.exports;
  assert.equal(durationLabel(1n), "1 ns");
  assert.equal(durationLabel(612708n), "612.708 µs");
  assert.equal(durationLabel(1506014417n), "1.506 s");
  assert.deepEqual(timelineTicks(0n, 430), [0n]);
  assert.deepEqual(timelineTicks(1506014417n, 600), [0n, 500000000n, 1000000000n, 1500000000n]);
  assert.match(compactTimestamp(epoch, true), /\.123.*UTC/);
});
