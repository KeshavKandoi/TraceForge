"use client";

import { apiRequest } from "../api-request";

import { Copy, Eye, EyeOff } from "lucide-react";
import { liveRefresh, refreshDelay, RefreshError } from "./live-refresh";
import { useCallback, useEffect, useRef, useState } from "react";
import type { Detail } from "./trace-timing";

export default function IntegrationGuide({ endpoint, token, authenticated, multiUser, onUnlock, onTrace }: {
  endpoint: string; token: string; authenticated: boolean; multiUser: boolean; onUnlock: () => void; onTrace: (id: string) => void;
}) {
  const [credential, setCredential] = useState("");
  const [connectionAttempt, setConnectionAttempt] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [serviceName, setServiceName] = useState("my-app");
  const [nodeOptions, setNodeOptions] = useState("");
  const [debug, setDebug] = useState(false);
  const [deployment, setDeployment] = useState<"local" | "docker" | "compose" | "managed" | "vps" | "kubernetes" | "serverless" | "edge" | "browser">("local");
  const [nodeFramework, setNodeFramework] = useState<"node" | "express" | "fastify" | "typescript">("node");
  const [usage, setUsage] = useState<{backend: string; remaining: number; budget: number; attempts?: number; read_remaining?: number}>();
  const [quotaUnavailable, setQuotaUnavailable] = useState(false);
  const [delivery, setDelivery] = useState("loading");
  const [rotating, setRotating] = useState(false);
  const [refreshVersion, setRefreshVersion] = useState(0);

  const [language, setLanguage] = useState<"node" | "next" | "python" | "otel">("node");
  const [startupInput, setStartupInput] = useState("");
  const [startedAt, setStartedAt] = useState<number>();
  const [checking, setChecking] = useState(false);
  const verificationRequest = useRef<AbortController | null>(null);
  const [probeId, setProbeId] = useState("");
  const [verification, setVerification] = useState<{ id: string; service: string; runtime: string; message: string; found?: boolean; diagnostic?: boolean; problem?: boolean }>();
  const [pythonManager, setPythonManager] = useState<"python" | "python3" | "uv" | "poetry" | "py">("python");
  const [packageManager, setPackageManager] = useState<"npm" | "pnpm" | "yarn" | "bun">("npm");
  const [pythonFramework, setPythonFramework] = useState<"fastapi" | "fastapi-legacy" | "flask" | "django" | "standalone">("fastapi");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);

  const refreshDelivery = useCallback(async (signal: AbortSignal) => {
    const options = { headers: token ? { authorization: `Bearer ${token}` } : undefined, signal };
    const check = async (path: string) => {
      const response = await apiRequest(path, options);
      if (!response.ok) throw new RefreshError(response, "Status unavailable");
      return response.json();
    };
    const [health, quota] = await Promise.allSettled([check("ingestion/status"), check("storage/usage")]);
    if (signal.aborted) return;
    setUsage(quota.status === "fulfilled" ? quota.value : undefined);
    setQuotaUnavailable(quota.status === "rejected");
    setDelivery(health.status === "fulfilled" ? health.value?.status ?? "unknown" : "unavailable");
    if (health.status === "rejected") throw health.reason;
    if (quota.status === "rejected") throw quota.reason;
  }, [token]);

  useEffect(() => {
    if (!authenticated || deployment === "browser") return;
    return liveRefresh(refreshDelay("Integrations"), refreshDelivery);
  }, [authenticated, deployment, refreshDelivery, refreshVersion]);

  async function rotateKey() {
    if (rotating || !window.confirm("Revoke the current workspace key immediately? Every exporter must be updated with the replacement.")) return;
    setRotating(true);
    setRevealed(false);
    setCredential("");
    setVerification(undefined);
    setStartedAt(undefined);
    try {
      const reply = await apiRequest("integrations/rotate", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      if (!reply.ok) throw new Error();
      const { key } = await reply.json();
      if (!key || typeof key !== "string") throw new Error();
      setCredential(key);
      setStatus("Key rotated. Replace the configuration in every exporter and restart them.");
    } catch {
      setStatus("Rotation could not be confirmed. Reload the current key before trying again.");
    } finally {
      setRotating(false);
    }
  }

  const safeServiceName = serviceName.replace(/[^A-Za-z0-9_.-]/g, "-").slice(0, 128) || "my-app";
  const traceId = probeId.trim().toLowerCase();
  const probeResult = (verification?.id === traceId || verification?.id === "") && verification?.service === safeServiceName && verification.runtime === language ? verification : undefined;

  useEffect(() => {
    setChecking(false);
    return () => verificationRequest.current?.abort();
  }, [authenticated, deployment, language, safeServiceName, startedAt, token]);

  function beginVerification() {
    verificationRequest.current?.abort();
    const controller = new AbortController();
    verificationRequest.current = controller;
    setChecking(true);
    return controller.signal;
  }

  async function verifyTrace() {
    const result = { id: traceId, service: safeServiceName, runtime: language };
    if (!/^[a-f0-9]{32}$/.test(traceId)) return;
    const signal = beginVerification();
    setVerification({ ...result, message: "Looking up the trace…" });
    try {
      const response = await apiRequest(`traces/${traceId}`, {
        headers: token ? { authorization: `Bearer ${token}` } : undefined, signal,
      }, 6000);
      if (signal.aborted) return;
      if (response.status === 404) {
        setVerification({ ...result, message: "Trace not found in this workspace. Check the CLI receipt and retry after ingestion completes." });
        return;
      }
      if (!response.ok) throw new Error();
      const trace: Detail = await response.json();
      if (signal.aborted) return;
      const now = BigInt(Date.now()) * 1_000_000n;
      const freshnessWindow = 15n * 60n * 1_000_000_000n;
      const fresh = trace.trace_id === traceId ? trace.spans.filter(span =>
        span.service === result.service && BigInt(span.start_ns) >= (startedAt ? BigInt(startedAt) * 1_000_000n : now - freshnessWindow) && BigInt(span.start_ns) <= now + freshnessWindow) : [];
      const diagnosticOnly = fresh.length > 0 && fresh.every(span => (span.span_name ?? span.operation) === "traceforge.diagnostic");
      const found = fresh.length > 0 && (diagnosticOnly || startedAt !== undefined);
      setVerification({ ...result, found, diagnostic: diagnosticOnly, message: found ?
        "Fresh trace is stored and queryable for this service in this workspace." +
          (diagnosticOnly ? " This verifies the diagnostic export. Send an application request to verify its instrumentation." :
            " This verifies a retained application trace for the selected service.") :
        fresh.length ? "Start verification, then send an application request." :
          "This trace has no matching span in the verification window. Check the service name and run a fresh test." });
    } catch {
      if (!signal.aborted) setVerification({ ...result, problem: true, message: "Trace lookup unavailable. Check workspace access and trace storage, then retry." });
    } finally {
      if (!signal.aborted) setChecking(false);
    }
  }

  async function checkApplication() {
    if (startedAt === undefined) return;
    const result = { id: "", service: safeServiceName, runtime: language };
    const since = BigInt(startedAt) * 1_000_000n;
    const signal = beginVerification();
    const headers = token ? { authorization: `Bearer ${token}` } : undefined;
    const finish = (message: string, id = "", found = false, problem = false) => {
      if (signal.aborted) return;
      setVerification({ ...result, id, found, problem, message });
      if (id) setProbeId(id);
    };
    try {
      const list = await apiRequest(`traces?minutes=15&limit=12&service=${encodeURIComponent(safeServiceName)}`, { headers, signal }, 6000);
      if (!list.ok) throw new Error();
      const { items }: { items: { trace_id: string; start_ns: string }[] } = await list.json();
      const candidates = items.filter(item => /^[a-f0-9]{32}$/.test(item.trace_id) && BigInt(item.start_ns) >= since).slice(0, 4);
      const inspected = await Promise.allSettled(candidates.map(async item => {
        const response = await apiRequest(`traces/${item.trace_id}`, { headers, signal }, 6000);
        if (response.status === 404) return false;
        if (!response.ok) throw new Error();
        const detail: Detail = await response.json();
        return detail.trace_id === item.trace_id && detail.spans.some(span =>
          span.service === safeServiceName && BigInt(span.start_ns) >= since &&
          BigInt(span.start_ns) <= BigInt(Date.now() + 60_000) * 1_000_000n &&
          (span.span_name ?? span.operation) !== "traceforge.diagnostic");
      }));
      const match = inspected.findIndex(item => item.status === "fulfilled" && item.value);
      if (match >= 0) finish("Fresh application trace received for the selected service.", candidates[match].trace_id, true);
      else if (inspected.some(item => item.status === "rejected")) throw new Error();
      else finish("No fresh application trace found yet. Check the application logs for SDK initialization, then send another request.");
    } catch {
      finish("Trace lookup is unavailable. Check workspace access or retry.", "", false, true);
    } finally {
      if (!signal.aborted) setChecking(false);
    }
  }

  const preload = "--require=@traceforge-cloud/node";
  const existingOptions = nodeOptions.trim();
  const combinedOptions = /(?:^|\s)(?:--require(?:=|\s+)|-r\s+)['" ]?@traceforge-cloud\/node(?:['"]?(?=\s|$))/.test(existingOptions) ? existingOptions :
    [existingOptions, preload].filter(Boolean).join(" ");
  const optionsQuote = (/[$`\\]/.test(combinedOptions) ? ["'"] : ['"', "'"]).find(quote => !combinedOptions.includes(quote));
  const unsupportedEnvFlag = /(?:^|[\s"'])--env-file(?:-if-exists)?(?:=|[\s"']|$)/.test(combinedOptions);
  const validOptions = optionsQuote !== undefined && !/[\r\n]/.test(combinedOptions) && !unsupportedEnvFlag;
  const browser = deployment === "browser";
  const edge = deployment === "edge";
  const reachableEndpoint = Boolean(endpoint) && (deployment === "local" || endpoint.startsWith("https:"));
  const restrictedRuntime = deployment === "serverless" || deployment === "edge" || browser;
  const usesPreload = language === "node" || language === "next";
  const runtimeSettings = [`OTEL_SERVICE_NAME=${safeServiceName}`, ...(debug ? ["TRACEFORGE_LOG_EXPORTS=1"] : []),
    ...(usesPreload && validOptions ? [`NODE_OPTIONS=${optionsQuote}${combinedOptions}${optionsQuote}`] : []),
  ];
  const otelSettings = (key: string) => [
    `OTEL_SERVICE_NAME=${safeServiceName}`,
    "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf",
    `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${endpoint}`,
    `OTEL_EXPORTER_OTLP_TRACES_HEADERS=authorization=Bearer%20${key}`,
    "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=none",
  ].join("\n");
  const connectionUrl = credential && endpoint ? `${endpoint}#${encodeURIComponent(credential)}` : "";
  const collectorSettings = (key: string) => `TRACEFORGE_OTLP_ENDPOINT=${endpoint}\nTRACEFORGE_INGESTION_KEY=${JSON.stringify(key)}`;
  const environment = edge ? collectorSettings(credential) : language === "otel" ? otelSettings(encodeURIComponent(credential)) :
    [`TRACEFORGE_DSN=${JSON.stringify(connectionUrl)}`, ...runtimeSettings].join("\n");

  useEffect(() => {
    setCredential("");
    setLoading(false);
    setRevealed(false);
    setStatus("");
    if (!authenticated || !reachableEndpoint || browser) return;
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
  }, [authenticated, browser, connectionAttempt, endpoint, reachableEndpoint, token]);

  async function copySetting(value: string, confirmation: string) {
    try {
      await navigator.clipboard.writeText(value);
      setStatus(confirmation);
    } catch {
      setStatus("Clipboard unavailable. Select and copy the value manually.");
    }
  }

  const options = [
    ["node", "Node.js"], ["next", "Next.js"], ["python", "Python"], ["otel", "Existing OpenTelemetry"],
  ] as const;
  const javascript = language === "node" || language === "next";
  const pythonExtra = { fastapi: "", "fastapi-legacy": "[fastapi]", flask: "[flask]", django: "[django]", standalone: "" }[pythonFramework];
  const pythonPackage = `"traceforge-observability${pythonExtra}>=0.1.4,<0.2"`;
  const install = javascript ? `${packageManager} ${packageManager === "npm" ? "install" : "add"} @traceforge-cloud/node@0.1.7` :
    language === "python" ? ({
      python: `python -m pip install ${pythonPackage}`,
      python3: `python3 -m pip install ${pythonPackage}`,
      py: `py -m pip install ${pythonPackage}`,
      uv: `uv add ${pythonPackage}`,
      poetry: `poetry add ${pythonPackage}`,
    })[pythonManager] : "";
  const pythonPrefix = (pythonManager === "uv" ? "uv run " : pythonManager === "poetry" ? "poetry run " : "") + "traceforge-run ";
  const defaultCommand = language === "python" ? pythonPrefix + {
    fastapi: "python -m uvicorn YOUR_MODULE:app",
    "fastapi-legacy": "python -m uvicorn YOUR_MODULE:app",
    flask: "python -m flask --app YOUR_MODULE run",
    django: "python manage.py runserver",
    standalone: "python -m YOUR_MODULE",
  }[pythonFramework] : language === "node" && nodeFramework !== "typescript" && deployment === "local" ?
    "node YOUR_ENTRY.js" :
    language === "next" || language === "node" ? {
      npm: deployment === "local" ? "npm run dev" : "npm start",
      pnpm: deployment === "local" ? "pnpm dev" : "pnpm start",
      yarn: deployment === "local" ? "yarn dev" : "yarn start",
      bun: deployment === "local" ? "npm run dev" : "npm start",
    }[packageManager] : "";
  const deploymentInstructions = {
    local: "Export these settings in the terminal that starts the application. In a POSIX shell, prefix each assignment with export.",
    docker: "Install the declared dependency during the application image build. Set secrets at container runtime.",
    compose: "Set the environment on the application service in compose.yaml. Preserve its image entrypoint and override fields.",
    managed: "Install the committed dependencies in the build step. Set variables in the application environment and update its Start Command if needed.",
    vps: "Install dependencies for the service account. Set variables in the process manager and use the launcher from the application’s environment.",
    kubernetes: "Install the dependency in the application image. Set credentials with a Secret. If the workload overrides startup, preserve its command and args and update the application launcher.",
    serverless: "Configure a server-side exporter or Collector supported by your function runtime. Use the runtime’s invocation flush lifecycle. Direct provider delivery needs verification.",
    edge: "Use native telemetry or an edge-compatible exporter. For OTLP/HTTP JSON or gRPC sources, use a Collector to convert to uncompressed OTLP/HTTP protobuf. Keep its TraceForge credential on the Collector.",
    browser: "For a static site, instrument its server-side API or backend. Keep the workspace ingestion key in a server environment.",
  }[deployment];
  const container = deployment === "docker" || deployment === "compose" || deployment === "kubernetes";
  const uvicorn = pythonFramework === "fastapi" || pythonFramework === "fastapi-legacy";
  const fallbackLaunch = uvicorn ? ["python", "-m", "uvicorn", "YOUR_MODULE:app", "--host", "0.0.0.0", "--port", "8000"] :
    language === "python" ? defaultCommand.slice(pythonPrefix.length).split(" ") :
    ["YOUR_EXECUTABLE", "YOUR_ARGUMENT"];
  const custom = startupInput.trim();
  const dockerMatch = /^(CMD|ENTRYPOINT)\s+(\[.*\])$/s.exec(custom);
  let launch = fallbackLaunch;
  let safeStartup = true;
  if (container && custom) {
    try {
      const parsed: unknown = JSON.parse(dockerMatch?.[2] ?? custom);
      if (!Array.isArray(parsed) || !parsed.length || !parsed.every(arg => typeof arg === "string" && !arg.includes("\0")) || !parsed[0]) throw new Error();
      launch = parsed;
      const program = (launch[1] === "run" && /^(uv|poetry)$/.test(launch[0]) ? launch[2] : launch[0])?.split("/").at(-1);
      if (language === "python" && !/^(python[\d.]*|uvicorn|gunicorn|flask|django-admin|traceforge-run)$/.test(program ?? "")) {
        safeStartup = false;
      }
    } catch { safeStartup = false; }
  }
  const managedPrefix = /^(uv|poetry) run +/.exec(custom);
  const executable = custom.slice(managedPrefix?.[0].length ?? 0);
  // Keep shell text and its argument boundaries intact. Only wrap a single,
  // recognizable Python command. Deployments with shell logic need a manual edit.
  if (!container && language === "python" && custom) {
    safeStartup = !/[;&|<>$`\r\n]/.test(custom) &&
      /^(?:(?:[^\s]+\/)?(?:python[\d.]*|py|uvicorn|gunicorn|flask|django-admin|traceforge-run))(?:\s|$)/.test(executable);
  }
  const launchPrefix = pythonPrefix.trim().split(" ");
  const dockerDirective = dockerMatch?.[1] ?? "CMD";
  const beforeArgs = launch;
  const afterArgs = language === "python" && launch[0] !== "traceforge-run" && launch[2] !== "traceforge-run"
    ? (launch[1] === "run" && (launch[0] === "uv" || launch[0] === "poetry")
        ? [...launch.slice(0, 2), "traceforge-run", ...launch.slice(2)] : [...(custom ? ["traceforge-run"] : launchPrefix), ...launch])
    : launch;
  const dockerBefore = `${dockerDirective} ${JSON.stringify(beforeArgs)}`;
  const dockerAfter = `${dockerDirective} ${JSON.stringify(afterArgs)}`;
  const startCommand = custom && language === "python" ?
    (/^traceforge-run(?:\s|$)/.test(executable) ? custom :
      managedPrefix ? managedPrefix[0] + "traceforge-run " + executable : "traceforge-run " + custom) : custom || defaultCommand;
  const composeExample = `services:\n  app:\n    env_file: .env.traceforge\n    ${dockerDirective === "ENTRYPOINT" ? "entrypoint" : "command"}: ${JSON.stringify(afterArgs)}`;
  const containerCommands = deployment === "compose" ? "docker compose up -d --build YOUR_SERVICE" :
    "docker build -t YOUR_IMAGE .";
  const diagnosticCommand = javascript ?
    ({ npm: "npm exec --no -- traceforge", pnpm: "pnpm exec traceforge", yarn: "yarn run traceforge", bun: "bun run traceforge" })[packageManager] + " doctor --send" :
    (pythonManager === "uv" ? "uv run " : pythonManager === "poetry" ? "poetry run " : "") + "traceforge doctor --send";


  return <article className="panel guide integration-guide">
    <h2>Connect an app</h2>
    {usage?.backend === "tinybird" && <section className="integration-step">
      <h3>Tinybird · daily API budget</h3>
      <p role="status">{usage.remaining} of {usage.budget} requests available at last check.
        {usage.remaining <= usage.budget * 0.2 && " Reduce polling or increase exporter batch sizes."}</p>
      {typeof usage.read_remaining === "number" && <p>{usage.read_remaining === 0
        ? "Read allowance exhausted. Remaining attempts are reserved for ingestion."
        : `Up to ${usage.read_remaining} more reads are available within this budget.`}</p>}
      <meter min={0} max={usage.budget} value={usage.remaining} aria-label="Local telemetry request budget remaining" />
      <p>Resets at midnight UTC. Reads may stop earlier to reserve writes. Other clients can consume the organization allowance.</p>
    </section>}
    {authenticated && deployment !== "browser" && <>
      <p role="status">Last export · {({ acknowledged: "Storage acknowledged the export", stale: "Last report is over an hour old", failed: "Delivery failed. Check the exporter and budget.", unknown: "No recent report", unavailable: "Delivery status unavailable", loading: "Checking delivery…" } as Record<string,string>)[delivery] ?? "No recent report"}</p>
      {quotaUnavailable && <p role="status">Request budget unavailable. Retry when account storage recovers.</p>}
      <button type="button" onClick={() => setRefreshVersion(value => value + 1)}>Refresh delivery and budget</button>
    </>}
    <section className="integration-step">
      <h3>1. Select your application</h3>
      <div className="controls">
        {!browser && <label className="field-stack">Runtime<select aria-label="Runtime" value={language} onChange={event => {
          const id = event.target.value as typeof language;
          setLanguage(id);

          setVerification(undefined);
          setStartedAt(undefined);
          setStartupInput("");
          setRevealed(false);
        }}>
          {options.map(([id, name]) => <option value={id} key={id} disabled={restrictedRuntime && id !== "otel"}>{name}</option>)}
        </select></label>}
        {language === "node" && <label className="field-stack">Framework<select aria-label="Framework" value={nodeFramework}
          onChange={event => setNodeFramework(event.target.value as typeof nodeFramework)}>
          <option value="node">Plain Node.js</option><option value="express">Express</option><option value="fastify">Fastify</option>
          <option value="typescript">TypeScript</option>
        </select></label>}
        {language === "python" && <label className="field-stack">Application<select aria-label="Application" value={pythonFramework}
          onChange={event => setPythonFramework(event.target.value as typeof pythonFramework)}>
          <option value="fastapi">FastAPI 0.142+</option><option value="fastapi-legacy">FastAPI before 0.142</option>
          <option value="flask">Flask</option><option value="django">Django</option><option value="standalone">Standalone</option>
        </select></label>}
        <label className="field-stack">Deployment<select aria-label="Deployment" value={deployment} onChange={event => {
          const type = event.target.value as typeof deployment;
          setDeployment(type);
          if (["serverless", "edge", "browser"].includes(type)) setLanguage("otel");
          setStartupInput("");
          setStartedAt(undefined);
          setVerification(undefined);
          setRevealed(false);
        }}>
          <option value="local">Local development</option><option value="docker">Docker or container</option><option value="compose">Docker Compose</option>
          <option value="managed">Managed application hosting</option><option value="vps">Virtual machine or VPS</option><option value="kubernetes">Kubernetes</option>
          <option value="serverless">Serverless functions</option><option value="edge">Edge runtime</option><option value="browser">Static site or browser</option>
        </select></label>
      </div>
    </section>
    <section className="integration-step">
      <h3>2. Connect your application</h3>
      {browser ? <p>{deploymentInstructions}</p> : <>
      {install ? <>
        <div className="controls">        {javascript && <label className="field-stack">Package manager<select aria-label="Package manager" value={packageManager}
          onChange={event => setPackageManager(event.target.value as typeof packageManager)}>
          <option value="npm">npm</option><option value="pnpm">pnpm</option><option value="yarn">Yarn</option><option value="bun">Bun</option>
        </select></label>}
        {language === "python" && <label className="field-stack">Package manager<select aria-label="Package manager" value={pythonManager}
          onChange={event => setPythonManager(event.target.value as typeof pythonManager)}>
          <option value="python">python -m pip</option><option value="python3">python3 -m pip</option>
          <option value="py">py -m pip (Windows)</option><option value="uv">uv</option><option value="poetry">Poetry</option>
        </select></label>}
</div>
        <p>Run this in your application directory. {language === "python" && !["uv", "poetry"].includes(pythonManager)
          ? "Activate your application’s virtual environment first if it uses one." : "Commit the updated application manifest and lockfile."}</p>
        <div className="integration-command">
          <pre><code>{install}</code></pre>
          <button type="button" onClick={() => void copySetting(install, "Install command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
        </div>
        {language === "python" && !["uv", "poetry"].includes(pythonManager) && <p>Add <code>{pythonPackage.slice(1, -1)}</code> to the <code>requirements.txt</code> or the project dependencies in <code>pyproject.toml</code>. Commit the dependency file used by your build.</p>}
      </> : <p>Use the OTLP/HTTP protobuf exporter from your existing OpenTelemetry SDK or Collector. Configure the destination and authorization shown below.</p>}
      <h4>Runtime configuration</h4>
      <p>{deploymentInstructions} Keep the workspace key private.</p>
      {endpoint.startsWith("http:") && <p role="status">This loopback endpoint is for local processes. Containers and remote runtimes need a reachable HTTPS endpoint.</p>}
      {!reachableEndpoint ? <p role="status">Configure a reachable HTTPS trace endpoint on this TraceForge instance before connecting a remote application.</p> :
        !authenticated ? <button type="button" className="accent" onClick={onUnlock}>Unlock workspace to connect</button> :
        rotating ? <p role="status">Rotating ingestion key…</p> : loading ? <p role="status">Loading your connection URL…</p> : !connectionUrl ?
          <button type="button" onClick={() => setConnectionAttempt(value => value + 1)}>Retry connection setup</button> : <>
          {language === "otel" && <p>{edge ? "Collector export destination" : "Trace endpoint"} <code>{endpoint}</code>. Use HTTP protobuf with Bearer authorization and compression disabled.</p>}
          <div className="integration-config">
            <label>Service name<input value={serviceName} onChange={event => { setServiceName(event.target.value); setStartedAt(undefined); setVerification(undefined); }} maxLength={128}/></label>
          </div>
          <pre><code>{revealed ? environment : edge ? collectorSettings("••••••••") : language === "otel" ? otelSettings("••••••••")
            : ['TRACEFORGE_DSN="••••••••"', ...runtimeSettings].join("\n")}</code></pre>
          {usesPreload && !validOptions && <p role="alert">{unsupportedEnvFlag ? "Pass --env-file directly to node. Remove it from NODE_OPTIONS." : "Review the quoting and line breaks in NODE_OPTIONS."}</p>}
          <div className="controls">
            <button type="button" onClick={() => setRevealed(value => !value)}>
              {revealed ? <EyeOff size={16}/> : <Eye size={16}/>} {revealed ? "Hide credentials" : "Show credentials"}
            </button>
            <button type="button" className="accent" disabled={usesPreload && !validOptions}
              onClick={() => void copySetting(environment, "Environment variables copied.")}>
              <Copy size={16}/> Copy environment variables
            </button>
            {multiUser && <button type="button" disabled={rotating} onClick={() => void rotateKey()}>Rotate ingestion key</button>}
          </div>
        </>}
      {status && <p className="integration-feedback" role="status">{status}</p>}
      {language === "next" && <p>Set NODE_OPTIONS in the shell or hosting environment before starting Next.js. Node reads it before Next.js loads .env.local.</p>}
      {javascript && <p>Keep your startup command. Merge the preload into existing NODE_OPTIONS in Advanced settings. If your application already owns its OpenTelemetry provider, select Existing OpenTelemetry to keep that provider and its sampling.</p>}
      {edge ? <p><a href="/runtime-compatibility#collector">Configure the Collector bridge</a>. Use its HTTPS receiver as the edge exporter’s destination.</p> :
        language === "otel" && <p>Keep your existing start command and configure the TraceForge destination on your exporter or Collector.</p>}
      {language !== "otel" && <label className="field-stack">Existing startup command (optional)
        <input value={startupInput} onChange={event => setStartupInput(event.target.value)}
          placeholder={container ? `Example: ${dockerBefore}` : `Example: ${defaultCommand}`}/>
      </label>}
      {language === "python" && <p>Use the traceforge-run executable installed in the same environment as the application. For production, enter the command your application already uses.</p>}
      {!safeStartup && <p role="alert">{container ? "Enter the exec-form CMD or ENTRYPOINT for a supported Python process or Node command. For shell wrappers, initialize tracing where the wrapper starts the application." : "This command needs a manual edit. Prefix the Python process with traceforge-run and keep its shell setup and arguments."}</p>}
      {container && language !== "otel" && <>
        <p>In your application Dockerfile, install from its production manifest before the startup instruction. Include the installed SDK in the final image, including when Next.js uses standalone output.</p>
      </>}
      {safeStartup && container && language !== "otel" && (custom || language === "python" && uvicorn) && <>
        <p>Update your application Dockerfile. Keep its dependency installation step and set credentials in the container runtime environment.</p>
        <p>{custom ? "Existing command" : "Example existing command"}</p><pre><code>{dockerBefore}</code></pre>
        <p>{language === "python" ? "Instrumented command" : "Command with runtime NODE_OPTIONS configured"}</p>
        <div className="integration-command"><pre><code>{dockerAfter}</code></pre>
          <button type="button" onClick={() => void copySetting(dockerAfter, "Dockerfile example copied.")}>Copy Dockerfile example</button></div>
        {deployment === "compose" && <div className="integration-command"><pre><code>{composeExample}</code></pre>
          <button type="button" onClick={() => void copySetting(composeExample, "Compose example copied.")}>Copy Compose example</button></div>}
        {deployment !== "kubernetes" && <div className="integration-command"><pre><code>{containerCommands}</code></pre>
          <button type="button" onClick={() => void copySetting(containerCommands, "Rebuild commands copied.")}>Copy rebuild commands</button></div>}
        <p>Rebuild and restart your application with its existing ports, volumes and runtime options.</p>
      </>}
      {safeStartup && !container && startCommand && (custom || deployment === "local" && language === "python") && <div className="integration-command">
        <pre><code>{startCommand}</code></pre>
        <button type="button" onClick={() => void copySetting(startCommand, "Start command copied.")}>Copy start command</button>
      </div>}
      <p>Keep credentials, virtual environments and node_modules outside Git.</p>
      </>}
    </section>

    <section className="integration-step">
      <h3>3. Verify connection</h3>
      {browser ? <p>Verify fresh traffic from your instrumented backend.</p> : !authenticated ? <p>Sign in to verify workspace trace storage.</p> : <>
      <p role="status">{delivery === "failed" || delivery === "unavailable" || probeResult?.problem ? "Connection problem" : probeResult?.found ? (probeResult.diagnostic ? "Diagnostic trace received" : "Application connected") : startedAt ? "Waiting for fresh application traces" : "Not connected"}</p>
      <div className="controls">
        <button disabled={checking} onClick={() => { setStartedAt(Date.now()); setVerification(undefined); }}>Start verification</button>
        <button disabled={!startedAt || checking} onClick={() => void checkApplication()}>{checking ? "Checking…" : "Check for app traces"}</button>
      </div>
      <p>Start verification, send a request to your application, then check for a fresh trace.</p>
      {language !== "otel" && <details><summary>Run a diagnostic trace</summary>
        <div className="integration-command">
          <pre><code>{diagnosticCommand}</code></pre>
          <button type="button" onClick={() => void copySetting(diagnosticCommand, "Diagnostic command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
        </div>
      </details>}
      <details><summary>Verify a specific trace ID</summary>
        <div className="controls integration-trace-lookup">
          <label className="field-stack">Trace ID<input value={probeId} maxLength={40} onChange={event => setProbeId(event.target.value)} /></label>
          <button type="button" disabled={checking || !/^[a-f0-9]{32}$/.test(traceId)} onClick={() => void verifyTrace()}>Verify trace</button>
        </div>
      </details>
      {probeResult && <p role="status">{probeResult.message}</p>}
      {probeResult?.found && <button type="button" onClick={() => onTrace(traceId)}>Open trace</button>}
      </>}
    </section>
    {!browser && <details><summary>Advanced settings</summary>
      <div className="integration-detail-fields">
        {usesPreload && <label className="field-stack">Existing NODE_OPTIONS (optional)
          <input placeholder="--max-old-space-size=4096" value={nodeOptions} onChange={event => setNodeOptions(event.target.value)}/>
        </label>}
        {language !== "otel" && <label className="integration-checkbox"><input type="checkbox" checked={debug} onChange={event => setDebug(event.target.checked)}/> Include debug export logging</label>}
        <p>Keep your existing sampling policy. Use Sampling Studio to evaluate changes separately.</p>
        <p><a href="/runtime-compatibility">Runtime compatibility and platform examples</a></p>
      </div>
    </details>}
    <details><summary>Troubleshoot missing traces</summary>
      <p>Check the deployed process command, the dependency used by its build and the environment configured on that service. Check stderr for missing instrumentation or export errors. For dependency conflicts, run <code>python -m pip check</code> or <code>npm ls</code>. For authentication errors, copy a fresh connection URL from this workspace. For timeouts, check connectivity and backend readiness.</p>
      <p>If export was acknowledged, verify the exact ID above. Check the configured service and allow time for collector processing. A Lite receipt can report zero retained spans when sampling drops the probe.</p>
    </details>
    <details><summary>Runtime prerequisites</summary>
      {javascript && <p>Use Node.js 22.15+ in the 22.x series, including when Bun installs the package. Keep any existing provider. Next.js 15 and 16 can forward sampled Sentry 10 server transactions. Other OpenTelemetry providers need exporter or Collector configuration. Standalone images must include the SDK in the final runtime.</p>}
      {language === "python" && <p>Use Python 3.10–3.14 with OpenTelemetry SDK 1.44–1.46. FastAPI 0.142+ provides its own instrumentation. For pip, check <code>python -m pip --version</code> in your active environment. Use its launcher path in a service manager.</p>}
      {language === "otel" && <p>Add TraceForge to your existing exporter configuration or Collector pipeline while retaining your current destinations.</p>}

    </details>
  </article>;
}
