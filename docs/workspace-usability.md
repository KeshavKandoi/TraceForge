# Workspace usability audit

## Integrations

The original Node.js path spread application choices across five steps. It
showed seven selection controls, counting the four runtime radios separately,
and displayed deployment guidance, compatibility notes and a diagnostic
command in the primary flow.

| Item | Before | After |
| --- | --- | --- |
| Numbered steps | 5 | 4 |
| Default Node.js application selection controls | 7 | 4 |
| Locations for framework, package manager and deployment selectors | Distributed across install and startup | One application selection section |
| Workspace telemetry history | Prominent status even when unrelated to the selected service | Verification tied to the selected service and start time |
| Compatibility, diagnostics and existing Node options | Visible during setup | Expandable when needed |

The four steps cover application selection, installation, configuration and
startup, then verification. Dependency persistence is next to installation.
The environment block remains copyable with the credential masked by default.
Node uses runtime NODE_OPTIONS and retains the existing command. Python wraps
recognized simple commands while keeping arguments and uv or Poetry launchers.
Docker supports exec-form CMD and ENTRYPOINT with the existing argument array.
Render native describes its Start Command and Environment settings separately
from Docker. Shell-form startup chains need a manual change to the application
process. The guide only emits the selected deployment's instructions.

Application verification checks recently retained spans for the selected
service after the verification start time. Diagnostic traces have a separate
status. A bounded search checks at most 12 recent traces. Specific trace IDs can
also be checked. Low traffic and sampling can delay or prevent verification.

## Service Map

The old map only joined parents and children across instrumented services.
The new graph keeps those recorded relationships and adds client-observed
dependencies grouped by safe destination and type. HTTP, database, cache
and other remote calls use dashed nodes. When a client span is already
directly linked to another instrumented service, it stays represented by
the recorded cross-service edge.

Edges report retained calls, mean duration, recorded errors and the latest
representative trace. P95 requires at least 20 retained calls. The graph
cannot see how time is spent inside an uninstrumented destination. Existing
span metadata determines coverage. Missing destination details cannot be
recovered from the map. Database instrumentation can identify a system such
as SQLite or PostgreSQL without identifying a specific instance.

Real WorkForge-style jobs and requests verified GitHub, Supabase, Google APIs
and SQLite edges. Existing Python-to-Node delivery and three-service tracing
still verified recorded parent relationships and internal edges.

## Sampling and Intelligence

Sampling Studio starts with full tracing, offers head and tail strategies,
and keeps payload and Collector tuning under Advanced settings. The observed
preset uses one hour of retained trace counts and failures. Trace size and
slow-rate assumptions remain editable, and previously discarded traffic is
outside the estimate.

Artifact tests ran the published Python 0.1.4 wheel and Node.js 0.1.7 tarball
against a real local Lite backend. Both retained zero request traces with
parentbased_traceidratio at 0 and retained request traces at 1. Existing
providers own their own sampling configuration. Changes to SDK environment
variables take effect at application restart. Lite ingestion can separately
sample incoming batches. Standard installations can configure an
OpenTelemetry Collector with tail sampling, complete trace routing and
appropriate buffering. The Collector example is a processor fragment for
an existing traces pipeline. [OpenTelemetry sampling](https://opentelemetry.io/docs/concepts/sampling/) · [Collector tail sampling](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor)

Intelligence retains the workspace Isolation Forest score and distinguishes
statistical novelty from a recorded operational failure or a latency
threshold exceeded against comparable history. Novelty alone does not
create incidents or priority sampling recommendations. CORS preflight
identity is separate from ordinary OPTIONS. Health checks and jobs retain
their operation baselines. A sign-in 401 or 403 does not establish an
infrastructure failure by itself, and failures recorded on separate spans
still count. Slow health checks with adequate history and health checks
returning 5xx remain actionable. Prior incidents keep their state and are
labeled historical when their latest evidence falls outside the window.

## Verification and files

- The full local suite with ClickHouse, PostgreSQL and installed SDK artifacts
  reported 95 passed and 14 opt-in skips. The focused final Intelligence
  regression run reported 23 passed and two database cases skipped there.
- A local Docker run queried fresh ClickHouse-backed traces from both SDKs.
  Python recorded Sign-in request with trace `dcd8b6a63044f8725ac5cc5e21c9b8cb`.
  Node recorded Health check with trace `ec1a93187dba12cc2f715f7d717fb447`.
  The Python container used the installed wheel and exec-form launcher.
  The Node container used a mounted project with the tarball installed and
  retained its normal Node command.
- Chromium covered 11 views across seven widths from 320 to 1920 px and native
  browser zoom of 100%, 125%, 150% and 200%, including keyboard access to the
  Span Inspector. The initial browser run exposed an ambiguous Runtime
  control label. The label was corrected and subsequent browser runs passed.
- Application code changed in `apps/api/{main,queries,intelligence,intelligence_api}.py`,
  `apps/web/app/style.css` and `apps/web/app/workspace/{dashboard,integration-guide,intelligence,trace-detail}.tsx`.
  Regression coverage changed in the browser tests and the Intelligence,
  SDK storage, Node delivery and WorkForge tests.
- Hosted deployment steps were exercised as browser guidance. Runtime
  deployment and trace delivery were verified locally. The SDK packages and
  database schema are unchanged.
