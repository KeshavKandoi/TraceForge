"use client";

import { apiRequest } from "../api-request";

import { ArrowRight, Copy, Eye, EyeOff } from "lucide-react";
import { liveRefresh, refreshIntervals, RefreshError } from "./live-refresh";
import { useEffect, useState } from "react";
import type { Detail } from "./trace-timing";

export default function IntegrationGuide({ endpoint, token, authenticated, onUnlock, onExplore, onTrace }: {
  endpoint: string; token: string; authenticated: boolean; onUnlock: () => void; onExplore: () => void; onTrace: (id: string) => void;
}) {
  const [credential, setCredential] = useState("");
  const [connectionAttempt, setConnectionAttempt] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [serviceName, setServiceName] = useState("my-app");
  const [nodeOptions, setNodeOptions] = useState("");
  const [deployment, setDeployment] = useState<"local" | "docker" | "compose" | "render-native" | "render-docker" | "railway" | "vps" | "kubernetes" | "custom" | "serverless">("local");
  const [nodeFramework, setNodeFramework] = useState<"node" | "express" | "fastify" | "typescript">("node");
  const [storageError, setStorageError] = useState(false);
  const [language, setLanguage] = useState<"node" | "next" | "python" | "otel">("node");
  const [startupInput, setStartupInput] = useState("");
  const [startedAt, setStartedAt] = useState<number>();
  const [checking, setChecking] = useState(false);
  const [probeId, setProbeId] = useState("");
  const [verification, setVerification] = useState<{ id: string; service: string; runtime: string; message: string; found?: boolean; diagnostic?: boolean; problem?: boolean }>();
  const [pythonManager, setPythonManager] = useState<"python" | "python3" | "uv" | "poetry" | "py">("python");
  const [packageManager, setPackageManager] = useState<"npm" | "pnpm" | "yarn" | "bun">("npm");
  const [pythonFramework, setPythonFramework] = useState<"fastapi" | "fastapi-legacy" | "flask" | "django" | "standalone">("fastapi");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);

  const [deliveryUnavailable, setDeliveryUnavailable] = useState(false);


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
    setDeliveryUnavailable(deliveryResult.status === "rejected");
    if (deliveryResult.status === "rejected") throw deliveryResult.reason;
    setStorageError(healthResult.status === "fulfilled" && healthResult.value?.writerUnavailable === true);
  }

  useEffect(() => {
    if (!authenticated) return;
    return liveRefresh(refreshIntervals.Integrations, refreshDelivery);
  }, [authenticated, token]);

  const safeServiceName = serviceName.replace(/[^A-Za-z0-9_.-]/g, "-").slice(0, 128) || "my-app";
  const traceId = probeId.trim().toLowerCase();
  const probeResult = (verification?.id === traceId || verification?.id === "") && verification?.service === safeServiceName && verification.runtime === language ? verification : undefined;

  async function verifyTrace() {
    const result = { id: traceId, service: safeServiceName, runtime: language };
    if (!/^[a-f0-9]{32}$/.test(traceId)) return;
    setVerification({ ...result, message: "Looking up the diagnostic trace…" });
    try {
      const response = await apiRequest(`traces/${traceId}`, {
        headers: token ? { authorization: `Bearer ${token}` } : undefined,
      });
      if (response.status === 404) {
        setVerification({ ...result, message: "Trace not found in this workspace. Check the CLI receipt and retry after ingestion completes." });
        return;
      }
      if (!response.ok) throw new Error();
      const trace: Detail = await response.json();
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
      setVerification({ ...result, problem: true, message: "Trace lookup unavailable. Check workspace access and trace storage, then retry." });
    }
  }

  async function checkApplication() {
    if (startedAt === undefined) return;
    const result = { id: "", service: safeServiceName, runtime: language };
    const since = BigInt(startedAt) * 1_000_000n;
    const headers = token ? { authorization: `Bearer ${token}` } : undefined;
    const finish = (message: string, id = "", found = false, problem = false) => {
      setVerification({ ...result, id, found, problem, message });
      if (id) setProbeId(id);
    };
    setChecking(true);
    try {
      const list = await apiRequest(`traces?minutes=15&limit=12&service=${encodeURIComponent(safeServiceName)}`, { headers });
      if (!list.ok) throw new Error();
      const { items }: { items: { trace_id: string; start_ns: string }[] } = await list.json();
      const candidates = items.filter(item => /^[a-f0-9]{32}$/.test(item.trace_id) && BigInt(item.start_ns) >= since);
      for (const item of candidates) {
        const response = await apiRequest(`traces/${item.trace_id}`, { headers });
        if (response.status === 404) continue;
        if (!response.ok) throw new Error();
        const detail: Detail = await response.json();
        if (detail.trace_id === item.trace_id && detail.spans.some(span =>
          span.service === safeServiceName && BigInt(span.start_ns) >= since &&
          BigInt(span.start_ns) <= BigInt(Date.now() + 60_000) * 1_000_000n &&
          (span.span_name ?? span.operation) !== "traceforge.diagnostic")) {
          finish("Fresh application trace received for the selected service.", item.trace_id, true);
          return;
        }
      }
      finish("No fresh application trace found yet. Check the application logs for SDK initialization, then send another request.");
    } catch {
      finish("Trace lookup is unavailable. Check workspace access or retry.", "", false, true);
    } finally { setChecking(false); }
  }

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
    local: "Run the instrumented command in your application directory. Keep your existing module, flags and environment.",
    docker: "Edit the Dockerfile that builds your application. Install the declared package during the image build, then update the command that starts the application process.",
    compose: "Edit the application service in your Compose file. Rebuild its image and update its command only if Compose overrides the Dockerfile startup.",
    "render-native": "Add the SDK to your application’s dependencies and install them in the Render Build Command. For Python, prefix the existing Render Start Command with traceforge-run. For Node, append the preload to the service’s NODE_OPTIONS.",
    "render-docker": "Update your application Dockerfile. For Python, prefix its CMD or ENTRYPOINT with traceforge-run. If Render sets a Docker Command override, instrument that command because it takes precedence. Rebuild and redeploy the application service.",
    railway: "Set the variables on the application service. For Python, prefix its existing Start Command with traceforge-run, or change its Dockerfile CMD if Railway uses the image command. For Node, append the preload to NODE_OPTIONS.",
    vps: "Use the dependencies installed for the service account. For Python, update the service manager’s existing startup command using the virtual environment’s traceforge-run path. For Node, append NODE_OPTIONS in the service environment. Reload the service configuration and restart.",
    kubernetes: "Build an application image with the dependency installed. For Python, update the image CMD or the Deployment’s command and args if they override it. For Node, append the preload to the container’s NODE_OPTIONS. Set credentials with a Secret and roll out the Deployment.",
    custom: "Install the dependency during deployment and instrument the actual application process. For Python, prefix its existing startup command with traceforge-run. For Node, append the preload to the existing NODE_OPTIONS in the application process environment.",
    serverless: "Use this option only when your Node.js serverless runtime already exports traces through an OpenTelemetry provider or Collector. Configure the existing exporter using the settings above. Use your host’s export or flush lifecycle. Edge and generic preload initialization are outside this setup.",
  }[deployment];
  const container = deployment === "docker" || deployment === "compose" || deployment === "render-docker";
  const uvicorn = pythonFramework === "fastapi" || pythonFramework === "fastapi-legacy";
  const fallbackLaunch = uvicorn ? ["python", "-m", "uvicorn", "YOUR_MODULE:app", "--host", "0.0.0.0", "--port", "8000"] :
    language === "python" ? defaultCommand.slice(pythonPrefix.length).split(" ") :
    language === "next" ? ["node", "server.js"] : ["node", "YOUR_ENTRY.js"];
  const custom = startupInput.trim();
  const dockerMatch = /^(CMD|ENTRYPOINT)\s+(\[.*\])$/s.exec(custom);
  let launch = fallbackLaunch;
  let safeStartup = true;
  if (container && custom) {
    try {
      const parsed: unknown = JSON.parse(dockerMatch?.[2] ?? custom);
      if (!Array.isArray(parsed) || !parsed.length || !parsed.every(arg => typeof arg === "string" && !arg.includes("\0")) || !parsed[0]) throw new Error();
      launch = parsed;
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
        ? [...launch.slice(0, 2), "traceforge-run", ...launch.slice(2)] : [...launchPrefix, ...launch])
    : launch;
  const dockerBefore = `${dockerDirective} ${JSON.stringify(beforeArgs)}`;
  const dockerAfter = `${dockerDirective} ${JSON.stringify(afterArgs)}`;
  const startCommand = custom && language === "python" ?
    (/^traceforge-run(?:\s|$)/.test(executable) ? custom :
      managedPrefix ? managedPrefix[0] + "traceforge-run " + executable : pythonPrefix + custom) : custom || defaultCommand;
  const composeExample = `services:\n  app:\n    env_file: .env.traceforge\n    ${dockerDirective === "ENTRYPOINT" ? "entrypoint" : "command"}: ${JSON.stringify(afterArgs)}`;
  const containerCommands = deployment === "compose" ? "docker compose up -d --build YOUR_SERVICE" :
    "docker build -t YOUR_IMAGE .\ndocker run --env-file .env.traceforge YOUR_IMAGE";
  const diagnosticCommand = javascript ?
    ({ npm: "npm exec --no -- traceforge", pnpm: "pnpm exec traceforge", yarn: "yarn run traceforge", bun: "bun run traceforge" })[packageManager] + " doctor --send" :
    (pythonManager === "uv" ? "uv run " : pythonManager === "poetry" ? "poetry run " : "") + "traceforge doctor --send";


  return <article className="panel guide integration-guide">
    <h2>Connect an app</h2>
    <section className="integration-step">
      <h3>1. Select your application</h3>
      <div className="controls">
        <label className="field-stack">Runtime<select aria-label="Runtime" value={language} onChange={event => {
          const id = event.target.value as typeof language;
          setLanguage(id);
          if (deployment === "serverless" && id !== "otel") setDeployment("local");
          setVerification(undefined);
          setStartedAt(undefined);
          setStartupInput("");
          setRevealed(false);
        }}>
          {options.map(([id, name]) => <option value={id} key={id}>{name}</option>)}
        </select></label>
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
        {javascript && <label className="field-stack">Package manager<select aria-label="Package manager" value={packageManager}
          onChange={event => setPackageManager(event.target.value as typeof packageManager)}>
          <option value="npm">npm</option><option value="pnpm">pnpm</option><option value="yarn">Yarn</option><option value="bun">Bun</option>
        </select></label>}
        {language === "python" && <label className="field-stack">Package manager<select aria-label="Package manager" value={pythonManager}
          onChange={event => setPythonManager(event.target.value as typeof pythonManager)}>
          <option value="python">python -m pip</option><option value="python3">python3 -m pip</option>
          <option value="py">py -m pip (Windows)</option><option value="uv">uv</option><option value="poetry">Poetry</option>
        </select></label>}
        <label className="field-stack">Deployment<select aria-label="Deployment" value={deployment} onChange={event => {
          setDeployment(event.target.value as typeof deployment); setStartupInput("");
        }}>
          <option value="local">Local development</option><option value="docker">Docker</option><option value="compose">Docker Compose</option>
          <option value="render-native">Render native runtime</option><option value="render-docker">Render Docker runtime</option>
          <option value="railway">Railway</option><option value="vps">AWS EC2 or VPS</option><option value="kubernetes">Kubernetes</option>
          <option value="custom">Custom deployment</option>{language === "otel" && <option value="serverless">Vercel or serverless</option>}
        </select></label>
      </div>
    </section>
    <section className="integration-step">
      <h3>2. Install the SDK</h3>
      {install ? <>
        <p>Run this in your application directory. {language === "python" && !["uv", "poetry"].includes(pythonManager)
          ? "Activate your application’s virtual environment first if it uses one." : "Commit the updated application manifest and lockfile."}</p>
        <div className="integration-command">
          <pre><code>{install}</code></pre>
          <button type="button" onClick={() => void copySetting(install, "Install command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
        </div>
        {language === "python" && !["uv", "poetry"].includes(pythonManager) && <p>Add <code>{pythonPackage.slice(1, -1)}</code> to the dependency file used by your deployment.</p>}
      </> : <p>Use the OTLP/HTTP protobuf exporter from your existing OpenTelemetry SDK or Collector. Configure the destination and authorization shown below.</p>}
    </section>

    <section className="integration-step">
      <h3>3. Configure and start your application</h3>
      <p>{deployment === "local" ? "Set these variables in the terminal that starts your app." :
        deployment.startsWith("render") ? "Add these variables to your application service’s Environment settings in Render." :
        container ? "Pass these variables to the application container at runtime." :
        "Add these variables to the application service’s runtime environment."} Keep the connection URL private.</p>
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
            <label>Service name<input value={serviceName} onChange={event => { setServiceName(event.target.value); setStartedAt(undefined); setVerification(undefined); }} maxLength={128}/></label>
            {usesPreload && <details><summary>Preserve existing Node.js options</summary><label className="field-stack">Existing NODE_OPTIONS (optional)
              <input placeholder="--max-old-space-size=4096" value={nodeOptions} onChange={event => setNodeOptions(event.target.value)}/>
            </label></details>}
          </div>
          <pre><code>{revealed ? environment : language === "otel" ? otelSettings("••••••••")
            : ['TRACEFORGE_DSN="••••••••"', ...runtimeSettings].join("\n")}</code></pre>
          {usesPreload && !validOptions && <p role="alert">{unsupportedEnvFlag ? "Pass --env-file directly to node. Remove it from NODE_OPTIONS." : "Review the quoting and line breaks in NODE_OPTIONS."}</p>}
          <button type="button" className="accent" disabled={usesPreload && !validOptions}
            onClick={() => void copySetting(environment, "Environment variables copied.")}>
            <Copy size={16}/> Copy all environment variables
          </button>
        </>}
      {status && <p className="integration-feedback" role="status">{status}</p>}
      <p>{deploymentInstructions}</p>
      {language === "next" && <p>Set NODE_OPTIONS in the shell or hosting environment before starting Next.js. Node reads it before Next.js loads .env.local.</p>}
      {javascript && <p>Keep your startup command and existing observability provider. Apply the runtime environment above.</p>}
      {language === "otel" && <p>Keep your existing start command and configure the TraceForge destination on your exporter or Collector.</p>}
      {language !== "otel" && <label className="field-stack">Existing startup command (optional)
        <input value={startupInput} onChange={event => setStartupInput(event.target.value)}
          placeholder={container ? dockerBefore : defaultCommand}/>
      </label>}
      {!safeStartup && <p role="alert">{container ? "Enter an exec-form Docker CMD or ENTRYPOINT as a JSON array." : "This command needs a manual edit. Prefix the Python process with traceforge-run and keep its shell setup and arguments."}</p>}
      {safeStartup && container && language !== "otel" && <>
        <p>Update your application Dockerfile. Keep its dependency installation step and set credentials in the container runtime environment.</p>
        <p>Existing command</p><pre><code>{dockerBefore}</code></pre>
        <p>{language === "python" ? "Instrumented command" : "Command with runtime NODE_OPTIONS configured"}</p>
        <div className="integration-command"><pre><code>{dockerAfter}</code></pre>
          <button type="button" onClick={() => void copySetting(dockerAfter, "Dockerfile example copied.")}>Copy Dockerfile example</button></div>
        {deployment === "compose" && <div className="integration-command"><pre><code>{composeExample}</code></pre>
          <button type="button" onClick={() => void copySetting(composeExample, "Compose example copied.")}>Copy Compose example</button></div>}
        {deployment !== "render-docker" && <div className="integration-command"><pre><code>{containerCommands}</code></pre>
          <button type="button" onClick={() => void copySetting(containerCommands, "Rebuild commands copied.")}>Copy rebuild commands</button></div>}
        <p>Rebuild and restart your application with its existing ports, volumes and runtime options.</p>
      </>}
      {safeStartup && !container && startCommand && <div className="integration-command">
        <pre><code>{startCommand}</code></pre>
        <button type="button" onClick={() => void copySetting(startCommand, "Start command copied.")}>Copy start command</button>
      </div>}
      <p>Keep credentials, virtual environments and node_modules outside Git.</p>
    </section>

    {authenticated && <section className="integration-step">
      <h3>4. Verify the connection</h3>
      <p role="status">{storageError || deliveryUnavailable || probeResult?.problem ? "Connection problem" : probeResult?.found ? (probeResult.diagnostic ? "Diagnostic trace received" : "Application connected") : startedAt ? "Waiting for fresh application traces" : "Not connected"}</p>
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
      <label className="field-stack">Trace ID<input value={probeId} maxLength={40} onChange={event => setProbeId(event.target.value)} /></label>{" "}
      <button type="button" disabled={!/^[a-f0-9]{32}$/.test(traceId)} onClick={() => void verifyTrace()}>Verify trace</button>
      </details>
      {probeResult && <p role="status">{probeResult.message}</p>}
      {probeResult?.found && <button type="button" onClick={() => onTrace(traceId)}>Open trace</button>}
    </section>}
    <div className="integration-footer">
      <p>Send a request to your app, then check the trace in Trace Explorer.</p>
      <button type="button" onClick={onExplore}>Open Trace Explorer <ArrowRight size={16} aria-hidden="true"/></button>
    </div>
    <details><summary>Troubleshoot missing traces</summary>
      <p>Check the deployed process command, the dependency used by its build and the environment configured on that service. Check stderr for missing instrumentation or export errors. For dependency conflicts, run <code>python -m pip check</code> or <code>npm ls</code>. For authentication errors, copy a fresh connection URL from this workspace. For timeouts, check connectivity and backend readiness.</p>
      <p>If export was acknowledged, verify the exact ID above. Check the configured service and allow time for collector processing. A Lite receipt can report zero retained spans when sampling drops the probe.</p>
    </details>
    <details><summary>Runtime compatibility and prerequisites</summary>
      {javascript && <p>Use Node.js 22.15+ in the 22.x series, including when Bun installs the package. Keep any existing provider. Next.js 15 and 16 can forward sampled Sentry 10 server transactions. Other OpenTelemetry providers need exporter or Collector configuration. Standalone images must include the SDK in the final runtime.</p>}
      {language === "python" && <p>Use Python 3.10–3.14 with OpenTelemetry SDK 1.44–1.46. FastAPI 0.142+ provides its own instrumentation. For pip, check <code>python -m pip --version</code> in your active environment. Use its launcher path in a service manager.</p>}
      {language === "otel" && <p>Configure an OTLP/HTTP protobuf exporter with the endpoint and Bearer authorization above. For multiple destinations, add the TraceForge exporter to your existing Collector traces pipeline.</p>}
    </details>
  </article>;
}
