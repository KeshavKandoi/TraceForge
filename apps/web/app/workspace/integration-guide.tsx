"use client";

import { apiRequest } from "../api-request";

import { Activity, ArrowRight, Code2, Copy, Eye, EyeOff, Terminal } from "lucide-react";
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
  const [probeId, setProbeId] = useState("");
  const [verification, setVerification] = useState<{ id: string; service: string; runtime: string; message: string; found?: boolean }>();
  const [pythonManager, setPythonManager] = useState<"python" | "python3" | "uv" | "poetry" | "py">("python");
  const [packageManager, setPackageManager] = useState<"npm" | "pnpm" | "yarn" | "bun">("npm");
  const [pythonFramework, setPythonFramework] = useState<"fastapi" | "fastapi-legacy" | "flask" | "django" | "standalone">("fastapi");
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
  const traceId = probeId.trim().toLowerCase();
  const probeResult = verification?.id === traceId && verification.service === safeServiceName && verification.runtime === language ? verification : undefined;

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
        span.service === result.service && BigInt(span.start_ns) >= now - freshnessWindow && BigInt(span.start_ns) <= now + freshnessWindow) : [];
      const found = fresh.length > 0;
      const diagnosticOnly = found && fresh.every(span => (span.span_name ?? span.operation) === "traceforge.diagnostic");
      setVerification({ ...result, found, message: found ?
        "Fresh trace is stored and queryable for this service in this workspace." +
          (diagnosticOnly ? " This verifies the diagnostic export. Send an application request to verify its instrumentation." :
            " This verifies a retained application trace for the selected service.") :
        "This trace has no matching span from the last 15 minutes. Check the service name and run a fresh test." });
    } catch {
      setVerification({ ...result, message: "Trace lookup unavailable. Check workspace access and trace storage, then retry." });
    }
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
    { id: "node", name: "Node.js", detail: "Plain Node.js, Express, Fastify", icon: Code2 },
    { id: "next", name: "Next.js", detail: "Node.js server runtime", icon: Code2 },
    { id: "python", name: "Python", detail: "Python 3.10+", icon: Terminal },
    { id: "otel", name: "OpenTelemetry", detail: "Existing instrumentation", icon: Activity },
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
  const startCommand = language === "python" ? pythonPrefix + {
    fastapi: "python -m uvicorn YOUR_MODULE:app",
    "fastapi-legacy": "python -m uvicorn YOUR_MODULE:app",
    flask: "python -m flask --app YOUR_MODULE run",
    django: "python manage.py runserver",
    standalone: "python -m YOUR_MODULE",
  }[pythonFramework] : language === "node" && nodeFramework !== "typescript" && deployment === "local" ?
    "node --env-file-if-exists=.env --require @traceforge-cloud/node YOUR_ENTRY.js" :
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
  const canShowStartup = deployment !== "serverless" || language === "otel";
  const uvicorn = pythonFramework === "fastapi" || pythonFramework === "fastapi-legacy";
  const launch = uvicorn ? ["python", "-m", "uvicorn", "YOUR_MODULE:app", "--host", "0.0.0.0", "--port", "8000"] :
    ["YOUR_EXISTING_EXECUTABLE", "YOUR_EXISTING_ARGUMENT"];
  const launchPrefix = pythonPrefix.trim().split(" ");
  const dockerBefore = `CMD ${JSON.stringify(uvicorn ? launch.slice(2) : launch)}`;
  const dockerAfter = `CMD ${JSON.stringify([...launchPrefix, ...launch])}`;
  const composeExample = language === "python"
    ? `services:\n  app:\n    env_file: .env.traceforge\n    command: ${JSON.stringify([...launchPrefix, ...launch])}`
    : 'services:\n  app:\n    env_file: .env.traceforge\n    # Keep the existing command. Configure the server environment in the env file.';
  const containerCommands = deployment === "compose"
    ? "docker compose up -d --build YOUR_SERVICE\ndocker compose logs -f YOUR_SERVICE"
    : "docker build -t YOUR_IMAGE .\ndocker run --env-file .env.traceforge YOUR_IMAGE";
  const diagnosticCommand = javascript ?
    ({ npm: "npm exec --no -- traceforge", pnpm: "pnpm exec traceforge", yarn: "yarn run traceforge", bun: "bun run traceforge" })[packageManager] + " doctor --send" :
    (pythonManager === "uv" ? "uv run " : pythonManager === "poetry" ? "poetry run " : "") + "traceforge doctor --send";
  const hasHistory = Boolean(delivery?.connected);
  const deliveryLabel = storageError ? "Trace storage unavailable" : delivery === undefined ? "Checking delivery" : delivery === null ? "Status unavailable" :
    hasHistory ? "Workspace trace history available" : "No workspace trace history";

  return <article className="panel guide integration-guide">
    <div className="integration-heading">
      <div>
        <h2>Connect an app</h2>
        <p>Choose your runtime to send traces to this workspace.</p>
      </div>
      {authenticated && <div className="integration-delivery">
        <span className="integration-indicator" role="status">{deliveryLabel}</span>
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
          if (deployment === "serverless" && id !== "otel") setDeployment("local");
          setVerification(undefined);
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
          <option value="npm">npm</option><option value="pnpm">pnpm</option><option value="yarn">Yarn</option><option value="bun">Bun (installation)</option>
        </select></label>}
        {javascript && <p>Use Node.js 22.15 or later in the 22.x release line. For an app that initializes its own provider, use the OpenTelemetry option. The Next.js option also describes the Sentry transaction adapter.</p>}
        {javascript && packageManager === "bun" && <p>Bun can install the package. Run the application on Node.js.</p>}
        {language === "python" && <p>Use Python 3.10–3.14 in your application’s virtual environment. The package supports OpenTelemetry SDK 1.44–1.46. FastAPI 0.142+ provides its own instrumentation. Select the legacy FastAPI extra for older versions.</p>}
        {language === "python" && <label>Application{" "}<select value={pythonFramework}
          onChange={event => setPythonFramework(event.target.value as typeof pythonFramework)}>
          <option value="fastapi">FastAPI 0.142+</option><option value="fastapi-legacy">FastAPI before 0.142</option>
          <option value="flask">Flask</option><option value="django">Django</option><option value="standalone">Standalone</option>
        </select></label>}
        {language === "python" && <label>Package manager{" "}<select value={pythonManager}
          onChange={event => setPythonManager(event.target.value as typeof pythonManager)}>
          <option value="python">python -m pip</option><option value="python3">python3 -m pip</option>
          <option value="py">py -m pip (Windows)</option><option value="uv">uv</option><option value="poetry">Poetry</option>
        </select></label>}
        <div className="integration-command">
          <pre><code>{install}</code></pre>
          <button type="button" onClick={() => void copySetting(install, "Install command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
        </div>
      </> : <p>Use the OTLP/HTTP protobuf exporter from your existing OpenTelemetry SDK or Collector. Configure the destination and authorization shown below.</p>}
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
      <h3>4. Start your app</h3>
      <label>Deployment{" "}<select value={deployment} onChange={event => setDeployment(event.target.value as typeof deployment)}>
        <option value="local">Local development</option><option value="docker">Docker</option>
        <option value="compose">Docker Compose</option><option value="render-native">Render native runtime</option>
        <option value="render-docker">Render Docker runtime</option><option value="railway">Railway</option>
        <option value="vps">AWS EC2 or VPS</option><option value="kubernetes">Kubernetes</option>
        <option value="custom">Custom deployment</option>
        {language === "otel" && <option value="serverless">Vercel or serverless with existing OpenTelemetry</option>}
      </select></label>
      {canShowStartup ? <p>{deploymentInstructions}</p> :
        <p>For serverless deployment, choose Existing OpenTelemetry and configure your supported provider or Collector.</p>}
      {language === "python" && <details><summary>Python prerequisites and dependency checks</summary>
        <pre><code>{'python3 --version\npython3 -m venv .venv\n. .venv/bin/activate\npython -m pip --version\npython -m pip show fastapi\npython -m pip check'}</code></pre>
        <p>Use python3 when python is missing. After activation, use the virtual environment’s interpreter. On Windows activate .venv\Scripts\Activate.ps1. If pip is missing, use python -m ensurepip --upgrade where supported, or use uv. Choose the FastAPI option that matches the installed version. Upgrade TraceForge in that environment and check dependencies before changing application pins.</p>
      </details>}
      <p>Make dependency and startup changes in the application repository. Commit its manifest, lockfile and required startup configuration. Keep virtual environments, node_modules and secret env files out of Git. Local environment files do not configure hosting services.</p>
      {language === "python" && <p>pip installs into the active environment. Add the package and selected extras to requirements.txt or pyproject.toml so production installs them. uv add and poetry add update the project manifest and lockfile.</p>}
      {language === "python" && pythonManager !== "uv" && pythonManager !== "poetry" && <>
        <p>Add this line to the application’s requirements.txt if pip installs the production dependencies from that file.</p>
        <div className="integration-command"><pre><code>{pythonPackage.slice(1, -1)}</code></pre>
          <button type="button" onClick={() => void copySetting(pythonPackage.slice(1, -1), "Dependency declaration copied.")}>Copy dependency declaration</button></div>
      </>}
      {javascript && <p>npm, pnpm and Yarn normally update the manifest and lockfile. Build with those committed files so the deployed process can resolve the preload.</p>}
      {container && <>
        <p>In the application image, keep the dependency installation step that reads your manifest. For example, use <code>RUN python -m pip install -r requirements.txt</code> for a pip-based Python image. Keep credentials in the runtime environment. If an ENTRYPOINT or command override launches the app, instrument that entry point and preserve its arguments.</p>
        {language === "python" ? <>
          <p>Example existing Dockerfile command</p><pre><code>{dockerBefore}</code></pre>
          <p>Instrumented example. Replace YOUR_MODULE and preserve your actual startup arguments.</p>
          <div className="integration-command"><pre><code>{dockerAfter}</code></pre>
            <button type="button" onClick={() => void copySetting(dockerAfter, "Dockerfile example copied.")}>Copy Dockerfile example</button></div>
        </> : javascript ? <p>Keep the existing image command and append <code>--require=@traceforge-cloud/node</code> to NODE_OPTIONS in the server runtime environment. Include the SDK in the final runtime image, including the dependency directory used by a standalone Next.js server.</p> : null}
        {deployment === "compose" && <div className="integration-command"><pre><code>{composeExample}</code></pre>
          <button type="button" onClick={() => void copySetting(composeExample, "Compose example copied.")}>Copy Compose example</button></div>}
        {deployment !== "render-docker" && <div className="integration-command"><pre><code>{containerCommands}</code></pre>
          <button type="button" onClick={() => void copySetting(containerCommands, "Rebuild commands copied.")}>Copy rebuild commands</button></div>}
        <p>Keep the existing container options, including published ports and volumes. Restart the application with the rebuilt image, check startup logs, and verify a new request below.</p>
      </>}
      {language === "node" && <>
        <label>Framework{" "}<select value={nodeFramework} onChange={event => setNodeFramework(event.target.value as typeof nodeFramework)}>
          <option value="node">Plain Node.js</option><option value="express">Express</option><option value="fastify">Fastify (HTTP spans)</option><option value="typescript">TypeScript</option>
        </select></label>
        {nodeFramework === "fastify" && <p>Fastify request spans come from Node’s HTTP instrumentation.</p>}
        {nodeFramework === "typescript" && <p>Keep the project’s existing TypeScript runner or compile as usual. The app must execute on Node.js.</p>}
        <p>For hosted apps, enter your existing <code>NODE_OPTIONS</code> above to include them. Keep your usual startup command.</p>
      </>}
      {language === "next" && <>
        <p>For a Next.js 15 or 16 Node.js server, export these settings before running your usual dev, build, or start command from the app directory. Node reads <code>NODE_OPTIONS</code> before Next.js loads <code>.env.local</code>.</p>
        <p>TraceForge can forward sampled server transactions from Sentry 10 even when its Sentry DSN is unset. For other existing OpenTelemetry providers, use their exporter configuration or Collector.</p>
        <p>With export logging enabled, check stderr for Sentry pipeline counts and an OTLP receipt. A provider startup message confirms initialization. The receipt shows delivery.</p>
      </>}
      {language === "python" && <>
        <p>Activate the application's virtual environment and run from the directory containing its <code>.env</code>. Replace example module names with your own. For Docker or hosted services, add the dependency to the manifest, rebuild and configure the backend service before restarting.</p>
      </>}
      {language === "otel" && <>
        <p>Start the app with its usual command and keep the existing provider, sampler, and instrumentation. Use these variables if your exporter reads environment settings. For a programmatically configured SDK, pass the endpoint and Bearer header to its OTLP/HTTP protobuf span exporter when building the provider.</p>
        <p>To keep the existing export destination, add a TraceForge exporter to the Collector’s traces pipeline or add an exporter through the existing provider’s supported configuration. Configure the same endpoint and authorization, with compression disabled.</p>
      </>}
      {canShowStartup && !container && startCommand && <div className="integration-command">
        <pre><code>{startCommand}</code></pre>
        <button type="button" onClick={() => void copySetting(startCommand, "Start command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
      </div>}
    </section>

    {authenticated && <section className="integration-step">
      <h3>5. Verify fresh delivery</h3>
      {language === "otel" ? <p>Send a request through your existing instrumentation and enter its trace ID.</p> : <>
        <p>Check the SDK is installed in the deployed environment and look for initialization in the application logs. Run the diagnostic there to check export and ingestion acknowledgment. Lite can also acknowledge storage. Verify the exact fresh trace below, then verify a normal application request to confirm the service itself is instrumented.</p>
        <div className="integration-command">
          <pre><code>{diagnosticCommand}</code></pre>
          <button type="button" onClick={() => void copySetting(diagnosticCommand, "Diagnostic command copied.")}><Copy size={15} aria-hidden="true"/> Copy command</button>
        </div>
      </>}
      <label>Trace ID{" "}<input value={probeId} maxLength={40} onChange={event => setProbeId(event.target.value)} /></label>{" "}
      <button type="button" disabled={!/^[a-f0-9]{32}$/.test(traceId)} onClick={() => void verifyTrace()}>Verify trace</button>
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
    <details><summary>Local development endpoints</summary>
      <pre>{`OTLP/HTTP  http://localhost:4318/v1/traces
OTLP/gRPC  localhost:4317
Zipkin     http://localhost:9411/api/v2/spans`}</pre>
    </details>
  </article>;
}
