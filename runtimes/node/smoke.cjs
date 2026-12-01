const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const http = require("node:http");
const { mkdtemp, mkdir, copyFile, symlink, writeFile, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");

const key = "traceforge-runtime-test-key-00000000";
const batches = [];
const appSource = `
  const http = require("node:http");
  const server = http.createServer((req, res) => {
    res.writeHead(req.url.startsWith("/failed") ? 500 : 200);
    res.end("fixture");
  });
  server.listen(0, "127.0.0.1", () => console.log(server.address().port));
`;

async function requestApp(dsn, expectedLog, terminateEarly = false, projectDirectory) {
  const env = { ...process.env };
  delete env.TRACEFORGE_DSN;
  if (dsn) env.TRACEFORGE_DSN = dsn;
  env.TRACEFORGE_LOG_EXPORTS = "1";
  if (projectDirectory) {
    delete env.NODE_OPTIONS;
    delete env.TRACEFORGE_LOG_EXPORTS;
    delete env.OTEL_SERVICE_NAME;
  }
  const args = [...(projectDirectory ? ["--env-file=.env"] : []), "-e", appSource];
  const app = spawn(process.execPath, args, {
    env, cwd: projectDirectory, stdio: ["ignore", "pipe", "pipe"],
  });
  let logs = "";
  for (const stream of [app.stdout, app.stderr]) stream.on("data", value => { logs += value; });
  const lines = require("node:readline").createInterface({ input: app.stdout });
  try {
    const port = await Promise.race([
      (async () => {
        for await (const line of lines) {
          if (/^\d+$/.test(line)) return Number(line);
        }
      })(),
      once(app, "exit").then(([code]) => { throw new Error(`Fixture exited with code ${code}`); }),
    ]);
    assert.ok(port > 0);
    for (const [path, status] of [["/ok?secret=private-test-value", 200], ["/failed", 500]]) {
      const response = await fetch(`http://127.0.0.1:${port}${path}`);
      assert.equal(response.status, status);
      assert.equal(await response.text(), "fixture");
    }
    if (terminateEarly) app.kill("SIGTERM");
    for (let attempt = 0; attempt < 25; attempt++) {
      if (expectedLog && logs.includes(expectedLog)) break;
      await delay(100);
    }
    if (expectedLog) assert.ok(logs.includes(expectedLog), logs);
    assert.ok(!logs.includes(key));
    assert.ok(!logs.includes("private-receiver-error"));
  } finally {
    if (app.exitCode === null && app.signalCode === null) {
      app.kill();
      await once(app, "exit");
    }
  }
}

async function main() {
  const receiver = http.createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    batches.push({ path: request.url, headers: request.headers, body: Buffer.concat(chunks) });
    switch (request.headers.authorization?.slice(-1)) {
      case "p":
        // ExportTraceServiceResponse.partial_success.rejected_spans = 1.
        response.writeHead(200, { "Content-Type": "application/x-protobuf" }).end(Buffer.from([10, 2, 8, 1]));
        break;
      case "h":
        response.writeHead(200, { "Content-Type": "text/html" }).end("private-receiver-error");
        break;
      case "s":
        response.writeHead(200, {
          "Content-Type": "application/x-protobuf",
          "X-TraceForge-Ingestion-Mode": "lite",
          "X-TraceForge-Decoded-Spans": "2",
          "X-TraceForge-Stored-Spans": "2",
        }).end();
        break;
      case "z":
        response.writeHead(200, {
          "Content-Type": "application/x-protobuf",
          "X-TraceForge-Ingestion-Mode": "lite",
          "X-TraceForge-Decoded-Spans": "0",
          "X-TraceForge-Stored-Spans": "0",
        }).end();
        break;
      default:
        response.writeHead(200, { "Content-Type": "application/x-protobuf" }).end();
    }
  });
  await new Promise(resolve => receiver.listen(8000, "127.0.0.1", resolve));
  try {
    await requestApp();
    assert.equal(batches.length, 0, "An unset DSN should produce no telemetry");
    const endpoint = "http://127.0.0.1:8000/v1/traces";
    await requestApp(`${endpoint}#${key}`, "storage unverified");
    assert.ok(batches.length, "An app with a DSN should export spans");
    const { path, headers, body } = batches[0];
    assert.equal(path, "/v1/traces");
    assert.equal(headers.authorization, `Bearer ${key}`);
    assert.equal(headers["content-type"], "application/x-protobuf");
    assert.equal(headers["content-encoding"], undefined);
    assert.ok(body.includes("HTTP GET"));
    assert.ok(body.includes("http.status_code") || body.includes("http.response.status_code"));
    assert.ok(!body.includes("private-test-value"));
    await requestApp(`${endpoint}#${key}p`, "OTLP partial rejection");
    await requestApp(`${endpoint}#${key}h`, "unexpected OTLP response content type");
    await requestApp(`${endpoint}#${key}z`, "inconsistent Lite ingestion receipt");
    await requestApp("invalid-private-dsn", "HTTP tracing disabled");
    await requestApp(`${endpoint}#${key}`, "storage unverified", true);
    const projectDirectory = await mkdtemp(join(tmpdir(), "traceforge-node-fixture-"));
    try {
      const runtimeDirectory = join(projectDirectory, ".traceforge");
      await mkdir(runtimeDirectory);
      await copyFile("/opt/traceforge/preload.cjs", join(runtimeDirectory, "preload.cjs"));
      await symlink("/opt/traceforge/node_modules", join(runtimeDirectory, "node_modules"), "dir");
      await writeFile(join(projectDirectory, ".env"), [
        `TRACEFORGE_DSN='${endpoint}#${key}s'`,
        'NODE_OPTIONS="--require=./.traceforge/preload.cjs"',
        "OTEL_SERVICE_NAME=plain-node-fixture",
        "TRACEFORGE_LOG_EXPORTS=1",
        "",
      ].join("\n"), { mode: 0o600 });
      await requestApp(undefined, "storage acknowledged for 2 span(s)", false, projectDirectory);
      assert.ok(batches.at(-1).body.includes("plain-node-fixture"));
    } finally {
      await rm(projectDirectory, { recursive: true, force: true });
    }
    console.log("Unchanged Node app returned 200 and 500. DSN enabled authenticated protobuf export; no DSN left it off.");
  } finally {
    receiver.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
