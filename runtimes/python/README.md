# TraceForge Python instrumentation

Use Python 3.10–3.14 in your application’s virtual environment. TraceForge
0.1.2 supports OpenTelemetry SDK 1.44–1.46. The base package covers manual
OpenTelemetry spans and native FastAPI tracing (FastAPI 0.142+).
Install the extra for the framework or library you want traced:

| Application or client | Package |
| --- | --- |
| FastAPI 0.142+ or manual spans | `traceforge-observability` |
| FastAPI before 0.142 | `traceforge-observability[fastapi]` |
| Flask or Django | `traceforge-observability[flask]` or `traceforge-observability[django]` |
| HTTP and data clients | Extras `requests`, `httpx`, `sqlalchemy`, `psycopg`, `psycopg2`, `redis` |

Keep the app’s own framework dependencies in its manifest. Extras install the
matching OpenTelemetry instrumentors. Libraries with installed instrumentors
are discovered on startup. Upgrade users of 0.1.0 can select multiple extras,
for example `traceforge-observability[flask,requests,redis]`.

```sh
python -m pip install "traceforge-observability[flask]>=0.1.2,<0.2"
uv add "traceforge-observability[flask]>=0.1.2,<0.2"
poetry add "traceforge-observability[flask]>=0.1.2,<0.2"
```

Use `python3 -m pip` or the Windows launcher `py -m pip` when appropriate.
Add the selected package and extras to your existing deployment manifest.
MeMorae’s FastAPI 0.142.2 requires OpenTelemetry API 1.44 or later. It
resolves with the existing API 1.45.1 constraint and matching SDK 1.45.1.

Copy the workspace connection URL into `TRACEFORGE_DSN` and set
`OTEL_SERVICE_NAME` to the service shown in Trace Explorer. Keep the DSN on the
server. The launcher reads the current directory's `.env` by default.
`traceforge-run --env-file PATH ...` selects another file. Existing environment
values take precedence.

Prefix your normal startup with `traceforge-run` and replace the example module
and arguments with your application's entry point.

| Application | Example |
| --- | --- |
| FastAPI development | `traceforge-run python -m uvicorn your_module:app --reload` |
| FastAPI production | `traceforge-run python -m uvicorn your_module:app` |
| Gunicorn ASGI workers | `traceforge-run gunicorn -k uvicorn.workers.UvicornWorker -w 2 your_module:app` |
| Flask development | `traceforge-run python -m flask --app your_module run` |
| Django development | `traceforge-run python manage.py runserver` |
| Standalone module | `traceforge-run python -m your_module` |

Use `uv run` or `poetry run` before the launcher for those environments. For a
hosted service, update its dependency manifest, rebuild its application image or
environment, configure the secret and service name on the Python service, and
restart with the prefixed command.

```sh
traceforge doctor
traceforge doctor --send
```

The first command checks local configuration. The second sends one synthetic
span for the configured service and reports the OTLP acknowledgement and Lite
storage receipt when available. Enter the printed trace ID in
**Workspace → Integrations** to verify trace retrieval. Also exercise a normal
application request to verify that the launcher and its instrumentors work.
Run `python -m pip check` for dependency incompatibilities.

TraceForge leaves an already active OpenTelemetry provider and Python startup hook
in place. For an app that initializes OpenTelemetry or an OpenTelemetry-backed
Sentry provider during startup, use the app’s usual command and add an
OTLP/HTTP protobuf span exporter through the existing provider or Collector.
Use the endpoint and authorization shown under **Workspace → Integrations →
OpenTelemetry**. Framework and
library coverage depends on the installed versions and upstream instrumentors.
For Gunicorn, let workers load the app after fork. The launcher initializes
tracing in those workers. Gunicorn’s `--preload` (`preload_app`) imports the app
in the master and falls outside automatic framework coverage. Use the
application’s exporter or worker setup for that configuration. Automatic Celery
task instrumentation has not been verified.

The launcher detects an installed APScheduler 3.x and instruments job
execution through its built-in thread-pool and asyncio runners. A delayed job
starts its own trace. Instrumented outbound requests and database operations
are its children. If an application carries the earlier scheduling span
context, it can record an OpenTelemetry span link. APScheduler 4 and custom
executors require separate instrumentation.

Automatic export retains framework route templates, outbound destination hosts,
allowlisted database commands and HTTP status codes. The exporter omits raw
URLs and paths, headers, SQL text, Redis keys, payloads and exception messages.
Use a static dotted name and the attribute `traceforge.operation.source=explicit`
for an application-defined business operation. Set `TRACEFORGE_LOG_EXPORTS=1` for acknowledgement logs.
`OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` and `OTEL_BSP_EXPORT_TIMEOUT` are in
milliseconds. The batch timeout must exceed the transport timeout.
