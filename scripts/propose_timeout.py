"""Offline review only. Read a tracked Python file at a specific Git commit."""
import argparse
import sys
from pathlib import Path
import json
from pathlib import PurePosixPath
import re
import subprocess


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
from repair import propose


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("revision")
    parser.add_argument("path")
    parser.add_argument("line", type=int)
    parser.add_argument("seconds", type=int)
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{40}", args.revision) or not re.fullmatch(r"[\w./-]+\.py", args.path) or ".." in PurePosixPath(args.path).parts:
        parser.error("Supply full commit SHA and relative Python path")
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], timeout=5)

    rev = git("rev-parse", "--verify", args.revision+"^{commit}").decode().strip()
    blob = rev + ":" + args.path
    if int(git("cat-file", "-s", blob)) > 256000:
        parser.error("File exceeds 256 KB")
    source = git("cat-file", "blob", blob).decode()
    result = propose(source, args.path, args.line, args.seconds) if source.endswith("\n") else None
    print(json.dumps(dict(revision=rev, candidate=result, guidance="Check dependency latency and caller deadline."), indent=2))
