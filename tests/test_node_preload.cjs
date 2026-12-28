const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { mkdtempSync, mkdirSync, rmSync, writeFileSync, copyFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { dirname, join, resolve } = require("node:path");
const { test } = require("node:test");

const runtime = resolve(__dirname, "../runtimes/node");
const preload = join(runtime, "preload.cjs");
const dsn = `http://127.0.0.1:8000/v1/traces#${"k".repeat(48)}`;

function run(cwd, script, overrides = {}, options = `--require="${preload}"`, flag = "-e") {
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    !/^(NODE_OPTIONS|OTEL_|TRACEFORGE_|NEXT_RUNTIME|__NEXT_PRIVATE_STANDALONE_CONFIG|npm_lifecycle_event)/.test(key)));
  const result = spawnSync(process.execPath, [flag, script], {
    cwd, env: { ...env, NODE_OPTIONS: options, NODE_PATH: join(runtime, "node_modules"), ...overrides },
    encoding: "utf8", timeout: 10_000,
  });
  assert.equal(result.status, 0, result.stderr);
  assert.ok(!result.stderr.includes(dsn));
  return result;
}

test("direct eval in a Next checkout starts the Node provider while print and lifecycle probes stay quiet", () => {
  const directory = mkdtempSync(join(tmpdir(), "traceforge-next-eval-"));
  try {
    const next = join(directory, "node_modules", "next");
    mkdirSync(next, { recursive: true });
    writeFileSync(join(next, "package.json"), '{"name":"next"}');
    const env = { TRACEFORGE_DSN: dsn, TRACEFORGE_LOG_EXPORTS: "1" };
    assert.match(run(directory, "", env).stderr, /HTTP tracing enabled \(Node\.js provider\)/);
    const printed = run(directory, "JSON.stringify({ clean: true })", env, undefined, "-p");
    assert.deepEqual(JSON.parse(printed.stdout), { clean: true });
    assert.equal(printed.stderr, "");
    assert.equal(run(directory, "", { ...env, npm_lifecycle_event: "build" }).stderr, "");
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});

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

test("only the Next tracing module resolves to Sentry's older OpenTelemetry API", {
  skip: typeof require("node:module").registerHooks !== "function",
}, () => {
  const directory = mkdtempSync(join(tmpdir(), "traceforge-next-api-"));
  function fixture(path, contents) {
    const target = join(directory, path);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, contents);
    return target;
  }
  try {
    fixture("instrumentation.js", "");
    fixture("node_modules/next/package.json", '{"name":"next","version":"16.4.6"}');
    fixture("node_modules/next/node_modules/@opentelemetry/api/package.json", '{"name":"@opentelemetry/api","version":"1.10.0"}');
    fixture("node_modules/next/node_modules/@opentelemetry/api/index.js", 'module.exports = "newer API";');
    fixture("node_modules/@sentry/nextjs/index.js", "");
    fixture("node_modules/@sentry/node/index.js", "");
    fixture("node_modules/@sentry/node/node_modules/@opentelemetry/api/package.json", '{"name":"@opentelemetry/api","version":"1.9.1"}');
    fixture("node_modules/@sentry/node/node_modules/@opentelemetry/api/index.js", 'module.exports = "older API";');
    fixture("node_modules/next/dist/server/lib/trace/tracer.js", 'module.exports = require("@opentelemetry/api");');
    const entry = fixture("node_modules/next/dist/bin/next", `
      const tracingApi = require("../server/lib/trace/tracer");
      const originalApi = require("@opentelemetry/api");
      console.log(JSON.stringify({ tracingApi, originalApi }));
    `);
    const result = spawnSync(process.execPath, [entry, "start"], {
      cwd: directory,
      env: { PATH: process.env.PATH, NODE_OPTIONS: `--require="${preload}"`, TRACEFORGE_DSN: dsn, TRACEFORGE_LOG_EXPORTS: "1" },
      encoding: "utf8", timeout: 10_000,
    });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stderr, /Sentry-compatible OpenTelemetry API 1\.9\.1/);
    assert.deepEqual(JSON.parse(result.stdout), { tracingApi: "older API", originalApi: "newer API" });
  } finally {
    rmSync(directory, { recursive: true, force: true });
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
    const configured = run(directory, `
      const assert = require("node:assert/strict");
      const { propagation, trace } = require("@opentelemetry/api");
      const propagator = { inject() {}, extract(ctx) { return ctx; }, fields() { return ["fixture"]; } };
      assert.ok(propagation.setGlobalPropagator(propagator));
      require(${JSON.stringify(preload)});
      assert.deepEqual(propagation.fields(), ["fixture"]);
      assert.equal(trace.getTracer("fixture").startSpan("fixture").isRecording(), false);
    `, { TRACEFORGE_DSN: dsn }, "");
    assert.match(configured.stderr, /tracing globals configured/);
  } finally {
    rmSync(directory, { recursive: true });
  }
});

test("symlinked package under --preserve-symlinks resolves its own OpenTelemetry dependencies", () => {
  const directory = mkdtempSync(join(tmpdir(), "traceforge-symlink-preload-"));
  try {
    const link = join(directory, "node_modules", "@traceforge-cloud", "node");
    mkdirSync(dirname(link), { recursive: true });
    require("node:fs").symlinkSync(runtime, link, "dir");
    const result = spawnSync(process.execPath, [
      "--preserve-symlinks",
      "--require", join(link, "preload.cjs"),
      "-e", 'console.log(JSON.stringify({ ok: true }))',
    ], {
      cwd: directory,
      env: {
        PATH: process.env.PATH,
        TRACEFORGE_DSN: dsn,
        TRACEFORGE_LOG_EXPORTS: "1",
      },
      encoding: "utf8",
      timeout: 10_000,
    });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), { ok: true });
    assert.match(result.stderr, /HTTP tracing enabled \(Node\.js provider\)/);
    assert.doesNotMatch(result.stderr, /runtime initialization failed/);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});
