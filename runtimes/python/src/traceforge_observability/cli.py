"""Launch a Python command with instrumentation loaded before application imports."""
import argparse
import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv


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
    if options.env_file.is_file():
        # An injected environment takes precedence. Do not expand variables into secrets.
        load_dotenv(options.env_file, override=False, interpolate=False)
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
