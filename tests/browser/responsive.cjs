const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { mkdir, mkdtemp, rm, writeFile } = require("node:fs/promises");
const { createServer } = require("node:http");
const path = require("node:path");
const { tmpdir } = require("node:os");
const { setTimeout: delay } = require("node:timers/promises");
const { chromium } = require("../../apps/web/node_modules/playwright");

const web = process.env.TRACEFORGE_TEST_WEB || path.resolve(__dirname, "../../apps/web");
const screenshots = process.env.TRACEFORGE_AUDIT_SHOTS || "/tmp/traceforge-responsive";
const baseline = process.env.TRACEFORGE_AUDIT_BASELINE === "1";
const cookie = { name: "__Host-traceforge-session", value: "s".repeat(43), domain: "localhost",
  path: "/", secure: true, httpOnly: true, sameSite: "Lax" };
const traceId = "a".repeat(32);
const service = "scheduler-" + "long-service-name-".repeat(6);
const operation = "List memories · " + "long-operation-description-".repeat(7);
const start = Date.now() * 1e6;
const span = {
  span_id: "1".repeat(16), parent_id: "", operation, service,
  kind: "Server", start_ns: String(start), end_ns: String(start + 1e8),
  duration_ms: 100, failed: false, link_spans: [], link_traces: [],
};
const trace = { ...span, trace_id: traceId, root_service: service, services: [service], span_count: 1 };
const analysis = {
  generated_at: new Date().toISOString(), cache_state: "computed",
  model: { state: "ready", samples: 45, operation_baselines: 1, trained_at: new Date().toISOString(), features: ["duration_ms"] },
  summary: { retained_traces: 12, capped: false, operation_frequency: [{ service, operation, count: 12 }] },
  incidents: [], anomaly_trend: [], investigations: [], regressions: [],
  anomalies: [{ ...trace, errors: 0, start_ms: Date.now(), method: "historical_threshold" }],
  sampling: { observed: 12, priority: 1, anomalous: 1, normal_ratio: 1, estimated_retained: 12, assumptions: "Fixture" },
};
let failure = false;
let empty = false;
const pendingDelay = 350;
const calls = [];
const server = createServer(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const endpoint = url.pathname.replace("/api/v1/", "");
  let status = 200;
  let body = { items: [] };
  if (endpoint === "auth/session") body = { signed_in: true, email: "fixture@example.test", username: "Fixture" };
  if (endpoint === "overview") body = { summary: { traces: 1, failed_traces: 0, services: 1, p95_ms: 100 }, recent: [trace] };
  if (endpoint === "traces") body = { items: [trace] };
  if (endpoint === "traces/" + traceId) body = { trace_id: traceId, spans: [span], truncated: false };
  if (endpoint === "services/graph") body = { nodes: [{ service }], edges: [], remote: [
    { source: service, destination: "api.external.example", dependency_kind: "http",
      retained_calls: "21", failed_calls: "2", average_ms: 10, p95_ms: 18, trace_id: traceId },
  ] };
  if (endpoint === "integrations/status") body = { connected: true };
  if (endpoint === "integrations/ingestion-key") body = { key: "k".repeat(48) };
  if (endpoint === "intelligence/sampling/recommendations") body = analysis.sampling;
  if (endpoint === "intelligence/overview") {
    const minutes = url.searchParams.get("minutes");
    calls.push(minutes);
    await delay(pendingDelay);
    if (failure) { status = 503; body = { detail: "Fixture analysis unavailable" }; }
    else if (empty) body = { ...analysis, anomalies: [], model: { ...analysis.model, state: "insufficient_data",
      samples: 0, operation_baselines: 0, additional_samples: 40, trained_at: null },
      summary: { retained_traces: 0, capped: false, operation_frequency: [] } };
    else body = { ...analysis, summary: { ...analysis.summary, retained_traces: Number(minutes) } };
  }
  res.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(body));
});

async function listen(socket) {
  socket.listen(0, "127.0.0.1");
  await once(socket, "listening");
  return socket.address().port;
}

async function waitForView(page, label) {
  const checks = {
    sampling: () => page.getByRole("heading", { name: "Compare sampling strategies" }),
    "service-map": () => page.getByRole("cell", { name: "External HTTP API" }),
    integrations: () => page.getByRole("button", { name: "Show credentials" }),
    settings: () => page.getByRole("heading", { name: "Security", exact: true }),
    traces: () => page.getByLabel("Search by operation, route, destination or trace ID"),
    overview: () => page.getByText("Retained traces", { exact: true }).first(),
  };
  if (!baseline && checks[label]) await checks[label]().waitFor();
}

async function auditBrowserZoom(origin, pages, report) {
  const temporary = await mkdtemp(path.join(tmpdir(), "traceforge-zoom-"));
  const extension = path.join(temporary, "extension");
  await mkdir(extension);
  await writeFile(path.join(extension, "manifest.json"), JSON.stringify({
    manifest_version: 3, name: "TraceForge local zoom test", version: "1.0",
    permissions: ["tabs"], background: { service_worker: "zoom.js" },
  }));
  await writeFile(path.join(extension, "zoom.js"), "chrome.runtime.onInstalled.addListener(() => {});");
  let context;
  try {
    context = await chromium.launchPersistentContext(path.join(temporary, "profile"), {
      channel: "chromium", headless: true, viewport: { width: 1440, height: 900 },
      args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`],
    });
    const worker = context.serviceWorkers()[0] || await context.waitForEvent("serviceworker");
    const page = context.pages()[0];
    for (const zoom of [1, 1.25, 1.5, 2]) {
      for (const [label, route] of pages) {
        if (route.startsWith("/workspace")) await context.addCookies([cookie]);
        else await context.clearCookies();
        await page.goto(origin + route);
        await waitForView(page, label);
        const activeZoom = await worker.evaluate(async ({ origin, zoom }) => {
          const [tab] = (await chrome.tabs.query({})).filter(tab => tab.url?.startsWith(origin));
          await chrome.tabs.setZoom(tab.id, zoom);
          return chrome.tabs.getZoom(tab.id);
        }, { origin, zoom });
        assert.equal(activeZoom, zoom);
        await page.waitForFunction(expected => Math.abs(devicePixelRatio - expected) < .01, zoom);
        if (label === "intelligence") await page.getByLabel("Analysis window").waitFor();
        if (label === "detail") await page.getByRole("button", { name: "Waterfall", exact: true }).waitFor();
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        report.push({ label, zoom, overflow });
        if (label === "intelligence" || label === "integrations") {
          await page.screenshot({ path: path.join(screenshots, `${label}-zoom-${zoom * 100}.png`) });
        }
      }
    }
  } finally {
    await context?.close();
    await rm(temporary, { recursive: true, force: true });
  }
}

async function audit() {
  await mkdir(screenshots, { recursive: true });
  const apiPort = await listen(server);
  const reservation = createServer();
  const port = await listen(reservation);
  await new Promise(resolve => reservation.close(resolve));
  const next = spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", String(port)], {
    cwd: web, env: { ...process.env, TRACEFORGE_MULTI_USER: "1",
      TRACEFORGE_API_URL: `http://127.0.0.1:${apiPort}` },
  });
  next.stderr.pipe(process.stderr);
  let browser;
  try {
    const origin = `http://localhost:${port}`;
    let ready = false;
    for (let i = 0; i < 75 && !ready; i++) {
      try { ready = (await fetch(origin + "/login")).ok; } catch {}
      if (!ready) await delay(100);
    }
    assert.ok(ready, "Next server started");
    browser = await chromium.launch({ executablePath: process.env.TRACEFORGE_CHROMIUM_PATH || undefined });
    const report = [];
    const pages = [
      ["landing", "/"], ["login", "/login"], ["signup", "/signup"], ["overview", "/workspace"],
      ["traces", "/workspace?view=traces"], ["detail", `/workspace?trace=${traceId}`],
      ["service-map", "/workspace?view=services"], ["sampling", "/workspace?view=sampling"],
      ["integrations", "/workspace?view=integrations"], ["intelligence", "/workspace?view=intelligence"],
      ["settings", "/workspace/settings"], ["compatibility", "/runtime-compatibility"],
    ];
    const context = await browser.newContext();
    await context.addInitScript(() => {
      new MutationObserver(() => {
        const control = [...document.querySelectorAll("label")].some(label => label.textContent.includes("Analysis window"));
        if (control && !performance.getEntriesByName("analysis-shell").length) performance.mark("analysis-shell");
        if (document.querySelector(".intelligence-grid")?.textContent.includes("Isolation Forest ·") &&
            !performance.getEntriesByName("analysis-rendered").length) performance.mark("analysis-rendered");
      }).observe(document, { childList: true, subtree: true });
    });
    const page = await context.newPage();
    const signedOut = await browser.newPage();
    await context.addCookies([cookie]);
    async function open(route, width, height) {
      const tab = route.startsWith("/workspace") ? page : signedOut;
      await tab.setViewportSize({ width, height });
      await tab.goto(origin + route);
      return tab;
    }
    const widths = baseline ? [320, 1440] : [320, 390, 768, 1024, 1280, 1440, 1920];
    for (const width of widths) {
      for (const [label, route] of pages) {
        const page = await open(route, width, 900);
        await waitForView(page, label);
        if (label === "intelligence") {
          await page.getByLabel("Analysis window").waitFor();
          const shell = await page.evaluate(() => performance.getEntriesByName("analysis-shell")[0].startTime);
          if (width === 320 || width === 1440) {
            await page.screenshot({ path: path.join(screenshots, `${label}-loading-${width}.png`) });
          }
          await page.getByRole("heading", { name: "Model readiness" }).last().waitFor();
          await page.getByText("Isolation Forest ·", { exact: false }).waitFor();
          const { completed, renderMs } = await page.evaluate(() => {
            const completed = performance.getEntriesByName("analysis-rendered")[0].startTime;
            const request = performance.getEntriesByType("resource").find(entry => entry.name.includes("/api/intelligence/overview?"));
            return { completed, renderMs: request ? Math.round(completed - request.responseEnd) : null };
          });
          await page.getByLabel("Analysis window").focus();
          const boxes = await page.evaluate(() => {
            const label = document.querySelector('label[for="intelligence-window"]');
            const select = document.querySelector("#intelligence-window");
            return label && select ? select.getBoundingClientRect().top - label.getBoundingClientRect().bottom : null;
          });
          if (!baseline) assert.ok(boxes >= 6, "Window select leaves room for its focus ring");
          report.push({ label, width, shellMs: Math.round(shell), completedMs: Math.round(completed), renderMs, controlGap: boxes });
        }
        if (label === "detail") {
          await page.getByRole("button", { name: "Waterfall", exact: true }).waitFor();
          if (!baseline) {
            await page.getByRole("button", { name: new RegExp("^List memories") }).focus();
            await page.keyboard.press("Enter");
            await page.getByRole("complementary", { name: "Span inspector" }).waitFor();
          }
        }
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        const overflowing = overflow > 1 ? await page.evaluate(() => [...document.querySelectorAll("body *")]
          .filter(element => element.getBoundingClientRect().right > innerWidth + 1)
          .filter(element => !element.closest(".timing-scroll, .table, .dependency-viewport"))
          .slice(0, 12).map(element => element.className.toString() || element.tagName)) : undefined;
        report.push({ label, width, overflow, overflowing });
        if (width === 320 || width === 1440 || label === "intelligence") {
          await page.screenshot({ path: path.join(screenshots, `${label}-${width}.png`) });
        }
      }
    }
    if (!baseline) {
      for (const width of [320, 1440]) {
        const integration = await open("/workspace?view=integrations", width, 900);
        await waitForView(integration, "integrations");
        const summaries = integration.locator(".integration-guide details > summary");
        for (const summary of await summaries.all()) await summary.click();
        const gaps = await summaries.evaluateAll(elements => elements.map(summary =>
          summary.nextElementSibling.getBoundingClientRect().top - summary.getBoundingClientRect().bottom));
        assert.ok(gaps.every(gap => gap >= 8), "Expanded Integrations sections separate headings from content");
        assert.ok(await integration.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
        await integration.screenshot({ path: path.join(screenshots, `integrations-expanded-${width}.png`), fullPage: true });
      }
      await auditBrowserZoom(origin, pages, report);

      await page.goto(origin + "/workspace?view=intelligence");
      await page.getByText("Isolation Forest ·", { exact: false }).waitFor();
      const window = page.getByLabel("Analysis window");
      await window.focus();
      await page.keyboard.press("Tab");
      assert.ok(await page.getByRole("button", { name: "Refresh analysis" }).evaluate(button =>
        document.activeElement === button && getComputedStyle(button).outlineStyle !== "none"));
      await page.getByRole("button", { name: "Refresh analysis" }).click();
      await page.getByRole("status").filter({ hasText: "Showing the last completed analysis" }).waitFor();
      await page.getByRole("status").filter({ hasText: "Analysis ready" }).waitFor();

      await window.selectOption("360");
      await page.getByRole("status").filter({ hasText: "Showing previous window: Last hour" }).waitFor();
      await window.selectOption("30");
      await page.getByRole("status").filter({ hasText: "Analysis ready" }).waitFor();
      await page.getByText("30", { exact: true }).waitFor();

      failure = true;
      await window.selectOption("1440");
      await page.getByRole("alert").filter({ hasText: "Fixture analysis unavailable" }).waitFor();
      await page.getByRole("status").filter({ hasText: "Showing previous window: Last 30 minutes" }).waitFor();
      await page.screenshot({ path: path.join(screenshots, "intelligence-error.png") });
      failure = false;
      await page.getByRole("button", { name: "Retry" }).click();
      await page.getByText("1440", { exact: true }).waitFor();
      assert.ok(calls.includes("1440"));

      await page.goto(origin + "/workspace?view=services");
      await page.getByLabel("Show dependencies").selectOption("external");
      await page.getByRole("cell", { name: "External HTTP API" }).waitFor();
      await page.getByRole("button", { name: "Open recent trace" }).click();
      await page.waitForURL(url => url.searchParams.get("trace") === traceId);
      await page.goto(origin + "/workspace?view=sampling");
      await page.getByRole("combobox", { name: "Strategy" }).selectOption("head");
      await page.getByText(/OTEL_TRACES_SAMPLER=parentbased_traceidratio/).waitFor();
      await page.getByRole("button", { name: "Use retained workspace data" }).click();
      await page.getByText(/Loaded the last hour/).waitFor();
      await page.getByRole("combobox", { name: "Strategy" }).selectOption("tail");
      await page.getByText("Advanced settings and deployment").click();
      await page.getByRole("button", { name: "Copy Collector processor example" }).waitFor();
      await page.goto(origin + "/workspace?view=intelligence");
      await page.getByText("Isolation Forest ·", { exact: false }).waitFor();
      empty = true;
      await window.selectOption("60");
      await page.getByText("Anomaly detection is unavailable for this sample.").waitFor();
      await page.screenshot({ path: path.join(screenshots, "intelligence-empty.png") });
      await window.selectOption("360");
      await page.getByRole("status").filter({ hasText: "Analyzing retained telemetry" }).waitFor();
      await page.getByRole("button", { name: "Service Map" }).click();
      await page.getByRole("heading", { name: "Service Map", exact: true }).waitFor();
      assert.equal(await page.getByLabel("Analysis window").count(), 0);
    }
    await writeFile(path.join(screenshots, "audit.json"), JSON.stringify(report, null, 2));
    const overflow = report.filter(item => item.overflow > 1);
    console.log(JSON.stringify({ checks: report.length, overflow }, null, 2));
    if (!baseline) assert.deepEqual(overflow, []);
  } finally {
    await browser?.close();
    next.kill();
    server.closeAllConnections();
    server.close();
  }
}

audit().catch(error => { console.error(error); process.exitCode = 1; });
