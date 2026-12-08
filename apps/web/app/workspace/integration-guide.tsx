"use client";

import { apiRequest } from "../api-request";

import { Activity, ArrowRight, Code2, Copy, Eye, EyeOff, Terminal } from "lucide-react";
import { liveRefresh, refreshIntervals, RefreshError } from "./live-refresh";
import { useEffect, useState } from "react";

export default function IntegrationGuide({ endpoint, token, authenticated, onUnlock, onExplore }: {
  endpoint: string; token: string; authenticated: boolean; onUnlock: () => void; onExplore: () => void;
}) {
  const [credential, setCredential] = useState("");
  const [connectionAttempt, setConnectionAttempt] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [serviceName, setServiceName] = useState("my-app");
  const [nodeOptions, setNodeOptions] = useState("");
  const [storageError, setStorageError] = useState(false);
  const [language, setLanguage] = useState<"node" | "next" | "python" | "otel">("node");
  const [packageManager, setPackageManager] = useState<"npm" | "pnpm" | "yarn" | "bun">("npm");
  const [pythonManager, setPythonManager] = useState<"pip" | "uv" | "poetry">("pip");
  const [pythonFramework, setPythonFramework] = useState<"fastapi" | "flask" | "django">("fastapi");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  const [delivery, setDelivery] = useState<{ connected: boolean; latest_span_start_ms: string | null } | null>();

  const [deliveryUnavailable, setDeliveryUnavailable] = useState(false);
  const [deliveryRevision, setDeliveryRevision] = useState(0);

  async function refreshDelivery(signal: AbortSignal) {
    const [deliveryResult, healthResult] = await Promise.allSettled([
      apiRequest("integrations/status", {
        headers: token ? { authorization: `Bearer ${token}` } : undefined,
        cache: "no-store", signal,
      }).then(response => {
        if (!response.ok) throw new RefreshError(response, "Delivery status unavailable");
        return response.json();
      }),
      apiRequest("ingestion/status", { cache: "no-store", signal })
        .then(response => response.ok ? response.json() : null),
    ]);
    if (signal?.aborted) return;
    setDelivery(previous => deliveryResult.status === "fulfilled" ? deliveryResult.value : previous ?? null);
    setDeliveryUnavailable(deliveryResult.status === "rejected");
    if (deliveryResult.status === "rejected") throw deliveryResult.reason;
    setStorageError(healthResult.status === "fulfilled" && healthResult.value?.writerUnavailable === true);
  }

  useEffect(() => {
    if (!authenticated) return;
    return liveRefresh(refreshIntervals.Integrations, refreshDelivery);
  }, [authenticated, token, deliveryRevision]);

  const safeServiceName = serviceName.replace(/[^A-Za-z0-9_.-]/g, "-").slice(0, 128) || "my-app";
  const preload = "--require=@traceforge-cloud/node";
  const existingOptions = nodeOptions.trim();
  const combinedOptions = existingOptions.split(/\s+/).includes(preload) ? existingOptions :
    [existingOptions, preload].filter(Boolean).join(" ");
  const optionsQuote = ['"', "'", "`"].find(quote => !combinedOptions.includes(quote));
  const unsupportedEnvFlag = /(?:^|[\s"'])--env-file(?:-if-exists)?(?:=|[\s"']|$)/.test(combinedOptions);
  const validOptions = optionsQuote !== undefined && !/[\r\n]/.test(combinedOptions) && !unsupportedEnvFlag;
  const usesPreload = language === "node" || language === "next";
  const runtimeSettings = [`OTEL_SERVICE_NAME=${safeServiceName}`, "TRACEFORGE_LOG_EXPORTS=1",
    ...(usesPreload && validOptions ? [`NODE_OPTIONS=${optionsQuote}${combinedOptions}${optionsQuote}`] : []),
  ];
  const otelSettings = (key: string) => [
    `OTEL_SERVICE_NAME=${safeServiceName}`,
    "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf",
    `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${endpoint}`,
    `OTEL_EXPORTER_OTLP_TRACES_HEADERS=authorization=Bearer%20${key}`,
    "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=none",
  ].join("\n");
  const connectionUrl = credential && endpoint ? `${endpoint}#${encodeURIComponent(credential)}` : "";
  const environment = language === "otel" ? otelSettings(encodeURIComponent(credential)) :
    [`TRACEFORGE_DSN=${JSON.stringify(connectionUrl)}`, ...runtimeSettings].join("\n");

  useEffect(() => {
    setCredential("");
    setLoading(false);
    setRevealed(false);
    setStatus("");
    if (!authenticated || !endpoint) return;
    const controller = new AbortController();
    setLoading(true);
    apiRequest("integrations/ingestion-key", {
      headers: token ? { authorization: `Bearer ${token}` } : undefined,
      cache: "no-store", signal: controller.signal,
    }).then(async response => {
      if (!response.ok) throw new Error(response.status === 401 ? "Sign in again to retrieve your connection URL." : "Connection URL unavailable.");
      const { key } = await response.json();
      if (typeof key !== "string" || !key) throw new Error("Connection URL unavailable.");
      if (!controller.signal.aborted) setCredential(key);
    }).catch(error => {
      if (!controller.signal.aborted) setStatus(error.message || "Connection URL unavailable.");
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [authenticated, connectionAttempt, endpoint, token]);

  async function copySetting(value: string, confirmation: string) {
    try {
      await navigator.clipboard.writeText(value);
      setStatus(confirmation);
    } catch {
      setStatus("Clipboard unavailable. Select and copy the value manually.");
    }
  }

  const options = [
    { id: "node", name: "Node.js", detail: "Plain Node.js, Express, Fastify", icon: Code2 },
    { id: "next", name: "Next.js", detail: "Node.js server runtime", icon: Code2 },
    { id: "python", name: "Python", detail: "Python 3.10+", icon: Terminal },
    { id: "otel", name: "OpenTelemetry", detail: "Existing instrumentation", icon: Activity },
  ] as const;
  const javascript = language === "node" || language === "next";
  const install = javascript ? `${packageManager} ${packageManager === "npm" ? "install" : "add"} @traceforge-cloud/node` :
    language === "python" ? ({pip: "python -m pip install traceforge-observability", uv: "uv add traceforge-observability", poetry: "poetry add traceforge-observability"}[pythonManager]) : "";
  const connected = Boolean(delivery?.connected);
  const deliveryLabel = storageError ? "Trace storage unavailable" : delivery === undefined ? "Checking delivery" : delivery === null ? "Status unavailable" :
    connected ? "Traces received" : "Not connected yet";

  return <article className="panel guide integration-guide">
    <div className="integration-heading">
      <div>
        <h2>Connect an app</h2>
        <p>Choose your runtime to send traces to this workspace.</p>
      </div>
      {authenticated && <div className="integration-delivery">
        <span className={connected && !storageError ? "integration-indicator connected" : "integration-indicator"} role="status">{deliveryLabel}</span>
        {deliveryUnavailable && delivery && <small>Delivery status could not be refreshed.</small>}
        <button type="button" onClick={() => setDeliveryRevision(value => value + 1)}>Refresh</button>
        {delivery?.latest_span_start_ms && <small>
          Latest span started {new Date(Number(delivery.latest_span_start_ms)).toLocaleString()}
        </small>}
      </div>}
    </div>

    <fieldset className="integration-options">
      <legend>1. Choose your runtime</legend>
      {options.map(({ id, name, detail, icon: Icon }) => <label key={id} className="integration-option">
        <input type="radio" name="integration-runtime" value={id} checked={language === id} onChange={() => {
          setLanguage(id);
          setRevealed(false);
          setStatus("");
        }}/>
        <Icon size={18} aria-hidden="true"/>
        <span><strong>{name}</strong><small>{detail}</small></span>
      </label>)}
    </fieldset>

    <section className="integration-step">
      <h3>2. Install the SDK</h3>
      {install ? <>
        <p>Run this in your application directory. <a href={javascript ? "https://www.npmjs.com/package/@traceforge-cloud/node" : "https://pypi.org/project/traceforge-observability/"}>Package registry</a></p>
        {javascript && <label>Package manager{" "}<select value={packageManager}
          onChange={event => setPackageManager(event.target.value as typeof packageManager)}>
          <option value="npm">npm</option><option value="pnpm">pnpm</option><option value="yarn">Yarn</option><option value="bun">Bun (package manager only)</option>
        </select></label>}
        {javascript && <p>Requirements: Node.js 22.x. Bun package-manager compatibility is not yet verified; the application must run on Node.js, not the Bun runtime.</p>}
        {language === "python" && <>
          <p>Requirements: Python 3.10+, an active application virtual environment, and compatible OpenTelemetry dependencies. Check your existing environment before installing.</p>
          <label>Package manager{" "}<select value={pythonManager} onChange={event => setPythonManager(event.target.value as typeof pythonManager)}>
            <option value="pip">pip</option><option value="uv">uv</option><option value="poetry">Poetry</option>
          </select></label>
          <pre><code>python --version{"\n"}python -m pip check</code></pre>
          <p>On macOS or Linux, if Python is not on PATH as python, use python3. If needed, create and activate a virtual environment with python3 -m venv .venv and source .venv/bin/activate. On Windows use py -m venv .venv and <code>.venv\\Scripts\\activate</code>.</p>
        </>}
        <div className="integration-command">
          <pre><code>{install}</code></pre>
          <button type="button" onClick={() => void copySetting(install, "Install command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
        </div>
      </> : <p>Use your existing initialized OpenTelemetry SDK and OTLP/HTTP protobuf exporter. This setup requires no TraceForge package.</p>}
    </section>

    <section className="integration-step">
      <h3>3. Your connection URL</h3>
      <p>Keep this credential in your server environment. Anyone with the URL can send traces to your workspace.</p>
      {endpoint.startsWith("http:") && <p>This connection URL is available to applications on the same machine as the API.</p>}
      {!endpoint ? <p role="status">Remote apps need a public HTTPS ingestion endpoint.</p> :
        !authenticated ? <button type="button" className="accent" onClick={onUnlock}>Unlock workspace to connect</button> :
        loading ? <p role="status">Loading your connection URL…</p> : !connectionUrl ?
          <button type="button" onClick={() => setConnectionAttempt(value => value + 1)}>Retry connection setup</button> : <>
          <div className="controls">
            <input className="integration-url" aria-label="Workspace connection URL" readOnly autoComplete="off"
              value={connectionUrl} type={revealed ? "text" : "password"}/>
            <button type="button" onClick={() => setRevealed(value => !value)}>
              {revealed ? <EyeOff size={16}/> : <Eye size={16}/>} {revealed ? "Hide URL" : "Show URL"}
            </button>
            <button type="button" onClick={() => void copySetting(connectionUrl, "Connection URL copied.")}>Copy connection URL</button>
          </div>
          <div className="integration-config">
            <label>Service name<input value={serviceName} onChange={event => setServiceName(event.target.value)} maxLength={128}/></label>
            {usesPreload && <label>Existing NODE_OPTIONS (optional)
              <input placeholder="--max-old-space-size=4096" value={nodeOptions} onChange={event => setNodeOptions(event.target.value)}/>
            </label>}
          </div>
          <pre><code>{revealed ? environment : language === "otel" ? otelSettings("••••••••")
            : ['TRACEFORGE_DSN="••••••••"', ...runtimeSettings].join("\n")}</code></pre>
          {usesPreload && !validOptions && <p role="alert">{unsupportedEnvFlag ? "Pass --env-file directly to node. Remove it from NODE_OPTIONS." : "Review the quoting and line breaks in NODE_OPTIONS."}</p>}
          <button type="button" className="accent" disabled={usesPreload && !validOptions}
            onClick={() => void copySetting(environment, "Environment variables copied.")}>
            <Copy size={16}/> Copy all environment variables
          </button>
        </>}
      <p className="integration-feedback" role="status">{status}</p>
    </section>

    <section className="integration-step">
      <h3>Start your app</h3>
      {language === "node" && <>
        <p>Use your usual start command if your host injects the environment. For a local <code>.env</code>, replace <code>server.js</code> with your entry file.</p>
        <pre><code>node --env-file=.env --require @traceforge-cloud/node server.js</code></pre>
        <p>For hosted apps, set these variables in your host and keep your usual startup command. Enter your existing <code>NODE_OPTIONS</code> above to include them.</p>
      </>}
      {language === "next" && <>
        <p>For a Next.js 15 or 16 Node.js server, export these settings before running your usual dev, build, or start command from the app directory. Node reads <code>NODE_OPTIONS</code> before Next.js loads <code>.env.local</code>.</p>
        <p>TraceForge can forward sampled server transactions from Sentry 10 even when its Sentry DSN is unset. For other existing OpenTelemetry providers, use their exporter configuration or Collector.</p>
        <p>With export logging enabled, check stderr for Sentry pipeline counts and an OTLP receipt. A provider startup message confirms initialization. The receipt shows delivery.</p>
      </>}
      {language === "python" && <>
        <label>Framework{" "}<select value={pythonFramework}
          onChange={event => setPythonFramework(event.target.value as typeof pythonFramework)}>
          <option value="fastapi">FastAPI</option><option value="flask">Flask</option><option value="django">Django</option>
        </select></label>
        <p>Run from the directory containing your application’s local <code>.env</code>.</p>
        <pre><code>{(pythonManager === "uv" ? "uv run " : pythonManager === "poetry" ? "poetry run " : "") + {fastapi: "traceforge-run python -m uvicorn main:app", flask: "traceforge-run python -m flask --app app run", django: "traceforge-run python manage.py runserver"}[pythonFramework]}</code></pre>
        <p>Replace the module and arguments with your actual application start command. For Docker or Render, add the package to your dependency manifest, rebuild, set the generated variables on the backend service, and prefix your existing start command with traceforge-run.</p>
        <p>After installation run python -m pip check (or uv pip check). If dependencies conflict or an existing tracing provider is active, use the OpenTelemetry integration instead of installing a second provider.</p>
      </>}
      {language === "otel" && <p>Start the app with its existing OpenTelemetry instrumentation enabled.</p>}
    </section>

    <div className="integration-footer">
      <p>Send a request to your app, then filter Trace Explorer by the service name you selected. Workspace-wide delivery status may reflect another application; confirm a fresh trace from this service.</p>
      <button type="button" onClick={onExplore}>Open Trace Explorer <ArrowRight size={16} aria-hidden="true"/></button>
    </div>
    <details><summary>Troubleshoot missing traces</summary>
      <p>Check your app’s stderr for startup and delivery diagnostics. Keep connection credentials in the server environment. Refresh delivery status after sending a request.</p>
    </details>
    <details><summary>Local development endpoints</summary>
      <pre>{`OTLP/HTTP  http://localhost:4318/v1/traces
OTLP/gRPC  localhost:4317
Zipkin     http://localhost:9411/api/v2/spans`}</pre>
    </details>
  </article>;
}
