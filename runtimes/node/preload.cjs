// Canonical runtime. Keep apps/web/public/traceforge.cjs byte-identical.
const initialized = Symbol.for("traceforge.node.initialized");
const safeMetadata = Symbol("traceforge.safeMetadata");
let resolvedSdkRequire;

function sdkRequire(id) {
  try {
    return require(id);
  } catch (error) {
    if (error?.code !== "MODULE_NOT_FOUND") throw error;
    const { realpathSync } = require("node:fs");
    const { createRequire } = require("node:module");
    resolvedSdkRequire ??= createRequire(realpathSync(__filename));
    return resolvedSdkRequire(id);
  }
}

function startupMode(devDirectory) {
  const { isInternalThread, isMainThread } = require("node:worker_threads");
  if (isInternalThread) return "skip";
  // An explicit import from a framework hook runs after Next loads its settings.
  if (module.parent?.id !== "internal/preload" &&
      (process.env.NEXT_RUNTIME === "nodejs" || process.env.__NEXT_PRIVATE_STANDALONE_CONFIG)) {
    return isMainThread ? "next" : "skip";
  }
  if (process.env.NEXT_RUNTIME === "edge") return "skip";

  const evalFlag = process.execArgv.find(arg => /^(?:-[ep]+$|--(?:eval|print)(?:=|$))/.test(arg));
  if (isMainThread && !process.send && !process.env.npm_lifecycle_event &&
      (evalFlag === "-e" || evalFlag?.startsWith("--eval"))) return "node";

  const { existsSync, readFileSync, readdirSync, realpathSync } = require("node:fs");
  const { dirname, join, relative } = require("node:path");
  let entry;
  try {
    entry = realpathSync(process.argv[1]);
  } catch {
    // Node -e and stdin have no entry file.
  }
  if (entry === require("node:path").join(__dirname, "doctor.cjs")) return "skip";
  if (entry && /[/\\](?:npm-cli\.js|npx-cli\.js|pnpm\.cjs|corepack\.js|yarn\.js)$/.test(entry)) return "skip";

  let next;
  try {
    next = dirname(require.resolve("next/package.json", { paths: [process.cwd(), ...(entry ? [dirname(entry)] : [])] }));
  } catch {
    return "node";
  }
  if (!isMainThread || !entry) return "skip";
  const nextEntry = relative(next, entry);
  const dev = nextEntry === join("dist", "server", "lib", "start-server.js") && Boolean(process.send);
  const start = nextEntry === join("dist", "bin", "next") && process.argv[2] === "start";
  if (dev && !devDirectory) return "next-dev-worker";
  // Only start from the application directory. Unknown arguments may select
  // another project, so leave those invocations to the framework.
  if (start && !/^(?:(?:-p|-H|--port|--hostname|--keepAliveTimeout)(?:=| )[^ ]+ ?)*$/.test(process.argv.slice(3).join(" "))) {
    return "next-unknown-build";
  }
  const standalone = entry === join(dirname(entry), "server.js") &&
    readFileSync(entry, "utf8").includes("process.env.__NEXT_PRIVATE_STANDALONE_CONFIG =");
  if (!dev && !start && !standalone) return "skip";

  // A hook may install a provider or context manager later. Never race it.
  // Check source for dev and build output as well for production copies.
  const project = standalone ? dirname(entry) : devDirectory ?? process.cwd();
  const hook = [project, join(project, "src")].some(directory =>
    existsSync(directory) && readdirSync(directory).some(name => name.startsWith("instrumentation.")));
  const build = join(project, ".next");
  if (hook || (!dev && existsSync(join(build, "server", "instrumentation.js")))) return "next-hook";
  if (!dev && !existsSync(join(build, "required-server-files.json")) &&
      !existsSync(join(build, "BUILD_ID"))) return "next-unknown-build";
  return "next";
}

function supportedNode() {
  const [major, minor] = process.versions.node.split(".").map(Number);
  return !process.versions.bun && major === 22 && minor >= 15;
}

function initialize(devDirectory) {
  if (!supportedNode() || globalThis[initialized] || process.env.OTEL_SDK_DISABLED?.trim().toLowerCase() === "true") return;
  let mode;
  try {
    mode = startupMode(devDirectory);
  } catch {
    diagnostic("[TraceForge] Could not identify the application startup mode; preload skipped.");
    return;
  }
  if (mode === "skip") return;
  if (mode === "next-dev-worker") {
    if (process.env.TRACEFORGE_DSN) alignNextTracingApi(process.cwd());
    // Next 15/16 supply the actual project directory over IPC, which can
    // differ from cwd. This listener runs before Next starts its server.
    const onStart = message => {
      const directory = message?.nextWorkerOptions?.dir;
      if (typeof directory !== "string") return;
      process.off("message", onStart);
      initialize(directory);
    };
    process.on("message", onStart);
    return;
  }
  if (mode === "node") loadLocalSettings();
  const dsn = process.env.TRACEFORGE_DSN;
  if (!dsn) {
    if (process.env.TRACEFORGE_LOG_EXPORTS === "1") {
      const location = mode === "node" ? "the process environment or application .env" :
        "the process environment before starting Next.js";
      diagnostic(`[TraceForge] Set TRACEFORGE_DSN in ${location}`);
    }
    return;
  }
  if (mode === "next-hook" || mode === "next-unknown-build") {
    if (mode === "next-hook") {
      const { basename, dirname } = require("node:path");
      const entry = process.argv[1];
      const directory = devDirectory ?? (entry && basename(entry) === "server.js" ? dirname(entry) : process.cwd());
      if (!devDirectory) alignNextTracingApi(directory);
      observeNextHook(dsn, directory);
    } else {
      diagnostic("[TraceForge] Next.js preload skipped: the production build could not be identified. See the TraceForge Next.js integration guide.");
    }
    return;
  }
  try {
    // Older API versions share this registry but may be invisible through
    // this package's newer trace.getTracerProvider().
    if (hasTracingGlobals()) {
      diagnostic("[TraceForge] Existing OpenTelemetry provider detected or tracing globals configured. Use the existing SDK’s OTLP exporter for TraceForge.");
      return;
    }
    startTracing(dsn, mode === "next", devDirectory);
    globalThis[initialized] = true;
    if (process.env.TRACEFORGE_LOG_EXPORTS === "1") diagnostic(`[TraceForge] HTTP tracing enabled (${mode === "next" ? "Next.js" : "Node.js"} provider)`);
  } catch (failure) {
    const reason = failure instanceof ConfigurationError ? failure.message : "runtime initialization failed";
    diagnostic(`[TraceForge] HTTP tracing disabled: ${reason}`);
  }
}

function hasTracingGlobals() {
  const api = globalThis[Symbol.for("opentelemetry.js.api.1")];
  return Boolean(api?.trace || api?.context || api?.propagation);
}

function alignNextTracingApi(directory) {
  const { createRequire, registerHooks } = require("node:module");
  const { dirname, join } = require("node:path");
  const { readFileSync } = require("node:fs");
  const { pathToFileURL } = require("node:url");
  const appRequire = createRequire(join(directory, "package.json"));
  function version(entry) {
    for (let path = dirname(entry); path !== dirname(path); path = dirname(path)) {
      try {
        const metadata = JSON.parse(readFileSync(join(path, "package.json"), "utf8"));
        if (metadata.name === "@opentelemetry/api") return metadata.version;
      } catch {
        // Package entry points can be several directories below the manifest.
      }
    }
  }
  try {
    const nextManifest = appRequire.resolve("next/package.json");
    const nextVersion = JSON.parse(readFileSync(nextManifest, "utf8")).version;
    if (!/^1[56]\./.test(nextVersion)) return;
    const nextRoot = dirname(nextManifest);
    const tracerPath = join(nextRoot, "dist", "server", "lib", "trace", "tracer.js");
    const nextApi = createRequire(tracerPath).resolve("@opentelemetry/api");
    const sentryRequire = createRequire(appRequire.resolve("@sentry/nextjs"));
    const sentryApi = createRequire(sentryRequire.resolve("@sentry/node")).resolve("@opentelemetry/api");
    // A newer API minor cannot read a provider registered by an older one.
    // Limit the alias to the known Next Node tracing consumers and versions.
    if (!/^1\.10\./.test(version(nextApi) ?? "") || !/^1\.9\./.test(version(sentryApi) ?? "")) return;
    if (typeof registerHooks !== "function") {
      diagnostic("[TraceForge] This Next.js and Sentry API combination requires a Node.js 22 release with module.registerHooks.");
      return;
    }
    const consumers = new Set([
      pathToFileURL(tracerPath).href,
      pathToFileURL(join(nextRoot, "dist", "server", "lib", "router-utils", "instrumentation-node-extensions.js")).href,
    ]);
    registerHooks({ resolve(specifier, context, nextResolve) {
      return nextResolve(specifier === "@opentelemetry/api" && consumers.has(context.parentURL) ?
        sentryApi : specifier, context);
    } });
    if (process.env.TRACEFORGE_LOG_EXPORTS === "1") {
      diagnostic("[TraceForge] Next.js server tracing uses Sentry-compatible OpenTelemetry API 1.9.1 (resolved 1.10.0 originally)");
    }
  } catch {
    // No eligible Sentry integration or no external Next.js OpenTelemetry API.
  }
}

function loadLocalSettings() {
  try {
    const { readFileSync } = require("node:fs");
    const { parseEnv } = require("node:util");
    const settings = parseEnv(readFileSync(".env", "utf8"));
    for (const name of ["TRACEFORGE_DSN", "OTEL_SERVICE_NAME", "TRACEFORGE_LOG_EXPORTS",
      "OTEL_TRACES_SAMPLER", "OTEL_TRACES_SAMPLER_ARG"]) {
      if (process.env[name] === undefined && Object.hasOwn(settings, name)) process.env[name] = settings[name];
    }
  } catch (error) {
    if (error.code !== "ENOENT") diagnostic("[TraceForge] Could not read .env; check file permissions and format");
  }
}

// Only short, dotted operation labels qualify. Applications must supply static labels.
function operationName(name) {
  if (name.length <= 64 && /^[a-z]+(?:[._][a-z]+){1,7}$/.test(name) &&
      !/(?:^|[._])(?:authorization|bearer|cookie|credentials?|email|key|password|passwd|secret|token)(?:$|[._])/.test(name)) {
    return name;
  }
  return "Application operation";
}

function diagnostic(message) {
  process.stderr.write(`${message}\n`);
}

function ConfigurationError(message) {
  this.message = message;
}

function observeNextHook(dsn, directory) {
  let sdkPath;
  const exporting = new (require("node:async_hooks").AsyncLocalStorage)();
  let sentry;
  try {
    connection(dsn);
  } catch (failure) {
    diagnostic(`[TraceForge] Next.js tracing unavailable: ${failure.message}`);
    return;
  }
  try {
    sdkPath = require.resolve("@sentry/nextjs", { paths: [directory] });
  } catch {
    // A conventional Next.js hook does not necessarily use Sentry.
  }
  const { channel } = require("node:diagnostics_channel");
  const requests = channel("http.server.request.start");
  const responses = channel("http.server.response.finish");
  const registeredProvider = () => globalThis[Symbol.for("opentelemetry.js.api.1")]?.trace;
  const verbose = process.env.TRACEFORGE_LOG_EXPORTS === "1";
  let reportedProvider = false;
  let settled = false;
  const detach = () => {
    settled = true;
    requests.unsubscribe(attach);
    responses.unsubscribe(afterResponse);
  };
  const reportProvider = () => {
    if (reportedProvider) return;
    reportedProvider = true;
    diagnostic("[TraceForge] Existing OpenTelemetry provider retained. To forward its traces, configure its OTLP exporter or Collector.");
  };
  function afterResponse() {
    if (settled) return;
    if (hasTracingGlobals()) {
      attach();
      if (!settled) reportProvider();
      return;
    }
    // Next gates request handling on its startup hook. Wait for a served
    // response and recheck provider ownership before registering anything.
    detach();
    try {
      startTracing(dsn, true, directory);
      if (verbose) diagnostic("[TraceForge] Next.js hook completed without a provider; TraceForge HTTP tracing enabled");
    } catch (failure) {
      const reason = failure instanceof ConfigurationError ? failure.message : "runtime initialization failed";
      diagnostic(`[TraceForge] Next.js HTTP tracing disabled: ${reason}`);
    }
  }
  function attach() {
    const provider = registeredProvider();
    if (settled || !sdkPath || !provider) return;
    try {
      // Let Sentry finish configuring its module and HTTP hooks before
      // resolving the already-initialized application client.
      sentry ??= require(sdkPath);
      const client = sentry.getClient?.();
      if (!client) return;
      const options = client.getOptions();
      detach();
      if (!client.traceProvider || (provider !== client.traceProvider && provider.getDelegate?.() !== client.traceProvider) ||
          options.skipOpenTelemetrySetup || options.enabled === false ||
          (!options.tracesSampler && !(options.tracesSampleRate > 0))) {
        reportProvider();
        diagnostic("[TraceForge] Sentry tracing is disabled or delegated; its instrumentation settings were preserved.");
        return;
      }
      if (typeof client.on !== "function" || typeof sentry.suppressTracing !== "function") throw new Error();
      const resource = serviceResource(directory);
      const counts = verbose ? sentryCounters() : undefined;
      const processor = spanProcessor(dsn, true, callback =>
        exporting.run(true, () => sentry.suppressTracing(callback)), counts);
      const progress = counts && sentryProgress(client, responses, exporting, counts);
      // Sentry has applied sampling and beforeSendTransaction by this point.
      // The event stays owned by Sentry and its existing transport.
      const removeListener = client.on("beforeSendEvent", event => {
        if (event.type !== "transaction" || exporting.getStore()) return;
        if (counts) counts.transactionsForwarded += 1;
        try {
          enqueueSentryTransaction(event, processor, resource, counts);
        } catch {
          diagnostic("[TraceForge] Could not forward a Sentry transaction");
        }
      });
      flushOnExit(async () => {
        removeListener();
        try {
          await processor.shutdown();
        } finally {
          progress?.close();
        }
      });
      // Sentry keeps its tracer without a DSN but skips installing its
      // configured integrations. Reuse only its own native fetch hooks.
      const fetchIntegration = options.integrations?.find(integration => integration.name === "NodeFetch");
      if (!options.dsn && fetchIntegration && !client.getIntegrationByName("NodeFetch")) {
        client.addIntegration(fetchIntegration);
        if (verbose) diagnostic("[TraceForge] Enabled the configured Sentry native fetch integration for local tracing");
      }
      if (verbose) diagnostic(options.dsn ? "[TraceForge] Forwarding sampled Sentry transactions" :
        "[TraceForge] Forwarding sampled Sentry transactions (Sentry transport unconfigured)");
    } catch (failure) {
      detach();
      const reason = failure instanceof ConfigurationError ? failure.message : "client integration unsupported";
      diagnostic(`[TraceForge] Sentry transaction forwarding unavailable: ${reason}`);
      reportProvider();
    }
  }
  requests.subscribe(attach);
  responses.subscribe(afterResponse);
  globalThis[initialized] = true;
  if (verbose) diagnostic("[TraceForge] Next.js preload loaded; waiting for the application instrumentation hook");
}

function sentryCounters() {
  return {
    httpResponses: 0, sentrySpansEnded: 0, sampledSpansEnded: 0, transactionsPrepared: 0,
    transactionsForwarded: 0, spansSubmitted: 0, spansInvalidIdentity: 0, spansInvalidTimestamp: 0,
    spansBatched: 0, spansSerialized: 0, requestsAttempted: 0, spansAcknowledged: 0,
    spansRetained: 0, batchesWithoutRetentionReceipt: 0, batchesFailed: 0,
  };
}

function sentryProgress(client, responses, exporting, counts) {
  const onResponse = () => { counts.httpResponses += 1; };
  const removeSpanListener = client.on("spanEnd", span => {
    if (exporting.getStore()) return;
    counts.sentrySpansEnded += 1;
    if (span.spanContext?.()?.traceFlags & 1) counts.sampledSpansEnded += 1;
  });
  const removeEventListener = client.on("preprocessEvent", event => {
    if (event.type === "transaction" && !exporting.getStore()) counts.transactionsPrepared += 1;
  });
  responses.subscribe(onResponse);
  let last;
  const report = () => {
    const summary = Object.entries(counts).map(([key, value]) => `${key}=${value}`).join(" ");
    if (summary === last) return;
    last = summary;
    diagnostic(`[TraceForge] Sentry pipeline totals: ${summary}`);
    if (counts.httpResponses && !counts.transactionsForwarded) {
      diagnostic("[TraceForge] No sampled Sentry transaction has reached export. Check Sentry sampling, transaction filters, and whether these routes emit transactions.");
    }
  };
  const timer = setInterval(report, 5_000);
  timer.unref();
  return { close() {
    clearInterval(timer);
    responses.unsubscribe(onResponse);
    removeSpanListener();
    removeEventListener();
    report();
  } };
}

function enqueueSentryTransaction(event, processor, resource, counts) {
  const { SpanKind } = sdkRequire("@opentelemetry/api");
  const kinds = new Map([
    ["SERVER", SpanKind.SERVER], ["CLIENT", SpanKind.CLIENT],
    ["PRODUCER", SpanKind.PRODUCER], ["CONSUMER", SpanKind.CONSUMER],
  ]);
  const trace = event.contexts?.trace;
  if (!trace || !/^[\da-f]{32}$/.test(trace.trace_id) || /^0+$/.test(trace.trace_id)) {
    if (counts) counts.spansInvalidIdentity += 1 + (event.spans?.length ?? 0);
    return;
  }
  const time = timestamp => {
    const seconds = Math.floor(timestamp);
    return [seconds, Math.round((timestamp - seconds) * 1e9)];
  };
  const seen = new Set();
  const earliestUnixSeconds = 946684800; // 2000-01-01 UTC
  const latestUnixSeconds = Number((2n ** 63n - 1n) / 1_000_000_000n);
  let invalidTimestamps = 0;
  const enqueue = (span, root = false) => {
    if (span.trace_id !== trace.trace_id || !/^[\da-f]{16}$/.test(span.span_id) || /^0+$/.test(span.span_id) || seen.has(span.span_id)) {
      if (counts) counts.spansInvalidIdentity += 1;
      return;
    }
    seen.add(span.span_id);
    // These are live SDK events. A small clock value is monotonic/relative,
    // not a historical Unix timestamp. The clock origin cannot be inferred.
    if (!Number.isFinite(span.start_timestamp) || !Number.isFinite(span.timestamp) ||
        span.start_timestamp < earliestUnixSeconds || span.timestamp < span.start_timestamp ||
        span.timestamp > latestUnixSeconds) {
      invalidTimestamps += 1;
      if (counts) counts.spansInvalidTimestamp += 1;
      return;
    }
    const attributes = { ...span.data };
    const nextSpan = span.data?.["next.span_type"];
    delete attributes["next.span_type"];
    if (nextSpan === "AppRender.fetch" || nextSpan === "internalFetch") attributes["next.span_type"] = nextSpan;
    if (root && event.request?.method) attributes["http.request.method"] = event.request.method;
    if (root && event.transaction_info?.source === "route" && typeof event.transaction === "string") {
      attributes["http.route"] ??= event.transaction.replace(/^[A-Z]+ /, "");
    }
    if (root && event.request?.method === "OPTIONS") {
      const headers = event.request.headers ?? {};
      if ((headers.origin ?? headers.Origin) && (headers["access-control-request-method"] ?? headers["Access-Control-Request-Method"])) {
        attributes["traceforge.http.preflight"] = true;
      }
    }
    const kind = kinds.get(span.data?.["otel.kind"]) ?? (
      span.op === "http.server" || (root && event.request?.method) ? SpanKind.SERVER :
      span.op === "http.client" ? SpanKind.CLIENT : SpanKind.INTERNAL);
    const sanitized = safeSpanAttributes(attributes, kind);
    const customName = root && event.transaction_info?.source === "custom" && typeof event.transaction === "string" ?
      operationName(event.transaction) : null;
    if (customName && customName !== "Application operation") sanitized["traceforge.operation.source"] = "explicit";
    const spanContext = { traceId: span.trace_id, spanId: span.span_id, traceFlags: 1 };
    processor.onEnd({
      [safeMetadata]: true,
      name: sanitized["traceforge.operation.source"] === "explicit" ? customName : root && sanitized["http.route"] && sanitized["http.request.method"] ?
        `${sanitized["http.request.method"]} ${sanitized["http.route"]}` : span.op ?? "Sentry operation",
      resource,
      instrumentationScope: { name: attributes["next.span_type"] ? "next.js" : "sentry" },
      attributes: attributes["next.span_type"] ? { ...sanitized, "next.span_type": attributes["next.span_type"] } : sanitized,
      kind,
      startTime: time(span.start_timestamp),
      endTime: time(span.timestamp),
      status: { code: span.status && span.status !== "ok" ? 2 : 0 },
      parentSpanContext: /^[\da-f]{16}$/.test(span.parent_span_id) ?
        { ...spanContext, spanId: span.parent_span_id } : undefined,
      spanContext: () => spanContext,
    });
    if (counts) counts.spansSubmitted += 1;
  };
  enqueue({ ...trace, start_timestamp: event.start_timestamp, timestamp: event.timestamp }, true);
  for (const span of event.spans ?? []) enqueue(span);
  if (invalidTimestamps && process.env.TRACEFORGE_LOG_EXPORTS === "1") {
    diagnostic(`[TraceForge] Skipped ${invalidTimestamps} Sentry span(s) with invalid Unix timestamps`);
  }
}

const routeSegment = /^(?:[A-Za-z][A-Za-z0-9_.-]{0,31}|\{[A-Za-z_][A-Za-z0-9_:]{0,31}\}|\[\[?\.{0,3}[A-Za-z_][A-Za-z0-9_]{0,31}\]\]?|:[A-Za-z_][A-Za-z0-9_]{0,31}|\*)$/;
const hostShape = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$/;
const databaseSystems = new Set(["postgresql", "sqlite", "redis", "mysql", "mariadb", "mongodb", "mssql"]);
const databaseVerbs = new Set(["SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "COMMIT",
  "ROLLBACK", "BEGIN", "WITH", "GET", "SET", "DEL", "HGET", "HSET", "MGET", "MSET", "PING", "EXEC"]);

// Raw targets are untrusted. Keep fixed vocabulary and replace everything else.
const pathWords = new Set(`api auth authentication login log-in signin sign-in logout log-out signout sign-out
dashboard dashboards calendar calendars event events workflow workflows execute run runs
schedule schedules scheduled-commits commit commits health ready live status metrics
users user accounts account profile profiles projects project tasks task jobs job`.split(/\s+/));

function pathShape(path) {
  if (typeof path !== "string" || path.length > 8192 || !path.startsWith("/") || path.startsWith("//")) return;
  const clean = path.split(/[?#]/, 1)[0].replace(/^\/+|\/+$/g, "");
  if (!clean) return "/";
  const segments = clean.split("/");
  const safe = segments.slice(0, 10).map(part => pathWords.has(part) || /^v[1-9][0-9]?$/.test(part) ? part : "{segment}");
  if (segments.length > 10) safe.push("{segment}");
  return "/" + safe.join("/");
}

function githubPath(path) {
  if (/^\/(?:user|user\/repos|graphql|installation\/repositories)$/.test(path)) return path;
  const match = /^\/repos\/[^/]+\/[^/]+(\/.*)?$/.exec(path);
  if (!match) return;
  const suffix = match[1] ?? "";
  const base = "/repos/{owner}/{repo}";
  if (!suffix || suffix === "/commits") return base + suffix;
  if (/^\/commits\/[^/]+$/.test(suffix)) return base + "/commits/{ref}";
  if (/^\/contents\/.+$/.test(suffix)) return base + "/contents/{path}";
  if (suffix === "/contents" || suffix === "/contents/") return base + "/contents";
  const reference = /^\/git\/(ref|refs|matching-refs)\/.+$/.exec(suffix);
  if (reference) return base + "/git/" + reference[1] + "/{ref}";
  const git = /^\/git\/(refs|blobs|trees|commits)(\/[^/]+)?$/.exec(suffix);
  if (git && (!git[2] || git[1] !== "refs")) return base + "/git/" + git[1] + (git[2] ? "/{sha}" : "");
  if (/^\/actions\/workflows\/[^/]+\/dispatches$/.test(suffix)) return base + "/actions/workflows/{workflow}/dispatches";
}

const externalPaths = [
  [/^.+\.supabase\.co$/, /^\/auth\/v1\/token\/?$/, "/auth/v1/token"],
  [/^.+\.supabase\.co$/, /^\/rest\/v1\/[^/]+\/?$/, "/rest/v1/{table}"],
  [/^(?:www\.|calendar\.)?googleapis\.com$/, /^\/calendar\/v3\/calendars\/[^/]+\/events\/?$/, "/calendar/v3/calendars/{calendar}/events"],
  [/^(?:www\.|gmail\.)?googleapis\.com$/, /^\/gmail\/v1\/users\/[^/]+\/messages\/send\/?$/, "/gmail/v1/users/{user}/messages/send"],
  [/^generativelanguage\.googleapis\.com$/, /^\/v1(?:beta)?\/models\/[^/:]+:generateContent\/?$/, "/v1/models/{model}:generateContent"],
];

function externalPath(host, path) {
  if (host === "api.github.com") {
    if (/^\/(?:users|orgs)\/[^/]+\/repos$/.test(path)) return "/{account_type}/{account}/repos";
    return githubPath(path);
  }
  return externalPaths.find(([domain, pattern]) => domain.test(host) && pattern.test(path))?.[2];
}

function safeSpanAttributes(source, kind) {
  const attributes = {};
  for (const key of ["http.request.method", "http.method"]) {
    const value = source[key];
    if (typeof value === "string" && /^[A-Z]{1,16}$/.test(value)) attributes[key] = value;
  }
  for (const key of ["http.response.status_code", "http.status_code"]) {
    const raw = source[key];
    const value = typeof raw === "string" && /^[1-5][0-9]{2}$/.test(raw) ? Number(raw) : raw;
    if (Number.isInteger(value) && value >= 100 && value <= 599) attributes[key] = value;
  }
  const route = source["http.route"];
  if (typeof route === "string" && route.length <= 192 && route.startsWith("/") && route.split("/").every(segment => !segment || routeSegment.test(segment)) &&
      !/(?:^|\/)[a-fA-F0-9]{16,}(?:\/|$)/.test(route)) attributes["http.route"] = route;
  const { SpanKind } = sdkRequire("@opentelemetry/api");
  const target = source["url.path"] ?? source["http.target"];
  if (kind === SpanKind.SERVER && !attributes["http.route"]) {
    const path = pathShape(target);
    if (path) attributes["traceforge.http.path_template"] = path;
  }
  if (kind === SpanKind.CLIENT) {
    const raw = source["url.full"] ?? source["http.url"] ?? source.url;
    let url;
    try {
      if (typeof raw === "string" && raw.length <= 8192) url = new URL(raw);
    } catch {
      // An instrumentor may only provide a server address.
    }
    const host = url?.hostname || source["server.address"] || source["net.peer.name"];
    if (typeof host === "string" && host.length <= 253 && hostShape.test(host.toLowerCase())) {
      attributes["server.address"] = host.toLowerCase();
    }
    const peer = source["peer.service"];
    if (typeof peer === "string" && /^[a-z][a-z0-9_-]{0,63}$/.test(peer)) attributes["peer.service"] = peer;
    const path = url && ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.pathname : target;
    if (typeof path === "string" && path.length <= 8192) {
      const known = externalPath(attributes["server.address"], path.split(/[?#]/, 1)[0]);
      const template = known || pathShape(path);
      if (template) attributes["traceforge.http.path_template"] = template;
    }
  }
  const system = source["db.system.name"] ?? source["db.system"];
  if (system === "postgres" || databaseSystems.has(system)) {
    attributes["db.system.name"] = system === "postgres" ? "postgresql" : system;
    const statement = source["db.query.text"] ?? source["db.statement"];
    const verb = source["db.operation.name"] ?? source["db.operation"] ??
      (typeof statement === "string" ? statement.slice(0, 40).trimStart().split(/\s/, 1)[0] : "");
    if (typeof verb === "string" && databaseVerbs.has(verb.toUpperCase())) attributes["db.operation.name"] = verb.toUpperCase();
  }
  if (typeof source["traceforge.http.preflight"] === "boolean") attributes["traceforge.http.preflight"] = source["traceforge.http.preflight"];
  const business = source["traceforge.operation.name"];
  if (typeof business === "string" && operationName(business) === business) attributes["traceforge.operation.name"] = business;
  return attributes;
}

function serviceResource(directory = process.cwd()) {
  const { readFileSync } = require("node:fs");
  const { basename, join } = require("node:path");
  const { resourceFromAttributes } = sdkRequire("@opentelemetry/resources");
  let packageName;
  try {
    packageName = JSON.parse(readFileSync(join(directory, "package.json"), "utf8")).name;
  } catch {
    // The runtime also supports applications with no package manifest.
  }
  const serviceName = process.env.OTEL_SERVICE_NAME ||
    (typeof packageName === "string" && packageName) || basename(directory) || "node-app";
  return resourceFromAttributes({ "service.name": serviceName });
}

function spanProcessor(value, nextRuntime, runWithoutTracing, counts) {
  const { endpoint, key } = connection(value);
  const { ProtobufTraceSerializer } = sdkRequire("@opentelemetry/otlp-transformer");
  const { SpanKind } = sdkRequire("@opentelemetry/api");
  const { BatchSpanProcessor } = sdkRequire("@opentelemetry/sdk-trace");
  const exportTimeout = timeoutSetting("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", 60_000);
  const batchTimeout = timeoutSetting("OTEL_BSP_EXPORT_TIMEOUT", exportTimeout + 5_000);
  if (batchTimeout <= exportTimeout) {
    throw new ConfigurationError("OTEL_BSP_EXPORT_TIMEOUT must exceed OTEL_EXPORTER_OTLP_TRACES_TIMEOUT.");
  }
  const logSuccess = process.env.TRACEFORGE_LOG_EXPORTS === "1";

  const pending = new Set();
  const safeExporter = {
    export(spans, callback) {
      if (counts) counts.spansBatched += spans.length;
      const started = performance.now();
      const operation = Promise.resolve().then(() => {
        const sanitized = spans.map(span => {
          const nextSpan = span.attributes["next.span_type"];
          // The framework span measures cache/render work. Undici owns the
          // transport span, including the outgoing traceparent.
          const frameworkFetch = nextRuntime && span.instrumentationScope.name === "next.js" &&
            (nextSpan === "AppRender.fetch" || nextSpan === "internalFetch");
          const attributes = span[safeMetadata] ? { ...span.attributes } : safeSpanAttributes(span.attributes, span.kind);
          delete attributes["next.span_type"];
          const method = attributes["http.request.method"] ?? attributes["http.method"];
          const route = attributes["http.route"];
          const safeName = operationName(span.name);
          const explicit = span.attributes["traceforge.operation.source"] === "explicit" &&
            safeName !== "Application operation";
          if (explicit) attributes["traceforge.operation.source"] = "explicit";
          if (method && [method, `HTTP ${method}`, route && `${method} ${route}`].includes(span.name)) {
            attributes["traceforge.span.original_name"] = span.name;
          }
          return {
            resource: span.resource,
            instrumentationScope: span.instrumentationScope,
            parentSpanContext: span.parentSpanContext,
            kind: frameworkFetch ? SpanKind.INTERNAL : span.kind,
            startTime: span.startTime,
            endTime: span.endTime,
            droppedAttributesCount: span.droppedAttributesCount,
            droppedEventsCount: span.droppedEventsCount,
            droppedLinksCount: span.droppedLinksCount,
            name: explicit ? safeName : frameworkFetch ? "Next.js fetch" : method ? `HTTP ${method}` :
              span.instrumentationScope.name === "@opentelemetry/instrumentation-pg" ? "PostgreSQL operation" : safeName,
            attributes,
            events: [],
            links: (span.links ?? []).slice(0, 128).filter(({context}) =>
              /^[a-f0-9]{32}$/.test(context.traceId) && !/^0+$/.test(context.traceId) &&
              /^[a-f0-9]{16}$/.test(context.spanId) && !/^0+$/.test(context.spanId)
            ).map(({context}) => ({ context: { traceId: context.traceId, spanId: context.spanId, traceFlags: context.traceFlags } })),
            status: { code: span.status.code },
            spanContext: () => span.spanContext(),
          };
        });
        const payload = ProtobufTraceSerializer.serializeRequest(sanitized);
        if (!payload?.length) throw new Error("empty serialized protobuf batch");
        if (counts) counts.spansSerialized += spans.length;
        if (logSuccess) diagnostic(`[TraceForge] OTLP export sending ${spans.length} span(s)`);
        return runWithoutTracing(() =>
          deliver(endpoint, key, payload, spans.length, exportTimeout, ProtobufTraceSerializer, counts));
      }).then(
        receipt => {
          if (counts) {
            counts.spansAcknowledged += spans.length;
            if (receipt.retained === undefined) counts.batchesWithoutRetentionReceipt += 1;
            else counts.spansRetained += receipt.retained;
          }
          if (receipt.retained === 0) {
            diagnostic(`[TraceForge] OTLP batch decoded but retained no spans: ${spans.length} span(s)`);
          }
          if (logSuccess) {
            const elapsed = Math.round(performance.now() - started);
            diagnostic(`[TraceForge] OTLP export acknowledged: ${spans.length} span(s) in ${elapsed} ms (HTTP 200); ${receipt.description}`);
          }
          callback({ code: 0 });
        },
        failure => {
          if (counts) counts.batchesFailed += 1;
          const reason = failure instanceof ExportFailure ? failure.message : "network or serialization error";
          diagnostic(`[TraceForge] OTLP export failed: ${reason}; ${spans.length} span(s)`);
          callback({ code: 1, error: new Error(reason) });
        },
      ).finally(() => pending.delete(operation));
      pending.add(operation);
    },
    shutdown: async () => { await Promise.allSettled(pending); },
  };
  return new BatchSpanProcessor({
    exporter: safeExporter,
    scheduledDelayMillis: 1000,
    maxQueueSize: 2048,
    maxExportBatchSize: 256,
    exportTimeoutMillis: batchTimeout,
  });
}

function optionalInstrumentation(load, name) {
  try {
    return [load()];
  } catch (failure) {
    if (failure.code !== "MODULE_NOT_FOUND" || process.env.TRACEFORGE_LOG_EXPORTS === "1") {
      diagnostic(`[TraceForge] ${name} instrumentation unavailable`);
    }
    return [];
  }
}

function startTracing(dsn, nextRuntime, directory) {
  const { UndiciInstrumentation } = sdkRequire("@opentelemetry/instrumentation-undici");
  const { context } = sdkRequire("@opentelemetry/api");
  const { suppressTracing } = sdkRequire("@opentelemetry/core");
  const { HttpInstrumentation } = sdkRequire("@opentelemetry/instrumentation-http");
  const { NodeSDK } = sdkRequire("@opentelemetry/sdk-node");

  const config = {
    autoDetectResources: false,
    metricReaders: [],
    logRecordProcessors: [],
    resource: serviceResource(directory),
    spanProcessors: [spanProcessor(dsn, nextRuntime, callback =>
      context.with(suppressTracing(context.active()), callback))],
    instrumentations: [
      new HttpInstrumentation({
        disableIncomingRequestInstrumentation: nextRuntime,
        requestHook(span, request) {
          if (request.method === "OPTIONS" && request.headers) {
            span.setAttribute("traceforge.http.preflight", Boolean(request.headers.origin && request.headers["access-control-request-method"]));
          }
        },
      }),
      new UndiciInstrumentation(),
      ...optionalInstrumentation(() => new (sdkRequire("@opentelemetry/instrumentation-express").ExpressInstrumentation)(), "Express"),
      ...optionalInstrumentation(() => new (sdkRequire("@opentelemetry/instrumentation-pg").PgInstrumentation)(), "PostgreSQL"),
    ],
  };
  // NodeSDK's constructor installs a console logger when OTEL_LOG_LEVEL is
  // present. Keep the application's logger and restore the environment
  // synchronously before registering instrumentations.
  const logLevel = process.env.OTEL_LOG_LEVEL;
  let sdk;
  try {
    delete process.env.OTEL_LOG_LEVEL;
    sdk = new NodeSDK(config);
  } finally {
    if (logLevel !== undefined) process.env.OTEL_LOG_LEVEL = logLevel;
  }
  sdk.start();
  // Patch the built-ins before ESM resolves its HTTP exports.
  require("http");
  require("https");
  require("node:module").syncBuiltinESMExports();
  flushOnExit(() => sdk.shutdown());
}

function flushOnExit(shutdown) {
  let shuttingDown;
  const flush = () => shuttingDown ??= shutdown().catch(() => {
    diagnostic("[TraceForge] Telemetry shutdown did not complete");
  });
  process.once("beforeExit", () => void flush());
  for (const signal of ["SIGINT", "SIGTERM"]) {
    let deadline;
    const terminate = () => {
      clearTimeout(deadline);
      process.removeListener(signal, onSignal);
      process.kill(process.pid, signal);
    };
    const onSignal = () => {
      // Applications with signal handlers own their shutdown sequence.
      if (process.listenerCount(signal) > 1) return;
      if (deadline) return terminate();
      deadline = setTimeout(terminate, 10_000);
      void flush().finally(() => {
        if (process.listeners(signal).includes(onSignal)) terminate();
      });
    };
    process.on(signal, onSignal);
  }
}

function timeoutSetting(name, fallback) {
  const value = process.env[name];
  if (!value) return fallback;
  if (!/^\d{1,6}$/.test(value) || Number(value) < 1000 || Number(value) > 300_000) {
    throw new ConfigurationError(`${name} must be an integer from 1000 to 300000 milliseconds.`);
  }
  return Number(value);
}

function ExportFailure(message) {
  this.message = message;
}

async function deliver(endpoint, key, payload, spanCount, timeout, serializer, counts) {
  const signal = AbortSignal.timeout(timeout);
  const { setTimeout: delay } = require("node:timers/promises");
  try {
    for (let attempt = 0; attempt < 3; attempt++) {
      if (counts) counts.requestsAttempted += 1;
      const response = await fetch(endpoint, {
        method: "POST", redirect: "manual", signal, body: payload,
        headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/x-protobuf" },
      });
      if (response.status === 200) return await verifyReceipt(response, spanCount, serializer);
      await response.body?.cancel();
      if (attempt < 2 && [429, 502, 503, 504].includes(response.status)) {
        const retryAfter = response.headers.get("retry-after");
        const wait = retryAfter && /^\d{1,5}$/.test(retryAfter)
          ? Number(retryAfter) * 1000 : 250 * 2 ** attempt + Math.round(Math.random() * 150);
        await delay(wait, undefined, { signal });
        continue;
      }
      const hint = [401, 403].includes(response.status) ? " (check the workspace DSN)" : "";
      throw new ExportFailure(`HTTP ${response.status}${hint}`);
    }
  } catch (error) {
    if (signal.aborted) throw new ExportFailure("request timed out");
    throw error;
  }
}

async function verifyReceipt(response, spanCount, serializer) {
  if (response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/x-protobuf") {
    await response.body?.cancel();
    throw new ExportFailure("unexpected OTLP response content type");
  }
  const reader = response.body?.getReader();
  const chunks = [];
  let size = 0;
  if (reader) {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 65536) {
        await reader.cancel();
        throw new ExportFailure("OTLP response body exceeded limit");
      }
      chunks.push(value);
    }
  }
  let receipt;
  try {
    receipt = serializer.deserializeResponse(Buffer.concat(chunks, size));
  } catch {
    throw new ExportFailure("invalid OTLP response protobuf");
  }
  if (receipt?.partialSuccess?.rejectedSpans > 0) throw new ExportFailure("OTLP partial rejection");
  if (response.headers.get("x-traceforge-ingestion-mode") !== "lite") return { description: "storage unverified" };
  const decoded = response.headers.get("x-traceforge-decoded-spans");
  const stored = response.headers.get("x-traceforge-stored-spans");
  if (decoded !== String(spanCount) || !/^\d{1,4}$/.test(stored ?? "") || Number(stored) > spanCount) {
    throw new ExportFailure("inconsistent Lite ingestion receipt");
  }
  const retained = Number(stored);
  return { retained, description: retained ? `storage acknowledged for ${retained} span(s)` : "zero spans retained" };
}

function connection(value) {
  try {
    const endpoint = new URL(value);
    const key = decodeURIComponent(endpoint.hash.slice(1));
    const local = endpoint.origin === "http://127.0.0.1:8000";
    if ((!local && endpoint.protocol !== "https:") || endpoint.username || endpoint.password ||
        endpoint.pathname !== "/v1/traces" || endpoint.search || !/^[A-Za-z0-9._~-]{32,256}$/.test(key)) {
      throw new Error();
    }
    endpoint.hash = "";
    return { endpoint, key };
  } catch {
    throw new ConfigurationError("Invalid TRACEFORGE_DSN. Copy the connection URL from TraceForge Integrations.");
  }
}

async function doctor(send) {
  const { version } = require("./package.json");
  console.log(`Node.js ${process.versions.node}, TraceForge ${version}`);
  if (!supportedNode()) {
    diagnostic("TraceForge doctor requires Node.js 22.15 or later in the 22.x release line.");
    return 1;
  }
  loadLocalSettings();
  const { TraceFlags, SpanKind, SpanStatusCode } = sdkRequire("@opentelemetry/api");
  const { ProtobufTraceSerializer } = sdkRequire("@opentelemetry/otlp-transformer");
  if (globalThis[Symbol.for("opentelemetry.js.api.1")]?.trace) {
    console.log("An OpenTelemetry provider is already active in this process.");
  }
  const { createRequire } = require("node:module");
  const { resolve } = require("node:path");
  const appRequire = createRequire(resolve("package.json"));
  const present = ["express", "fastify", "next", "@sentry/nextjs", "@sentry/node", "@opentelemetry/sdk-node"].filter(name => {
    try {
      appRequire.resolve(name);
      return true;
    } catch {
      return false;
    }
  });
  console.log(`Detected libraries (presence only): ${present.join(", ") || "none"}`);
  let settings, timeout;
  try {
    settings = connection(process.env.TRACEFORGE_DSN);
    timeout = timeoutSetting("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", 60_000);
    if (timeoutSetting("OTEL_BSP_EXPORT_TIMEOUT", timeout + 5_000) <= timeout) {
      throw new ConfigurationError("OTEL_BSP_EXPORT_TIMEOUT must exceed OTEL_EXPORTER_OTLP_TRACES_TIMEOUT.");
    }
  } catch (failure) {
    diagnostic(failure.message);
    return 1;
  }
  console.log("Export configuration valid.");
  if (!send) {
    console.log("Run traceforge doctor --send to test delivery.");
    return 0;
  }
  const { randomBytes } = require("node:crypto");
  const traceId = randomBytes(16).toString("hex");
  const spanId = randomBytes(8).toString("hex");
  const now = Date.now();
  const timestamp = [Math.floor(now / 1000), (now % 1000) * 1_000_000];
  const span = {
    name: "traceforge.diagnostic",
    resource: serviceResource(),
    instrumentationScope: { name: "traceforge.diagnostic" },
    kind: SpanKind.INTERNAL,
    startTime: timestamp,
    endTime: timestamp,
    spanContext: () => ({ traceId, spanId, traceFlags: TraceFlags.SAMPLED }),
    status: { code: SpanStatusCode.UNSET },
    attributes: {}, events: [], links: [],
  };
  console.log(`Sending diagnostic trace ${traceId}.`);
  try {
    const payload = ProtobufTraceSerializer.serializeRequest([span]);
    const receipt = await deliver(settings.endpoint, settings.key, payload, 1, timeout, ProtobufTraceSerializer);
    console.log(`Export acknowledged; ${receipt.description}.`);
    if (receipt.retained === 0) return 1;
    console.log("Enter the trace ID in Workspace → Integrations to check retrieval for the selected service.");
    return 0;
  } catch (failure) {
    const reason = failure instanceof ExportFailure ? failure.message : "network or serialization error";
    diagnostic(`Export failed: ${reason}. Check credentials, backend availability and ingestion status.`);
    return 1;
  }
}

module.exports.doctor = doctor;
initialize();
