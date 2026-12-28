"""Developer-invoked isolated verification outside the API. Requires a trusted local image."""
import argparse
import io
import json
import os
import re
import subprocess
import tarfile
import time
import uuid


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", cwd, "--no-replace-objects", *args], timeout=8)


def snapshot(revision, candidate, repo_dir="."):
    """Only ordinary tracked files. Never check out or execute repository filters."""
    if not re.fullmatch("[0-9a-f]{40}", revision) or git(repo_dir, "cat-file", "-t", revision) != b"commit\n":
        raise ValueError("Supply the exact commit")
    manifest = git(repo_dir, "ls-tree", "-rlz", revision).split(b"\0")
    if len(manifest) > 2001:
        raise ValueError("Use a small verification fixture")
    total = 0
    files = {}
    for entry in manifest:
        if not entry:
            continue
        header, name = entry.decode().split("\t", 1)
        mode, kind, digest, size = header.split()
        if (mode not in {"100644", "100755"} or kind != "blob"
                or not re.fullmatch(r"[a-zA-Z0-9_./-]{1,240}", name)
                or any(seg in ("", ".", "..", ".git", ".env") or seg.startswith(".env.")
                       for seg in name.split("/")) or name.endswith((".pem", ".key"))):
            raise ValueError("Only review sanitized fixture trees with ordinary files")
        total += int(size)
        if total > 8000000:
            raise ValueError("Fixture exceeds 8 MB")
        files[name] = git(repo_dir, "cat-file", "blob", digest)
    path = candidate["path"]
    if path not in files:
        raise ValueError("Candidate path not found in commit")
    original = files[path].decode()
    start = candidate["line"] - 1
    lines = original.splitlines(True)
    previous = candidate["original"]
    prev_lines = previous.splitlines(True)
    if start < 0 or not previous or "".join(lines[start:start + len(prev_lines)]) != previous:
        raise ValueError("Candidate does not match commit")
    lines[start:start + len(prev_lines)] = [candidate["proposed"]]
    return files, {**files, path: "".join(lines).encode()}


def pack(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o444
            archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def run(image, payload, command):
    name = "tf-review-" + uuid.uuid4().hex
    args = [
        "docker", "run", "--rm", "--pull=never", "--name", name, "--network=none",
        "--read-only", "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--pids-limit=48", "--memory=256m", "--memory-swap=256m", "--cpus=0.5",
        "--ulimit", "nofile=128:128", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=48m,mode=1777",
        "--workdir=/tmp", "--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--log-driver=none", "--entrypoint=/bin/sh", "-i", image,
        "-c", "mkdir work && cd work && tar -xf - && exec " + command,
    ]
    begin = time.monotonic()
    try:
        result = subprocess.run(args, input=payload, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"exit": result.returncode, "seconds": round(time.monotonic() - begin, 4)}
    except subprocess.TimeoutExpired:
        return {"exit": None, "timeout": True}
    finally:
        subprocess.run(["docker", "rm", "-f", name], timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def classify(before, after):
    if any(entry["exit"] is None or entry["exit"] >= 125 for entry in [*before.values(), *after.values()]):
        return "insufficient evidence", "insufficient_evidence"
    if any(entry["exit"] for entry in after.values()):
        return "verification failed", "verification_failed"
    if before["reproduction"]["exit"] == 1 and before["regression"]["exit"] == 0 and before["syntax"]["exit"] == 0:
        return "failure reproduced and resolved in fixture", "behaviorally_verified"
    return "tests passed without conclusive reproduction", "unconfirmed_reproduction"


def verify_in_docker(revision, candidate, image, *, repo_dir="."):
    checks = {
        "syntax": "python -m compileall -q .",
        "static_check": "python -c 'import ast, pathlib; [ast.parse(p.read_text()) for p in pathlib.Path(\".\").rglob(\"*.py\")]'",
        "reproduction": "python -m pytest -q tests/test_reproduction.py",
        "regression": "python -m pytest -q tests --ignore=tests/test_reproduction.py",
    }
    outcomes = []
    for files in snapshot(revision, candidate, repo_dir=repo_dir):
        payload = pack(files)
        outcomes.append({label: run(image, payload, cmd) for label, cmd in checks.items()})
    status, level = classify(*outcomes)
    return {
        "revision": revision,
        "pattern": candidate.get("pattern"),
        "evidence_rule": candidate.get("evidence_rule"),
        "baseline": outcomes[0],
        "candidate": outcomes[1],
        "image": image,
        "status": status,
        "verification_level": level,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate")
    parser.add_argument("image", help="Local image ID sha256:... containing Python, tar, pytest and fixture dependencies")
    parser.add_argument("--repo", default=".", help="Path to local sanitized fixture git repository")
    parser.add_argument("--approve", action="store_true", required=True)
    args = parser.parse_args()
    if not re.fullmatch("sha256:[a-f0-9]{64}", args.image) or os.stat(args.candidate).st_size > 512000:
        parser.error("Supply pinned local image and candidate under 512 KB")
    with open(args.candidate) as handle:
        report = json.load(handle)
    print(json.dumps(verify_in_docker(report["revision"], report["candidate"], args.image, repo_dir=args.repo), indent=2))
