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
  const [packageManager, setPackageManager] = useState<"npm" | "pnpm" | "yarn">("npm");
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
  const runtimeSettings = [`OTEL_SERVICE_NAME=${safeServiceName}`, "TRACEFORGE_LOG_EXPORTS=1",
    ...(language === "node" && validOptions ? [`NODE_OPTIONS=${optionsQuote}${combinedOptions}${optionsQuote}`] : []),
  ];
  const otelSettings = (key: string) => [
    `OTEL_SERVICE_NAME=${safeServiceName}`,
    "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf",
    `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${endpoint}`,
    `OTEL_EXPORTER_OTLP_TRACES_HEADERS=authorization=Bearer%20${key}`,
    "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=none",
    "OTEL_METRICS_EXPORTER=none",
    "OTEL_LOGS_EXPORTER=none",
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
    language === "python" ? "pip install traceforge-observability" : "";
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
          <option value="npm">npm</option><option value="pnpm">pnpm</option><option value="yarn">Yarn</option>
        </select></label>}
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
            {language === "node" && <label>Existing NODE_OPTIONS (optional)
              <input placeholder="--max-old-space-size=4096" value={nodeOptions} onChange={event => setNodeOptions(event.target.value)}/>
            </label>}
          </div>
          <pre><code>{revealed ? environment : language === "otel" ? otelSettings("••••••••")
            : ['TRACEFORGE_DSN="••••••••"', ...runtimeSettings].join("\n")}</code></pre>
          {language === "node" && !validOptions && <p role="alert">{unsupportedEnvFlag ? "Pass --env-file directly to node. Remove it from NODE_OPTIONS." : "Review the quoting and line breaks in NODE_OPTIONS."}</p>}
          <button type="button" className="accent" disabled={language === "node" && !validOptions}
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
        <p>Put the server settings in <code>.env.local</code> or in your host’s environment. Remove any TraceForge preload from <code>NODE_OPTIONS</code>.</p>
        <p>Add <code>"@traceforge-cloud/node"</code> to <code>serverExternalPackages</code> in your Next.js config.</p>
        <p>Add this to <code>instrumentation.ts</code> beside your App Router directory, then use your usual Next.js dev, build and start commands. For standalone output, inject the settings into the server process environment.</p>
        <pre><code>{`export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    await import("@traceforge-cloud/node");
  }
}`}</code></pre>
        <p>For an app with Sentry or an existing OpenTelemetry provider, choose OpenTelemetry and configure that provider’s exporter.</p>
      </>}
      {language === "python" && <>
        <label>Framework{" "}<select value={pythonFramework}
          onChange={event => setPythonFramework(event.target.value as typeof pythonFramework)}>
          <option value="fastapi">FastAPI</option><option value="flask">Flask</option><option value="django">Django</option>
        </select></label>
        <p>Run from the directory containing your application’s local <code>.env</code>.</p>
        <pre><code>{{ fastapi: "traceforge-run uvicorn main:app", flask: "traceforge-run flask --app app run",
          django: "traceforge-run python manage.py runserver" }[pythonFramework]}</code></pre>
      </>}
      {language === "otel" && <p>Start the app with its existing OpenTelemetry instrumentation enabled.</p>}
    </section>

    <div className="integration-footer">
      <p>Send a request to your app, then check the trace in Trace Explorer.</p>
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
