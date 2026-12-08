"""Python startup hook enabled by traceforge-run."""

import os
import sys
from importlib.machinery import PathFinder
from importlib.util import module_from_spec
from pathlib import Path


def run_existing_hook():
    here = Path(__file__).resolve().parent
    paths = [directory for directory in sys.path if Path(directory).resolve() != here]
    spec = PathFinder.find_spec("sitecustomize", paths)
    if spec is None or spec.loader is None:
        return

    # The normal import must expose the existing hook under its original name.
    # Let the hook run before TraceForge checks for a registered provider.
    bootstrap = sys.modules[__name__]
    original = module_from_spec(spec)
    sys.modules[__name__] = original
    try:
        spec.loader.exec_module(original)
    except BaseException:
        sys.modules[__name__] = bootstrap
        raise


def initialize():
    try:
        from traceforge_observability.runtime import start

        start()
    except Exception:
        print("[TraceForge] tracing disabled: invalid configuration or initialization failure",
              file=sys.stderr)


def gunicorn_command():
    args = sys.orig_argv[1:]
    return bool(args) and (
        Path(args[0]).name == "gunicorn" or args[:2] == ["-m", "gunicorn"]
    )


run_existing_hook()
if hasattr(os, "register_at_fork") and gunicorn_command():
    # Gunicorn normally loads the application in its worker after fork.
    # Keep framework imports and the background exporter out of the master.
    master = os.getpid()

    def initialize_worker():
        if os.getppid() == master:
            initialize()

    os.register_at_fork(after_in_child=initialize_worker)
else:
    initialize()
