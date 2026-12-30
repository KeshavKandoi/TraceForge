"""Developer-invoked isolated verification outside the API. Requires a trusted local image."""
import argparse
import io
import hashlib
import difflib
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
    if (not re.fullmatch(r"[A-Za-z0-9_./-]+\.(?:py|[mc]?js|ts)",path) or
            "tests" in path.split("/") or path.startswith("test_") or path.endswith("conftest.py")):
        raise ValueError("Only application modules can be repaired")
    return apply_change(files, candidate)


def apply_change(files, candidate):
    path = candidate["path"]
    original = files[path].decode()
    start = candidate["line"] - 1
    lines = original.splitlines(True)
    previous = candidate["original"]
    prev_lines = previous.splitlines(True)
    actual = "".join(lines[start:start + len(prev_lines)])
    suffix = "\n" if actual.endswith("\n") and not previous.endswith("\n") else ""
    if start < 0 or not previous or actual != previous + suffix:
        raise ValueError("Candidate does not match commit")
    lines[start:start+len(prev_lines)] = [candidate["proposed"] + suffix]
    changed = "".join(lines)
    if changed == original or len(changed.encode()) > 512000:
        raise ValueError("Invalid replacement")
    if path.endswith(".py"):
        diff = "".join(difflib.unified_diff(original.splitlines(True), changed.splitlines(True),
                                            "a/"+path, "b/"+path))
    else:
        # The JS generator displays a replacement-only hunk. Bind every displayed
        # line, path and offset to the exact bytes used in the container.
        removed = previous.split("\n")
        added = candidate["proposed"].split("\n")
        line = start + 1
        diff = (f"--- a/{path}\n+++ b/{path}\n"
                f"@@ -{line},{len(removed)} +{line},{len(added)} @@\n"
                + "".join("-" + item + "\n" for item in removed)
                + "".join("+" + item + "\n" for item in added))
    if "diff" in candidate and diff != candidate["diff"]:
        raise ValueError("Reviewed diff differs from the replayed change")
    return files, {**files, path: changed.encode()}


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
    if set(before)!=set(after) or not {"syntax","reproduction","regression"} <= set(before):
        return "incomplete check set", "insufficient_evidence"
    if any(entry["exit"] is None or entry["exit"] >= 125 for entry in [*before.values(), *after.values()]):
        return "insufficient evidence", "insufficient_evidence"
    if any(entry["exit"] for entry in after.values()):
        return "verification failed", "verification_failed"
    if before["reproduction"]["exit"] == 1 and all(
            record["exit"]==0 for key,record in before.items() if key!="reproduction"):
        return "failure reproduced and resolved in fixture", "behaviorally_verified"
    return "tests passed without conclusive reproduction", "unconfirmed_reproduction"


def project_checks(path):
    """A fixed policy. No candidate, repository or workflow field supplies a host command."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,239}",path) or ".." in path.split("/"):
        raise ValueError("Invalid application module")
    if path.endswith(".py"):
        return {
            "type_check": "python -I -m mypy --no-incremental --strict --config-file=/dev/null "+path,
            "security": "python -I -m bandit -q -f json --ignore-nosec "+path,
            "contracts": "python -I -m pytest -q --disable-warnings -p no:cacheprovider tests/test_contracts.py",
        }
    return {
        "type_check": "tsc --noEmit --allowJs --checkJs --strict --target ES2022 --module nodenext --skipLibCheck false "+path,
        "security": "semgrep scan --config=/opt/policy/javascript.yml --disable-version-check --metrics=off --error --no-git-ignore --disable-nosem "+path,
        "contracts": "node --test tests/contracts.cjs",
    }


def fixture_digest(files):
    h=hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode()+b"\x00"+hashlib.sha256(files[name]).digest())
    return h.hexdigest()


def verify_in_docker(revision, candidate, image, *, repo_dir=".", strict=False):
    versions=snapshot(revision, candidate, repo_dir=repo_dir)
    return evaluate_snapshots(revision,candidate,image,versions,strict=strict)


def evaluate_snapshots(revision, candidate, image, versions, *, strict=False):
    """Only the developer-side runner launches isolated, offline verification."""
    if not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("Expected pinned local image ID")
    if not candidate["path"].endswith(".py"):
        checks = {
            "syntax": "node --check " + candidate["path"],
            "static_check": "node --check tests/reproduction.cjs && node --check tests/regression.cjs",
            "reproduction": "node --test tests/reproduction.cjs",
            "regression": "node --test tests/regression.cjs",
        }
        if not re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_./-]*", candidate["path"]):
            raise ValueError("Invalid JS path")
    else:
        checks = {
            "syntax": "python -m compileall -q .",
            "static_check": "python -c 'import ast, pathlib; [ast.parse(p.read_text()) for p in pathlib.Path(\".\").rglob(\"*.py\")]'",
            "reproduction": "python -m pytest -q tests/test_reproduction.py",
            "regression": "python -m pytest -q tests --ignore=tests/test_reproduction.py",
        }
    if strict:
        checks.update(project_checks(candidate["path"]))
        if not versions[0].get("tests/test_contracts.py" if candidate["path"].endswith(".py") else "tests/contracts.cjs"):
            raise ValueError("Strict profile requires a separate behavior contract suite")
        if any(versions[0].get(name)!=versions[1].get(name) for name in set(versions[0])|set(versions[1])
               if name!=candidate["path"]):
            raise ValueError("Out-of-scope fixture modification")
    outcomes = []
    for files in versions:
        payload = pack(files)
        outcomes.append({label: run(image, payload, cmd) for label, cmd in checks.items()})
    status, level = classify(*outcomes)
    return {
        "revision": revision,
        "profile": "project" if strict else "fixture",
        "snapshot_hashes": [fixture_digest(files) for files in versions],
        "diff_sha256": hashlib.sha256(candidate.get("diff", "").encode()).hexdigest(),
        "pattern": candidate.get("pattern"),
        "evidence_rule": candidate.get("evidence_rule"),
        "baseline": outcomes[0],
        "candidate": outcomes[1],
        "image": image,
        "status": status,
        "verification_level": level,
    }


def issue_receipt(result, workspace, incident, resolution):
    """Trusted host only. Use the in-memory output of the approved replay."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
    import attestations

    required={"type_check","security","contracts","regression","syntax","static_check","reproduction"}
    if (result.get("profile")!="project" or set(result.get("candidate",{}))!=required
            or set(result.get("baseline",{}))!=required or len(result.get("snapshot_hashes",[]))!=2
            or classify(result["baseline"],result["candidate"])[1]!=result["verification_level"]):
        raise ValueError("A complete project verification profile is required to sign")
    patch = resolution.get("patch_diff") or ""
    if (result["verification_level"] != "behaviorally_verified"
            or resolution.get("verification_level") != "behaviorally_verified"
            or resolution.get("receipt") is not None or not patch.strip()
            or hashlib.sha256(patch.encode()).hexdigest() != result["diff_sha256"]):
        raise ValueError("A matching successful replay is required")
    claims = {k: v for k, v in resolution.items() if k != "receipt"}
    receipt = dict(revision=result["revision"], image=result["image"],
                   runs=attestations.digest(result), issued=int(time.time()))
    receipt["signature"] = attestations.proof(
        os.environ["TRACEFORGE_VERIFIER_SECRET"], workspace, incident,
        receipt["revision"], receipt["image"], claims, receipt["runs"], receipt["issued"])
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate")
    parser.add_argument("image", help="Local image ID sha256:... containing Python, tar, pytest and fixture dependencies")
    parser.add_argument("--repo", default=".", help="Path to local sanitized fixture git repository")
    parser.add_argument("--approve", action="store_true", required=True)
    parser.add_argument("--resolution", help="Reviewed complete resolution JSON including schema defaults")
    parser.add_argument("--workspace")
    parser.add_argument("--incident")
    parser.add_argument("--project-checks", action="store_true",
                        help="Require pinned project tools, type checker, security scanner and contractual tests.")
    args = parser.parse_args()
    if not re.fullmatch("sha256:[a-f0-9]{64}", args.image) or os.stat(args.candidate).st_size > 512000:
        parser.error("Supply pinned local image and candidate under 512 KB")
    with open(args.candidate) as handle:
        report = json.load(handle)
    result = verify_in_docker(report["revision"], report["candidate"], args.image, repo_dir=args.repo, strict=bool(args.project_checks or args.resolution))
    if args.resolution:
        if result["profile"]!="project" or any(result["candidate"][stage]["exit"]!=0
                for stage in ("type_check","security","contracts")):
            parser.error("Project checks are required for signing")
        if not args.workspace or not args.incident:
            parser.error("Signing requires workspace, incident and a reviewed diff")
        with open(args.resolution) as handle:
            result["receipt"] = issue_receipt(result, args.workspace, args.incident, json.load(handle))
    print(json.dumps(result, indent=2))
    if result["verification_level"] != "behaviorally_verified":
        raise SystemExit(1)
