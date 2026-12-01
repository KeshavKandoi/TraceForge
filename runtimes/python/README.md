# TraceForge for Python

Python 3.10+ instrumentation using the official OpenTelemetry SDK.

[Package registry](https://pypi.org/project/traceforge-observability/)

```sh
pip install traceforge-observability
```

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
instrumentors. For example, the bundled SQLAlchemy instrumentor supports
SQLAlchemy before 2.1. The app can still run when an optional instrumentor
reports an incompatible dependency.
