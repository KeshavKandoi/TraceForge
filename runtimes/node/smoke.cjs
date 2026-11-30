const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const http = require("node:http");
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

async function requestApp(dsn) {
  const env = { ...process.env };
  delete env.TRACEFORGE_DSN;
  if (dsn) env.TRACEFORGE_DSN = dsn;
  const app = spawn(process.execPath, ["-e", appSource], {
    env, stdio: ["ignore", "pipe", "inherit"],
  });
  try {
    const port = await Promise.race([
      once(app.stdout, "data").then(([data]) => Number(data.toString().trim())),
      once(app, "exit").then(([code]) => { throw new Error(`Fixture exited with code ${code}`); }),
    ]);
    assert.ok(port > 0);
    for (const [path, status] of [["/ok?secret=private-test-value", 200], ["/failed", 500]]) {
      const response = await fetch(`http://127.0.0.1:${port}${path}`);
      assert.equal(response.status, status);
      assert.equal(await response.text(), "fixture");
    }
    for (let attempt = 0; attempt < 25; attempt++) {
      if (batches.length) break;
      await delay(100);
    }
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
    response.writeHead(200, { "Content-Type": "application/x-protobuf" }).end();
  });
  await new Promise(resolve => receiver.listen(8000, "127.0.0.1", resolve));
  try {
    await requestApp();
    assert.equal(batches.length, 0, "An unset DSN should produce no telemetry");
    await requestApp(`http://127.0.0.1:8000/v1/traces#${key}`);
    assert.ok(batches.length, "An app with a DSN should export spans");
    const { path, headers, body } = batches[0];
    assert.equal(path, "/v1/traces");
    assert.equal(headers.authorization, `Bearer ${key}`);
    assert.equal(headers["content-type"], "application/x-protobuf");
    assert.equal(headers["content-encoding"], undefined);
    assert.ok(body.includes("HTTP GET"));
    assert.ok(body.includes("http.status_code") || body.includes("http.response.status_code"));
    assert.ok(!body.includes("private-test-value"));
    console.log("Unchanged Node app returned 200 and 500. DSN enabled authenticated protobuf export; no DSN left it off.");
  } finally {
    receiver.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
