# TraceForge Python instrumentation

Use Python 3.10–3.14 in your application's virtual environment. TraceForge
0.1.1 allows OpenTelemetry SDK 1.44–1.46 and matching instrumentors. OpenTelemetry
packages enforce their SDK and semantic-convention dependencies via package
metadata. Keep your application lockfile and run a dependency check after
installation. The instrumentors stay bundled so existing installations continue
to discover supported installed libraries automatically.

```sh
python -m pip install traceforge-observability
python -m pip check
```

Use `python3 -m pip` if your interpreter is named `python3`, or `py -m pip`
with the Windows Python launcher. Create a virtual environment using
`python -m venv .venv`. Managed projects can use
`uv add traceforge-observability` or `poetry add traceforge-observability`.
Include the dependency in your existing `requirements.txt` or `pyproject.toml`
when building a Docker image or deploying a service.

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

The SDK leaves an already active OpenTelemetry provider and Python startup hook in place. Where your
application initializes its own provider later in startup, launch it normally
and add an OTLP/HTTP protobuf span exporter through the provider's supported
setup. Avoid running multiple auto-instrumentation launchers. Framework and
library coverage depends on the installed versions and upstream instrumentors.
For Gunicorn, let workers load the app after fork. The launcher initializes
tracing in those workers. Gunicorn’s `--preload` (`preload_app`) imports the app
in the master and falls outside automatic framework coverage. Use the
application’s exporter or worker setup for that configuration. Automatic Celery
task instrumentation has not been verified.

Automatic export sends bounded, allowlisted operation metadata. The exporter
omits URLs, headers, SQL statements, Redis commands, payloads and exception
messages. Set `TRACEFORGE_LOG_EXPORTS=1` for acknowledgement logs.
`OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` and `OTEL_BSP_EXPORT_TIMEOUT` are in
milliseconds. The batch timeout must exceed the transport timeout.
