"""Launch a Python command with instrumentation loaded before application imports."""
import argparse
import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv


def load_settings(env_file):
    if env_file.is_file():
        # An injected environment takes precedence. Do not expand variables into secrets.
        load_dotenv(env_file, override=False, interpolate=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    command = options.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("provide a Python command, such as uvicorn main:app")
    load_settings(options.env_file)
    bootstrap = str(Path(__file__).with_name("_bootstrap"))
    inherited = os.environ.get("PYTHONPATH")
    if os.environ.get("TRACEFORGE_DSN"):
        os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, (bootstrap, os.getcwd(), inherited)))
    if command[0] in {"python", "python3"}:
        command[0] = sys.executable
    executable = shutil.which(command[0])
    if executable is None:
        parser.error("application command was not found on PATH")
    os.execv(executable, command)


def doctor():
    parser = argparse.ArgumentParser(description="Check TraceForge settings and optionally send one synthetic trace.")
    parser.add_argument("action", choices=["doctor"])
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--send", action="store_true", help="Send one diagnostic trace to the configured workspace.")
    options = parser.parse_args()
    load_settings(options.env_file)

    from importlib.metadata import version
    from importlib.util import find_spec

    print(f"Python {sys.version.split()[0]}, TraceForge {version('traceforge-observability')}")
    try:
        from opentelemetry import trace

        from .runtime import Exporter, ExportFailure, INSTRUMENTATION, connection, service_resource, timeout
    except ImportError:
        print("Could not load TraceForge dependencies. Check the application environment with python -m pip check.",
              file=sys.stderr)
        return 1

    available = [dependency for dependency, _, _ in INSTRUMENTATION if find_spec(dependency)]
    print("Detected libraries (presence only): " + (", ".join(available) or "none"))
    if not isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
        print("An OpenTelemetry provider is already active in this process.")
    try:
        endpoint, key = connection(os.environ.get("TRACEFORGE_DSN", ""))
        export_timeout = timeout("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", 60000)
        if timeout("OTEL_BSP_EXPORT_TIMEOUT", export_timeout + 5000) <= export_timeout:
            raise ValueError
    except ValueError:
        print("Invalid connection URL or export timeouts. Check TRACEFORGE_DSN and OTLP/BSP timeout settings.",
              file=sys.stderr)
        return 1
    print("Export configuration valid.")
    if not options.send:
        print("Run traceforge doctor --send to test delivery.")
        return 0

    # Build a sampled probe without touching the global provider or sampler.
    from secrets import token_hex
    from time import time_ns

    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.trace import SpanContext, TraceFlags

    trace_id = token_hex(16)
    now = time_ns()
    span = ReadableSpan(
        "traceforge.diagnostic",
        context=SpanContext(int(trace_id, 16), int(token_hex(8), 16), False, TraceFlags(1)),
        resource=service_resource(), start_time=now, end_time=now,
    )
    print(f"Sending diagnostic trace {trace_id}.", flush=True)
    try:
        retained = Exporter(endpoint, key, export_timeout / 1000).deliver([span])
    except Exception as failure:
        reason = str(failure) if isinstance(failure, ExportFailure) else "network or serialization error"
        print(f"Export failed ({reason}). Check credentials, backend availability and ingestion status.", file=sys.stderr)
        return 1
    if retained == 0:
        print("Export acknowledged. Lite reported zero spans retained.", file=sys.stderr)
        return 1
    print("Export acknowledged. " + ("Storage acknowledged by Lite." if retained == 1 else "Storage unverified."))
    print("Enter the trace ID in Workspace → Integrations to check retrieval for the selected service.")
    return 0
