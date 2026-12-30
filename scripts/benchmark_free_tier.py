"""Constrained free-tier deployment feasibility benchmark inside a 512 MiB / 0.5 vCPU container."""
from __future__ import annotations

import concurrent.futures
import json
import subprocess
import sys
import os
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "tf-api-free:bench"



def _docker_stats(name: str) -> dict[str, str]:
    out = subprocess.check_output(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", name],
        text=True,
    ).strip()
    return json.loads(out) if out else {}


def _http_get(url: str, headers: dict[str, str] | None = None, timeout: float = 10.0) -> tuple[int, bytes, float]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), (time.perf_counter() - t0) * 1000
    except urllib.error.HTTPError as err:
        return err.code, err.read(), (time.perf_counter() - t0) * 1000


def _http_post(url: str, body: bytes, headers: dict[str, str], timeout: float = 10.0) -> tuple[int, bytes, float]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), (time.perf_counter() - t0) * 1000
    except urllib.error.HTTPError as err:
        return err.code, err.read(), (time.perf_counter() - t0) * 1000


def main() -> None:
    build = subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(ROOT / "apps" / "api")], capture_output=True, text=True)
    if build.returncode != 0:
        raise RuntimeError(f"Docker build failed: {build.stderr}")

    cname = "tf-free-bench-"+secrets.token_hex(5)
    token = secrets.token_hex(32)
    ikey = secrets.token_hex(32)
    cpu = float(os.getenv("TF_BENCH_CPU", "0.1"))
    env = dict(os.environ,TRACEFORGE_TOKEN=token,TRACEFORGE_INGESTION_KEY=ikey,
               TINYBIRD_READ_TOKEN="local-read",TINYBIRD_WRITE_TOKEN="local-append")
    started = time.perf_counter()
    subprocess.check_call([
        "docker", "run", "-d", "--rm", "--name", cname,
        "--memory=512m", "--memory-swap=512m", f"--cpus={cpu}", "--network=bridge",
        "-p", "127.0.0.1::8000", "-e", "TRACEFORGE_TOKEN", "-e", "TRACEFORGE_INGESTION_KEY",
        "-e", "TELEMETRY_STORAGE_BACKEND=tinybird", "-e", "TINYBIRD_READ_TOKEN",
        "-e", "TINYBIRD_WRITE_TOKEN", "-e", "TRACEFORGE_LOW_MEMORY_MODE=1", IMAGE
    ], stdout=subprocess.DEVNULL, env=env)

    try:
        port = subprocess.check_output(["docker","port",cname,"8000/tcp"],text=True).strip().split(":")[-1]
        def cgroup(file):
            return subprocess.check_output(["docker","exec",cname,"cat","/sys/fs/cgroup/"+file],text=True).strip()
        cold_start_ms = None
        for _ in range(100):
            try:
                status, _, _ = _http_get(f"http://127.0.0.1:{port}/health/live", timeout=1.0)
                if status == 200:
                    cold_start_ms = round((time.perf_counter() - started) * 1000, 1)
                    break
            except Exception:
                time.sleep(0.1)
        if cold_start_ms is None:
            raise RuntimeError("API container failed to become live within 10s")

        # Idle memory & startup RSS
        _, res_body, _ = _http_get(f"http://127.0.0.1:{port}/health/resources")
        startup_resources = json.loads(res_body)
        idle_stats = _docker_stats(cname)

        # Oversized payload (> 4 MiB) rejection test
        oversized = b"X" * (4 * 1024 * 1024 + 64)
        oversize_code, _, oversize_ms = _http_post(
            f"http://127.0.0.1:{port}/v1/traces",
            oversized,
            {"Authorization": f"Bearer {ikey}", "Content-Type": "application/x-protobuf"},
        )

        # Concurrent requests under constrained CPU/memory (32 concurrent /knowledge & /health/resources calls)
        auth_headers = {"Authorization": f"Bearer {token}"}
        start_cpu = int(cgroup("cpu.stat").split()[1])
        latencies: list[float] = []
        statuses: list[int] = []
        t0=time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            futs = [
                pool.submit(_http_get, f"http://127.0.0.1:{port}/api/v1/knowledge?q=timeout", auth_headers)
                for _ in range(36)
            ]
            for fut in futs:
                st, _, lat = fut.result()
                statuses.append(st)
                latencies.append(lat)
        wall = time.perf_counter() - t0
        cpu_seconds=(int(cgroup("cpu.stat").split()[1])-start_cpu)/1_000_000
        _, after_body, _ = _http_get(f"http://127.0.0.1:{port}/health/resources")
        after_resources = json.loads(after_body)
        after_stats = _docker_stats(cname)

        ordered = sorted(latencies)
        p95 = ordered[int(0.95 * (len(ordered) - 1))]
        report = {
            "container_limits": {"memory": "512m", "cpus": cpu, "platform": "local Docker simulation of Render Free Tier"},
            "scope":"Local API startup, oversize rejection and knowledge only. No cloud requests.",
            "peak_bytes":int(cgroup("memory.peak")),
            "burst_cpu_seconds":cpu_seconds,
            "burst_requests_per_second":round(len(statuses)/wall,2),
            "p99_ms":round(max(ordered),3),
            "raw_ms":latencies,
            "cold_start_ms": cold_start_ms,
            "startup_resources": startup_resources,
            "idle_docker_stats": idle_stats,
            "oversized_payload_test": {"bytes": len(oversized), "status": oversize_code, "latency_ms": round(oversize_ms, 2)},
            "concurrent_burst": {
                "requests": len(statuses),
                "workers": 12,
                "ok_count": sum(s == 200 for s in statuses),
                "wall_seconds": round(wall, 3),
                "p50_ms": round(ordered[len(ordered) // 2], 2),
                "p95_ms": round(p95, 2),
            },
            "post_burst_resources": after_resources,
            "post_burst_docker_stats": after_stats,
        }
        print(json.dumps(report, indent=2))
    finally:
        subprocess.run(["docker", "rm", "-f", cname], capture_output=True)


if __name__ == "__main__":
    main()
