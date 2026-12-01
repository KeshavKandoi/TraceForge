"""Python startup hook enabled by traceforge-run."""
import sys

try:
    from traceforge_observability.runtime import start

    start()
except Exception:
    print("[TraceForge] tracing disabled: invalid configuration or initialization failure",
          file=sys.stderr)
