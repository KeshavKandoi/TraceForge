# TraceForge for Python

Python 3.10+ instrumentation using the official OpenTelemetry SDK.

[Package registry](https://pypi.org/project/traceforge-observability/)

```sh
python -m pip install traceforge-observability
python -m pip check
```

Use your application's active virtual environment. If Python is not available as
`python`, use `python3` or the Windows `py` launcher. For managed projects,
use `uv add traceforge-observability` or `poetry add traceforge-observability`
and prefix the launch command with `uv run` or `poetry run`.

Version 0.1.1 targets OpenTelemetry SDK 1.44–1.46 and the corresponding
instrumentation release families. Do not force incompatible dependency
versions. If an existing provider cannot coexist with these dependencies,
configure its OTLP exporter instead of adding a second provider.

For Docker/Render, declare the dependency in the application manifest, rebuild
the image or environment, configure server-side secrets, and prefix the normal
Python startup command with `traceforge-run`. Confirm a fresh trace from the
configured service, not merely a historical workspace receipt.

Copy the authenticated settings from **Workspace → Integrations** and configure
the server environment with `TRACEFORGE_DSN` and optionally `OTEL_SERVICE_NAME`. Start an existing application
with `traceforge-run uvicorn main:app` or `traceforge-run python app.py`.

The launcher reads `.env` from the working directory and preserves settings
provided by your host. It loads instrumentation before application imports.
Install the framework or database drivers your application normally uses.
For Django, set `DJANGO_SETTINGS_MODULE` before startup. Isolated Python modes
that skip site initialization cannot load the runtime.

The exporter retains trace relationships, timing, status, and allowlisted HTTP
metadata. It omits URLs, headers, query strings, SQL, Redis commands, payloads,
and exception messages. Set `TRACEFORGE_LOG_EXPORTS=1` to check storage receipts.

Framework and database version support follows the bundled OpenTelemetry
instrumentors. Consult the instrumentation packages' supported dependency ranges. The app can still run when an optional instrumentor
reports an incompatible dependency.
