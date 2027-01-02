const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { createServer } = require("node:http");
const { setTimeout: delay } = require("node:timers/promises");
const { resolve } = require("node:path");
const { test } = require("node:test");

const web = resolve(process.env.TRACEFORGE_TEST_WEB || resolve(__dirname, "../../apps/web"));
const { chromium } = require(resolve(__dirname, "../../apps/web/node_modules/playwright"));
const cookie = "__Host-traceforge-session";
const session = "s".repeat(43);

async function listen(server) {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return server.address().port;
}

test("account submission, outages, reload, and cross-tab revocation", { timeout: 90_000 }, async (t) => {
  const calls = {};
  const timings = {};
  let signedIn = false;
  let failSession = false;
  let stallLogin = false;
  let stallTraces = false;
  let overviewStatus = 200;
  let diagnosticSpan;
  let freshApplicationSpan;
  const probeId = "a".repeat(32);
  const outgoingTraceId = "c".repeat(32);
  const rejectedTraceId = "e".repeat(32);
  const outgoingSpan = {
    span_id: "d".repeat(16), parent_id: "", service: "scheduler", operation: "GitHub · Create Git commit",
    span_name: "POST", operation_source: "automatic", operation_category: "Outgoing HTTP",
    http_status: 201, destination: "api.github.com", route: "/repos/{owner}/{repo}/git/commits",
    kind: "Client", start_ns: "1700000000000000000", end_ns: "1700000000001000000",
    duration_ms: 1, failed: false, link_traces: [probeId], link_spans: ["b".repeat(16)],
  };
  const upstream = createServer(async (req, res) => {
    const path = req.url.split("?")[0].replace("/api/v1/", "");
    calls[path] = (calls[path] || 0) + 1;
    const hasCookie = signedIn && req.headers.cookie === `${cookie}=${session}`;
    const json = (status, body) => {
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(body));
    };
    if (path === "auth/session") {
      return failSession ? json(503, { detail: "Storage unavailable" }) : hasCookie
        ? json(200, { signed_in: true, email: "traceforge@example.test" }) : json(401, {});
    }
    if (path === "auth/logout") {
      signedIn = false;
      res.setHeader("Set-Cookie", `${cookie}=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0`);
      return json(200, { signed_in: false });
    }
    if (path === "integrations/rotate") {
      assert.equal(req.method, "POST");
      assert.ok(hasCookie);
      return json(200, {key: "r".repeat(48)});
    }
    if (req.method === "POST") {
      let body = "";
      for await (const chunk of req) body += chunk;
      const account = JSON.parse(body);
      if (stallLogin && path === "auth/login") return;
      await delay(700);
      if (path === "auth/signup") return json(201, { signed_in: false });
      if (account.password !== "fixture-password") return json(401, { detail: "Invalid email or password" });
      signedIn = true;
      res.setHeader("Set-Cookie", `${cookie}=${session}; Path=/; Secure; HttpOnly; SameSite=Lax`);
      return json(200, { signed_in: true });
    }
    if (!hasCookie) return json(401, {});
    if (path === "overview" && overviewStatus !== 200) return json(overviewStatus, { detail: "Trace storage unavailable" });
    if (path === "overview") return json(200, { summary: { traces: 0, failed_traces: 0, services: 0, p95_ms: null }, recent: [] });
    if (path === "traces" && stallTraces) return;
    if (path === "traces") {
      const query = new URL(req.url, "http://fixture").searchParams;
      if (query.get("service") === "sdk-fixture") return json(200, { items: [
        { trace_id: probeId, start_ns: diagnosticSpan.start_ns },
        ...(freshApplicationSpan ? [{ trace_id: outgoingTraceId, start_ns: freshApplicationSpan.start_ns }] : []),
      ] });
      const matches = query.get("route") === outgoingSpan.route && query.get("destination") === outgoingSpan.destination &&
        query.get("operation") === "git commit" && query.get("hide_preflight") === "true";
      if (query.get("operation") === "sign-in") return json(200, { items: [{
        ...outgoingSpan, trace_id: rejectedTraceId, operation: "Sign-in request", operation_category: "Incoming HTTP",
        operation_outcome: "failed", http_method: "POST", route: "/auth/login", destination: "",
        http_status: 401, root_service: "identity", services: ["identity"], span_count: 1,
      }] });
      return json(200, { items: matches ? [{ ...outgoingSpan, trace_id: outgoingTraceId, root_service: "scheduler",
        services: ["scheduler"], span_count: 1 }] : [] });
    }
    if (path === `traces/${outgoingTraceId}`) {
      return json(200, { trace_id: outgoingTraceId, spans: [freshApplicationSpan ?? outgoingSpan], truncated: false });
    }
    if (path === "storage/usage") return json(200, {backend:"tinybird", remaining:301, budget:450, read_remaining:151});
    if (path === "ingestion/status") return json(200, {status:"stale"});
    if (path === "integrations/ingestion-key") return json(200, { key: "k".repeat(48) });
    if (path === "integrations/status") return json(200, { connected: true });
    if (path === `traces/${probeId}`) {
      return diagnosticSpan ? json(200, { trace_id: probeId, spans: [diagnosticSpan], truncated: false }) :
        json(404, { detail: "Trace not found" });
    }
    if (path === "services/graph") return json(200, { nodes: [], edges: [] });
    return json(200, { items: [] });
  });
  const upstreamPort = await listen(upstream);
  t.after(() => { upstream.closeAllConnections(); upstream.close(); });
  const reservation = createServer();
  const webPort = await listen(reservation);
  await new Promise(resolve => reservation.close(resolve));
  const server = spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", String(webPort)], {
    cwd: web, env: { ...process.env, TRACEFORGE_MULTI_USER: "1", TRACEFORGE_INGESTION_ENDPOINT: "https://ingest.example.test/v1/traces", TRACEFORGE_API_URL: `http://127.0.0.1:${upstreamPort}` },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let logs = "";
  for (const stream of [server.stdout, server.stderr]) stream.on("data", data => { logs += data; });
  t.after(() => server.kill());
  const origin = `http://localhost:${webPort}`;
  let reachable = false;
  for (let attempt = 0; attempt < 100; attempt++) {
    try {
      reachable = (await fetch(`${origin}/login`)).ok;
      if (reachable) break;
    } catch {}
    if (server.exitCode !== null) break;
    await delay(100);
  }
  assert.ok(reachable, logs);
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const context = await browser.newContext();
  const page = await context.newPage();
  async function credentials(password = "fixture-password") {
    await page.getByLabel("Email").fill("traceforge@example.test");
    await page.getByLabel("Password", { exact: true }).fill(password);
  }
  async function duplicateSubmit() {
    await page.locator("form").evaluate(form => form.requestSubmit());
  }
  await page.goto(origin);
  await page.getByRole("link", { name: "Log in", exact: true }).waitFor();
  await page.getByRole("link", { name: "Sign up", exact: true }).waitFor();
  assert.equal(new URL(page.url()).pathname, "/");

  await page.goto(origin + "/signup");
  await page.getByLabel("Username").fill("Fixture account");
  await credentials();
  let start = performance.now();
  await page.getByRole("button", { name: "Create account" }).click();
  await duplicateSubmit();
  await page.getByText("Account created. Log in to open your workspace.").waitFor();
  timings.signupToConfirmationMs = Math.round(performance.now() - start);
  assert.equal(calls["auth/signup"], 1);

  await credentials("invalid-password");
  await page.getByRole("button", { name: "Log in" }).click();
  await page.getByRole("alert").filter({ hasText: "Invalid email or password" }).waitFor();
  await credentials();
  start = performance.now();
  const login = page.waitForResponse(response => response.url().endsWith("/api/auth/login") && response.ok());
  await page.getByRole("button", { name: "Log in" }).click();
  await duplicateSubmit();
  await login;
  timings.loginToResponseMs = Math.round(performance.now() - start);
  await page.waitForURL(origin + "/");
  const dashboard = page.getByRole("link", { name: "Dashboard", exact: true });
  const overviewLoaded = page.waitForResponse(response => response.url().includes("/api/overview?") && response.ok());
  await dashboard.click();
  await page.waitForURL("**/workspace");
  await overviewLoaded;
  await page.getByText("Retained traces", { exact: false }).first().waitFor();
  timings.loginToWorkspaceMs = Math.round(performance.now() - start);
  assert.equal(calls["auth/login"], 2);
  const initialSessionChecks = calls["auth/session"];
  assert.ok(initialSessionChecks >= 1);
  assert.equal(calls.overview, 1);
  assert.ok((await context.cookies()).some(value => value.name === cookie && value.httpOnly && value.secure));

  overviewStatus = 503;
  await page.getByRole("button", { name: "Refresh now", exact: true }).click();
  await page.getByText("Telemetry temporarily unavailable").waitFor();
  assert.match(page.url(), /workspace/);
  assert.equal(calls["auth/session"], initialSessionChecks);
  await page.getByText("Retained traces", { exact: false }).first().waitFor();
  overviewStatus = 200;
  start = performance.now();
  const recovered = page.waitForResponse(response => response.url().includes("/api/overview?") && response.ok());
  await page.getByRole("button", { name: "Refresh now", exact: true }).click();
  await recovered;
  timings.manualRefreshRecoveryMs = Math.round(performance.now() - start);

  await page.route("**/api/overview?*", route => route.abort("timedout"), { times: 1 });
  await page.getByRole("button", { name: "Refresh now", exact: true }).click();
  await page.getByRole("status").filter({ hasText: "Connection unavailable" }).waitFor();
  assert.match(page.url(), /workspace/);
  assert.equal(calls["auth/session"], initialSessionChecks);
  await page.getByText("Retained traces", { exact: false }).first().waitFor();

  overviewStatus = 401;
  const verified = page.waitForResponse(response => response.url().endsWith("/api/auth/session") && response.ok());
  await page.getByRole("button", { name: "Refresh now", exact: true }).click();
  await verified;
  assert.match(page.url(), /workspace/);
  overviewStatus = 200;

  failSession = true;
  await page.reload();
  await page.getByRole("button", { name: "Retry session check" }).waitFor();
  assert.match(page.url(), /workspace/);
  failSession = false;
  await page.getByRole("button", { name: "Retry session check" }).click();
  await page.getByText("Retained traces", { exact: false }).first().waitFor();
  await page.getByRole("button", { name: "Service Map" }).click();
  await page.waitForURL("**/workspace?view=services");
  await page.getByText("No matching dependencies were observed in the selected window.").waitFor();

  await page.getByRole("button", { name: "Integrations", exact: true }).click();
  await page.getByText("Not connected").waitFor();
  const serviceInput = page.getByLabel("Service name", { exact: true });
  await serviceInput.fill("sdk-fixture");
  await page.getByText("Verify a specific trace ID").click();
  await page.getByLabel("Trace ID", { exact: true }).fill(probeId);
  const verifyTrace = page.getByRole("button", { name: "Verify trace", exact: true });
  await verifyTrace.click();
  await page.getByText("Trace not found in this workspace", { exact: false }).waitFor();
  diagnosticSpan = {
    span_id: "b".repeat(16), parent_id: "", service: "other-service",
    operation: "traceforge.diagnostic", start_ns: String(BigInt(Date.now()) * 1_000_000n),
    end_ns: String(BigInt(Date.now()) * 1_000_000n + 1_000_000n), duration_ms: 1, failed: false,
  };
  await verifyTrace.click();
  await page.getByText("This trace has no matching span", { exact: false }).waitFor();
  diagnosticSpan.service = "sdk-fixture";
  diagnosticSpan.start_ns = String(BigInt(Date.now() - 16 * 60 * 1000) * 1_000_000n);
  await verifyTrace.click();
  await page.getByText("This trace has no matching span", { exact: false }).waitFor();
  diagnosticSpan.start_ns = String(BigInt(Date.now()) * 1_000_000n);
  await verifyTrace.click();
  await page.getByText("Fresh trace is stored and queryable", { exact: false }).waitFor();
  await page.getByRole("button", { name: "Open trace", exact: true }).click();
  await page.waitForURL(url => url.searchParams.get("trace") === probeId);
  await page.getByRole("button", { name: "Integrations", exact: true }).click();
  await page.getByLabel("Service name", { exact: true }).fill("sdk-fixture");
  await page.getByRole("button", { name: "Start verification" }).click();
  await page.getByRole("button", { name: "Check for app traces" }).click();
  await page.getByText(/No fresh application trace found yet/).waitFor();
  freshApplicationSpan = { ...outgoingSpan, service: "sdk-fixture", start_ns: String(BigInt(Date.now()) * 1_000_000n) };
  await page.getByRole("button", { name: "Check for app traces" }).click();
  await page.getByText("Application connected", { exact: true }).waitFor();
  freshApplicationSpan = undefined;

  stallTraces = true;
  await page.getByRole("button", { name: "Trace Explorer", exact: true }).click();
  await page.getByText("Loading telemetry…").waitFor();
  await page.getByText("TraceForge API timed out").waitFor({ timeout: 16_000 });
  assert.equal(await page.getByText("Loading telemetry…").count(), 0);
  assert.match(page.url(), /workspace/);
  stallTraces = false;
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await page.getByText("No retained traces match these filters.").waitFor();
  await page.getByLabel("Search by operation, route, destination or trace ID").fill("git commit");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.getByRole("button", { name: "Filters", exact: true }).click();
  await page.getByRole("checkbox", { name: "Hide preflight and unclassified OPTIONS" }).check();
  await page.getByLabel("Filter by exact route").fill(outgoingSpan.route);
  await page.getByLabel("Filter by exact destination host").fill(outgoingSpan.destination);
  await page.getByRole("button", { name: "Apply filters" }).click();
  const row = page.getByRole("row").filter({ hasText: outgoingSpan.operation });
  await row.getByText("HTTP 201").waitFor();
  await row.getByText("1 service", { exact: true }).click();
  await row.locator("details[open]").waitFor();
  assert.equal(new URL(page.url()).searchParams.has("trace"), false);
  await row.getByText("HTTP 201").click();
  await page.waitForURL(url => url.searchParams.get("trace") === outgoingTraceId);
  await page.locator(".timing-operation").getByRole("button", { name: new RegExp(outgoingSpan.operation) }).click();
  const inspector = page.getByRole("complementary", { name: "Span inspector" });
  await inspector.getByRole("button", { name: "Overview", exact: true }).click();
  await inspector.getByText("Identified from telemetry").waitFor();
  await inspector.getByText("Recorded span name").waitFor();
  await inspector.getByText("POST", { exact: true }).waitFor();
  await inspector.getByRole("button", { name: "Relationships" }).click();
  await inspector.getByRole("link", { name: probeId }).waitFor();
  await page.getByRole("button", { name: "Trace Explorer", exact: true }).click();
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await page.getByLabel("Search by operation, route, destination or trace ID").fill("sign-in");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const rejected = page.getByRole("row").filter({ hasText: "Sign-in request" });
  await rejected.getByText("Failed", { exact: true }).waitFor();
  await rejected.getByText("HTTP 401").waitFor();



  await page.getByRole("button", { name: "Integrations", exact: true }).click();
  await page.getByLabel("Runtime").selectOption("next");
  await page.getByText(/151 more reads/).waitFor();
  await page.getByText(/Last report is over an hour old/).waitFor();
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button", { name: "Rotate ingestion key" }).click();
  await page.getByText(/Key rotated/).waitFor();
  assert.equal(calls["integrations/rotate"], 1);
  assert.equal(calls["integrations/status"] || 0, 0);
  await page.getByRole("button", { name: "Show credentials" }).click();
  await page.getByText(/NODE_OPTIONS="--require=@traceforge-cloud\/node"/).waitFor();
  assert.equal(await page.getByText(/TRACEFORGE_LOG_EXPORTS=1/).count(), 0);
  await page.getByText("Advanced settings", { exact: true }).click();
  await page.getByLabel("Existing NODE_OPTIONS (optional)").fill("--max-old-space-size=4096");
  await page.getByText(/NODE_OPTIONS="--max-old-space-size=4096 --require=@traceforge-cloud\/node"/).waitFor();
  assert.equal(await page.getByText("Loading your connection URL…").count(), 0);
  await page.getByLabel("Package manager").selectOption("pnpm");
  await page.getByText("pnpm add @traceforge-cloud/node@0.1.7", { exact: true }).waitFor();
  await page.getByLabel("Runtime").selectOption("python");
  await page.getByLabel("Application").selectOption("flask");
  await page.getByLabel("Package manager").selectOption("uv");
  await page.getByText('uv add "traceforge-observability[flask]>=0.1.4,<0.2"', { exact: true }).waitFor();
  await page.getByText("uv run traceforge-run python -m flask --app YOUR_MODULE run", { exact: true }).waitFor();
  await page.getByLabel("Existing startup command (optional)").fill('uv run gunicorn app:app --workers 4');
  await page.getByText("uv run traceforge-run gunicorn app:app --workers 4", { exact: true }).waitFor();
  await page.getByLabel("Deployment").selectOption("docker");
  await page.getByLabel("Existing startup command (optional)").fill('ENTRYPOINT ["uv","run","gunicorn","app:app","--workers","4"]');
  await page.getByRole("button", { name: "Copy Dockerfile example" }).waitFor();
  await page.getByText('ENTRYPOINT ["uv","run","traceforge-run","gunicorn","app:app","--workers","4"]', { exact: true }).waitFor();
  await page.getByLabel("Deployment").selectOption("compose");
  await page.getByLabel("Existing startup command (optional)").fill('["python","-m","gunicorn","app:app"]');
  await page.getByText(/docker compose up -d --build YOUR_SERVICE/).waitFor();
  await page.getByLabel("Deployment").selectOption("managed");
  await page.getByText(/update its Start Command if needed/i).waitFor();

  await page.getByLabel("Runtime").selectOption("otel");
  await page.getByText(/keep your existing start command and configure/i).waitFor();

  await page.getByLabel("Deployment").selectOption("edge");
  assert.equal(await page.getByLabel("Runtime").inputValue(), "otel");
  assert.equal(await page.getByLabel("Existing startup command (optional)").count(), 0);
  await page.getByRole("link", { name: "Configure the Collector bridge" }).waitFor();
  await page.getByLabel("Deployment").selectOption("browser");
  assert.equal(await page.getByRole("button", { name: "Copy environment variables" }).count(), 0);
  assert.equal(await page.locator(".integration-step").count(), 4);
  await page.getByRole("meter").waitFor();
  const secondTab = await context.newPage();
  for (const path of ["/", "/login", "/signup"]) {
    await secondTab.goto(origin + path);
    await secondTab.waitForURL(origin + "/");
    await secondTab.getByRole("link", { name: "Dashboard", exact: true }).waitFor();
  }
  await secondTab.goto(origin + "/login?next=%2Fworkspace%2Fsettings");
  await secondTab.waitForURL("**/workspace/settings");
  await secondTab.getByRole("button", { name: "Sign out" }).click();
  await secondTab.waitForURL("**/login");
  await page.waitForURL("**/login?next=*");
  stallLogin = true;
  await credentials();
  await page.getByRole("button", { name: "Log in" }).click();
  await page.getByText("Sign-in timed out. Try again.").waitFor({ timeout: 32_000 });
  assert.equal(await page.getByRole("button", { name: "Log in" }).isEnabled(), true);
  assert.equal(calls["auth/login"], 3);
  t.diagnostic(JSON.stringify({ timings, calls }));
});
