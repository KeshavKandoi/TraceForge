const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { mkdtempSync, rmSync, writeFileSync, copyFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { test } = require("node:test");

const runtime = resolve(__dirname, "../runtimes/node");
const preload = join(runtime, "preload.cjs");
const dsn = `http://127.0.0.1:8000/v1/traces#${"k".repeat(48)}`;

function run(cwd, script, overrides = {}, options = `--require="${preload}"`) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    !/^(NODE_OPTIONS|OTEL_|TRACEFORGE_|NEXT_RUNTIME|__NEXT_PRIVATE_STANDALONE_CONFIG)/.test(key)));
  const result = spawnSync(process.execPath, ["-e", script], {
    cwd, env: { ...env, NODE_OPTIONS: options, NODE_PATH: join(runtime, "node_modules"), ...overrides },
    encoding: "utf8", timeout: 10_000,
  });
  assert.equal(result.status, 0, result.stderr);
  assert.ok(!result.stderr.includes(dsn));
  return result;
}

test("preload reads local settings but keeps inherited values and subprocess stdout clean", () => {
  const directory = mkdtempSync(join(tmpdir(), "traceforge-preload-"));
  try {
    writeFileSync(join(directory, ".env"), `TRACEFORGE_DSN="${dsn}"\nOTEL_SERVICE_NAME=dotenv\nTRACEFORGE_LOG_EXPORTS=1\nNODE_OPTIONS="--env-file=invalid"\n`);
    const result = run(directory, `
      const child = require("node:child_process").execFileSync(process.execPath,
        ["-e", 'console.log(JSON.stringify({ service: process.env.OTEL_SERVICE_NAME }))']);
      process.stdout.write(child);
    `, { OTEL_SERVICE_NAME: "inherited" });
    assert.deepEqual(JSON.parse(result.stdout), { service: "inherited" });
    assert.match(result.stderr, /HTTP tracing enabled/);
    const disabled = run(directory, "console.log(JSON.stringify({ok: true}))", { TRACEFORGE_DSN: "" });
    assert.deepEqual(JSON.parse(disabled.stdout), { ok: true });
    assert.match(disabled.stderr, /Set TRACEFORGE_DSN/);
    const standalone = run(directory, `
      require(${JSON.stringify(preload)});
      console.log(JSON.stringify({ service: process.env.OTEL_SERVICE_NAME ?? null }));
    `, {
      __NEXT_PRIVATE_STANDALONE_CONFIG: "{}",
      TRACEFORGE_DSN: dsn,
      TRACEFORGE_LOG_EXPORTS: "1",
    }, "");
    assert.deepEqual(JSON.parse(standalone.stdout), { service: null });
    assert.match(standalone.stderr, /HTTP tracing enabled/);
    const invalid = run(directory, "", { TRACEFORGE_DSN: "invalid-private-dsn" });
    assert.match(invalid.stderr, /HTTP tracing disabled/);
    assert.doesNotMatch(invalid.stderr, /invalid-private-dsn/);
  } finally {
    rmSync(directory, { recursive: true });
  }
});

test("two copies share one initialization and yield to a pre-registered provider", () => {
  const directory = mkdtempSync(join(tmpdir(), "traceforge-duplicates-"));
  try {
    const duplicate = join(directory, "duplicate.cjs");
    copyFileSync(preload, duplicate);
    const result = run(directory, `require(${JSON.stringify(duplicate)})`, {
      TRACEFORGE_DSN: dsn, TRACEFORGE_LOG_EXPORTS: "1", OTEL_LOGS_EXPORTER: "console", OTEL_LOG_LEVEL: "debug",
    });
    assert.equal((result.stderr.match(/tracing enabled/g) || []).length, 1);
    assert.equal(result.stdout, "");
    const existing = run(directory, `
      const assert = require("node:assert/strict");
      const { trace } = require("@opentelemetry/api");
      const { TracerProvider } = require("@opentelemetry/sdk-trace");
      trace.setGlobalTracerProvider(new TracerProvider());
      const tracer = trace.getTracer("fixture");
      require(${JSON.stringify(preload)});
      assert.equal(trace.getTracer("fixture"), tracer);
    `, { TRACEFORGE_DSN: dsn }, "");
    assert.match(existing.stderr, /Existing OpenTelemetry provider/);
    assert.equal(existing.stdout, "");
    const legacyApi = resolve(__dirname, "../apps/web/node_modules/next/dist/compiled/@opentelemetry/api");
    const legacy = run(directory, `
      const assert = require("node:assert/strict");
      const { trace } = require(${JSON.stringify(legacyApi)});
      const tracer = {};
      trace.setGlobalTracerProvider({ getTracer: () => tracer });
      require(${JSON.stringify(preload)});
      assert.equal(trace.getTracer("fixture"), tracer);
    `, { TRACEFORGE_DSN: dsn }, "");
    assert.match(legacy.stderr, /Existing OpenTelemetry provider/);
    assert.equal(legacy.stdout, "");
  } finally {
    rmSync(directory, { recursive: true });
  }
});
