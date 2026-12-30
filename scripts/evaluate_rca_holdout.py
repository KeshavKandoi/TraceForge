"""Reproducible 66-scenario Dev/Validation/Held-Out RCA & Repair Evaluation."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import resource
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
    return ordered[idx]


def _make_otel_scenario(
    scenario_id: str,
    split: str,
    category: str,
    seed: int,
) -> dict[str, Any]:
    """Generate controlled OTLP span trees using the real OpenTelemetry Python SDK."""
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import StatusCode

    sink = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    tracer = provider.get_tracer(f"eval.{split}.{scenario_id}")

    base_ns = 1_700_000_000_000_000_000 + seed * 1_000_000_000
    spans: list[dict[str, Any]] = []

    if category in ("single_failure", "cascading_failure", "failed_fallback", "recovered_control",
                    "healthy_control", "misleading_correlation", "deployment_regression"):
        def sql_fail():
            with sqlite3.connect(":memory:") as conn:
                conn.execute("SELECT missing_col FROM missing_tbl")

        def permission_fail():
            raise PermissionError("access denied by policy")

        def transport_fail():
            raise ConnectionError("upstream socket reset")

        def timeout_fail():
            raise TimeoutError("deadline exceeded after 2000ms")

        try:
            root_attrs = {"http.status_code": 200}
            if category == "healthy_control":
                with tracer.start_as_current_span("api-gateway", attributes=root_attrs):
                    with tracer.start_as_current_span("auth-service"):
                        time.sleep(0.001)
                    with tracer.start_as_current_span("catalog-db", attributes={"db.system": "sqlite"}):
                        with sqlite3.connect(":memory:") as c:
                            c.execute("SELECT 1").fetchall()
            elif category == "recovered_control":
                with tracer.start_as_current_span("api-gateway"):
                    try:
                        with tracer.start_as_current_span("primary-cache", set_status_on_exception=False):
                            raise ConnectionRefusedError("cache warm miss")
                    except ConnectionRefusedError:
                        pass
                    with tracer.start_as_current_span("fallback-db", attributes={"db.system": "sqlite"}):
                        time.sleep(0.001)
            elif category == "single_failure":
                action = sql_fail if seed % 2 == 0 else timeout_fail
                leaf = "orders-db" if seed % 2 == 0 else "shipping-client"
                leaf_attrs = {"db.system": "postgresql"} if seed % 2 == 0 else {"http.status_code": 504}
                with tracer.start_as_current_span("api-gateway", attributes={"http.status_code": 500}):
                    with tracer.start_as_current_span("orders-service", set_status_on_exception=False):
                        with tracer.start_as_current_span(leaf, attributes=leaf_attrs):
                            action()
            elif category == "cascading_failure":
                with tracer.start_as_current_span("edge-proxy", attributes={"http.status_code": 502}):
                    with tracer.start_as_current_span("checkout-api", attributes={"http.status_code": 500}):
                        with tracer.start_as_current_span("payment-worker"):
                            with tracer.start_as_current_span("ledger-db", attributes={"db.system": "postgresql"}):
                                sql_fail()
            elif category == "failed_fallback":
                with tracer.start_as_current_span("checkout-api", attributes={"http.status_code": 500}):
                    with tracer.start_as_current_span("orchestrator"):
                        try:
                            with tracer.start_as_current_span("fallback-mirror"):
                                transport_fail()
                        except ConnectionError:
                            pass
                        with tracer.start_as_current_span("auth-policy" if seed % 2 == 0 else "primary-db",
                                                          attributes={"db.system": "postgresql"} if seed % 2 else {}):
                            if seed % 2 == 0:
                                permission_fail()
                            else:
                                sql_fail()
            elif category == "misleading_correlation":
                with tracer.start_as_current_span("gateway", attributes={"http.status_code": 500}):
                    with tracer.start_as_current_span("slow-healthy-report"):
                        time.sleep(0.012)
                    try:
                        with tracer.start_as_current_span("caught-cache-blip", set_status_on_exception=False):
                            raise ValueError("stale key ignored")
                    except ValueError:
                        pass
                    with tracer.start_as_current_span("billing-validator"):
                        permission_fail()
            elif category == "deployment_regression":
                with tracer.start_as_current_span("ingress", attributes={"http.status_code": 500, "service.version": f"v2.{seed}.0"}):
                    with tracer.start_as_current_span("new-release-worker", attributes={"service.version": f"v2.{seed}.0"}):
                        timeout_fail()
        except Exception:
            pass

        for record in sink.get_finished_spans():
            attrs = dict(record.attributes or {})
            sc = attrs.get("http.status_code")
            spans.append({
                "span_id": format(record.context.span_id, "016x"),
                "service": record.name,
                "parent_id": format(record.parent.span_id, "016x") if record.parent else "",
                "operation": f"{record.name}.handle",
                "start_ns": str(record.start_time),
                "end_ns": str(record.end_time),
                "failed": record.status.status_code == StatusCode.ERROR,
                "exception_observed": any(e.name == "exception" for e in record.events),
                "http_status_class": int(sc) // 100 if isinstance(sc, (int, float)) else None,
                "database_span": "db.system" in attrs,
                "event_attributes": [
                    {"exception.type": e.attributes.get("exception.type", "Exception")}
                    for e in record.events if e.name == "exception"
                ],
            })
        spans.sort(key=lambda r: int(r["start_ns"]))
    provider.shutdown()

    if category == "multi_simultaneous":
        spans = [
            {"span_id": "root", "service": "api", "operation": "POST /checkout", "parent_id": "",
             "start_ns": str(base_ns), "end_ns": str(base_ns + 120_000_000), "failed": True,
             "http_status_class": 5, "database_span": False, "exception_observed": False, "event_attributes": []},
            {"span_id": "branch-a", "service": "inventory", "operation": "reserve", "parent_id": "root",
             "start_ns": str(base_ns + 10_000_000), "end_ns": str(base_ns + 40_000_000), "failed": True,
             "http_status_class": None, "database_span": False, "exception_observed": False, "event_attributes": []},
            {"span_id": "leaf-a", "service": "inventory-db", "operation": "SELECT FOR UPDATE", "parent_id": "branch-a",
             "start_ns": str(base_ns + 12_000_000), "end_ns": str(base_ns + 38_000_000), "failed": True,
             "http_status_class": None, "database_span": True, "exception_observed": True,
             "event_attributes": [{"exception.type": "OperationalError"}]},
            {"span_id": "leaf-b", "service": "fraud-http", "operation": "POST /score", "parent_id": "root",
             "start_ns": str(base_ns + 45_000_000), "end_ns": str(base_ns + 110_000_000), "failed": True,
             "http_status_class": 5, "database_span": False, "exception_observed": True,
             "event_attributes": [{"exception.type": "TimeoutError"}]},
        ]
    elif category == "missing_telemetry":
        # Parent span missing between edge and db-leaf; orphan db-leaf has strongest origin evidence
        spans = [
            {"span_id": "edge", "service": "edge", "operation": "GET /items", "parent_id": "",
             "start_ns": str(base_ns), "end_ns": str(base_ns + 90_000_000), "failed": True,
             "http_status_class": 5, "database_span": False, "exception_observed": False, "event_attributes": []},
            {"span_id": "orphan-db", "service": "catalog-db", "operation": "SELECT *", "parent_id": "missing-mid-span",
             "start_ns": str(base_ns + 15_000_000), "end_ns": str(base_ns + 75_000_000), "failed": True,
             "http_status_class": None, "database_span": True, "exception_observed": True,
             "event_attributes": [{"exception.type": "PoolTimeout"}]},
        ]
    elif category == "clock_skew":
        # Child timestamp skewed past parent's end_ns (negative control or skewed origin)
        spans = [
            {"span_id": "gateway", "service": "gateway", "operation": "POST /pay", "parent_id": "",
             "start_ns": str(base_ns + 5_000_000), "end_ns": str(base_ns + 50_000_000), "failed": True,
             "http_status_class": None, "database_span": False, "exception_observed": False, "event_attributes": []},
            {"span_id": "payments-db", "service": "payments-db", "operation": "INSERT", "parent_id": "gateway",
             "start_ns": str(base_ns), "end_ns": str(base_ns + 80_000_000), "failed": True,
             "http_status_class": None, "database_span": True, "exception_observed": True,
             "event_attributes": [{"exception.type": "DeadlockDetected"}]},
        ]

    expected_by_cat = {
        "healthy_control": [],
        "recovered_control": [],
        "single_failure": ["orders-db" if seed % 2 == 0 else "shipping-client"],
        "cascading_failure": ["ledger-db"],
        "failed_fallback": ["auth-policy" if seed % 2 == 0 else "primary-db"],
        "misleading_correlation": ["billing-validator"],
        "deployment_regression": ["new-release-worker"],
        "multi_simultaneous": ["inventory-db", "fraud-http"],
        "missing_telemetry": ["catalog-db"],
        "clock_skew": ["payments-db"],
    }
    return {
        "id": scenario_id,
        "split": split,
        "category": category,
        "expected": expected_by_cat[category],
        "spans": spans,
    }


def build_dataset() -> list[dict[str, Any]]:
    categories = [
        "single_failure", "multi_simultaneous", "cascading_failure", "failed_fallback",
        "healthy_control", "recovered_control", "misleading_correlation",
        "missing_telemetry", "clock_skew", "deployment_regression",
    ]
    dataset: list[dict[str, Any]] = []
    # 20 dev, 16 validation, 30 held-out = 66 scenarios
    plan = [
        ("dev", 2, 100),
        ("validation", 1, 200),
        ("held_out", 3, 500),
    ]
    # Add extra validation scenarios to hit 16 validation & 20 dev & 30 held_out
    for split, repeats, base_seed in plan:
        for r in range(repeats):
            for idx, cat in enumerate(categories):
                seed = base_seed + r * 31 + idx
                dataset.append(_make_otel_scenario(f"{split}-{cat}-{r}", split, cat, seed))
    # Add 6 more validation items covering hard cases (multi, fallback, healthy, skew, recovered, cascade)
    for idx, cat in enumerate(["multi_simultaneous", "failed_fallback", "healthy_control", "clock_skew", "recovered_control", "cascading_failure"]):
        dataset.append(_make_otel_scenario(f"validation-extra-{idx}", "validation", cat, 300 + idx))
    return dataset


def evaluate_engine(name: str, algo, scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    latencies_ms: list[float] = []
    pos_top1 = 0
    pos_top3 = 0
    pos_rr: list[float] = []
    pos_count = 0
    neg_count = 0
    false_positives = 0
    abstentions = 0
    tp = fp = fn = tn = 0
    evidence_correct = 0

    for sc in scenarios:
        spans = sc["spans"]
        by_id = {s["span_id"]: s["service"] for s in spans}
        start = time.perf_counter_ns()
        res = algo(spans)
        latencies_ms.append((time.perf_counter_ns() - start) / 1e6)
        predicted = [by_id.get(item["span_id"], item.get("service")) for item in res]
        expected = sc["expected"]

        if expected:
            pos_count += 1
            rank_hit = next((idx + 1 for idx, svc in enumerate(predicted) if svc in expected), None)
            if rank_hit == 1:
                pos_top1 += 1
                tp += 1
            else:
                fn += 1
            if rank_hit is not None and rank_hit <= 3:
                pos_top3 += 1
            pos_rr.append(1.0 / rank_hit if rank_hit else 0.0)
            if res:
                top = res[0]
                ev_items = (
                    list(top.get("evidence", []))
                    + list(top.get("support", []))
                    + [f"{c.get('rule', '')} {c.get('title', '')}" for c in top.get("checks", [])]
                )
                ev_text = " ".join(str(x) for x in ev_items).lower()
                if any(tok in ev_text for tok in ("exception", "http", "database", "exclusive time", "failed", "retry", "timeout", "origin", "fallback", "status", "caller", "ancestor")):
                    evidence_correct += 1
        else:
            neg_count += 1
            if not res:
                abstentions += 1
                tn += 1
            else:
                false_positives += 1
                fp += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "engine": name,
        "scenarios": len(scenarios),
        "positive": pos_count,
        "negative": neg_count,
        "top1_accuracy": round(pos_top1 / pos_count, 4) if pos_count else 0.0,
        "top3_accuracy": round(pos_top3 / pos_count, 4) if pos_count else 0.0,
        "mrr": round(statistics.mean(pos_rr), 4) if pos_rr else 0.0,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_positive_rate": round(false_positives / neg_count, 4) if neg_count else 0.0,
        "abstention_rate": round(abstentions / neg_count, 4) if neg_count else 0.0,
        "evidence_correctness": round(evidence_correct / pos_count, 4) if pos_count else 0.0,
        "latency_p50_ms": round(_pct(latencies_ms, 0.50), 4),
        "latency_p95_ms": round(_pct(latencies_ms, 0.95), 4),
        "latency_p99_ms": round(_pct(latencies_ms, 0.99), 4),
    }


def evaluate_patches() -> dict[str, Any]:
    sys.path.insert(0, str(ROOT / "apps" / "api"))
    import repair
    """Run real AST patch generation + real isolated Docker verification where image exists."""
    cases = [
        (
            "missing_timeout",
            "client.py",
            'import requests\nrequests.get("http://127.0.0.1:9")\n',
            2,
        ),
        (
            "resource_cleanup",
            "reader.py",
            'def load():\n    f = open("/etc/hosts")\n    return f.read()\n',
            2,
        ),
        (
            "db_release",
            "db.py",
            'import sqlite3\ndef run():\n    conn = sqlite3.connect(":memory:")\n    rows = conn.execute("select 1").fetchall()\n    return rows\n',
            3,
        ),
        (
            "retry_cap",
            "retry.py",
            "from urllib3.util.retry import Retry\nr = Retry(total=10)\n",
            2,
        ),
    ]
    applicable = 0
    syntax_valid = 0
    for _, path, src, line in cases:
        res = repair.propose(src, path, line, 5)
        if res:
            applicable += 1
            if res.get("syntax_valid"):
                syntax_valid += 1

    # Also test end-to-end Docker verification if tf-verifier:test image is available
    docker_verified = 0
    docker_attempted = 0
    bad_rejected = 0
    img_inspect = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "tf-verifier:test"],
        capture_output=True, text=True,
    )
    if img_inspect.returncode == 0 and img_inspect.stdout.strip().startswith("sha256:"):
        sys.path.insert(0, str(ROOT / "scripts"))
        import verify_candidate
        image_id = img_inspect.stdout.strip()

        def run_git_fixture(target_name: str, source_code: str, line_no: int, repro_test: str, reg_test: str):
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                (repo / "tests").mkdir()
                (repo / target_name).write_text(source_code, encoding="utf-8")
                (repo / "tests" / "test_reproduction.py").write_text(repro_test, encoding="utf-8")
                (repo / "tests" / "test_regression.py").write_text(reg_test, encoding="utf-8")
                subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
                subprocess.run(["git", "config", "user.email", "ci@example.invalid"], cwd=repo, check=True)
                subprocess.run(["git", "config", "user.name", "Eval"], cwd=repo, check=True)
                subprocess.run(["git", "add", "."], cwd=repo, check=True)
                subprocess.run(["git", "commit", "-q", "-m", "fixture"], cwd=repo, check=True)
                rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
                cand = repair.propose(source_code, target_name, line_no, 5)
                assert cand is not None
                good = verify_candidate.verify_in_docker(rev, cand, image_id, repo_dir=str(repo))
                bad_cand = {**cand, "proposed": "    pass\n"}
                bad = verify_candidate.verify_in_docker(rev, bad_cand, image_id, repo_dir=str(repo))
                return good, bad

        fixtures = [
            (
                "file_mod.py",
                'def read_cfg(path="/etc/hosts"):\n    f = open(path)\n    return f.read()\n',
                2,
                "import gc, warnings, file_mod\n"
                "def test_closes_on_exception(tmp_path):\n"
                "    p = tmp_path / 'bad.txt'\n    p.write_bytes(b'\\\\xff\\\\xfe')\n"
                "    with warnings.catch_warnings(record=True) as caught:\n"
                "        warnings.simplefilter('always', ResourceWarning)\n"
                "        try:\n            file_mod.read_cfg(str(p))\n        except UnicodeDecodeError:\n            pass\n"
                "        gc.collect()\n"
                "    assert not any(issubclass(w.category, ResourceWarning) for w in caught)\n",
                "import file_mod\ndef test_reads():\n    assert len(file_mod.read_cfg('tests/test_regression.py')) > 0\n",
            ),
            (
                "db_mod.py",
                'import sqlite3\ndef fetch_one(q="SELECT 42"):\n    conn = sqlite3.connect(":memory:")\n    rows = conn.execute(q).fetchall()\n    return rows\n',
                3,
                "import db_mod, sqlite3\n"
                "def test_conn_exits(monkeypatch):\n"
                "    state = {'exited': False}\n"
                "    real_conn = sqlite3.connect(':memory:')\n"
                "    class Tracked:\n"
                "        def __enter__(self): return real_conn\n"
                "        def __exit__(self, *a): state['exited'] = True; real_conn.close()\n"
                "        def execute(self, *a, **k): return real_conn.execute(*a, **k)\n"
                "    monkeypatch.setattr(sqlite3, 'connect', lambda *a, **k: Tracked())\n"
                "    assert db_mod.fetch_one() == [(42,)]\n"
                "    assert state['exited'] is True\n",
                "import db_mod\ndef test_query():\n    assert db_mod.fetch_one() == [(42,)]\n",
            ),
            (
                "http_mod.py",
                'import requests\ndef call():\n    return requests.get("http://127.0.0.1:9")\n',
                3,
                "import sys, types\n"
                "req_mod = sys.modules.setdefault('requests', types.SimpleNamespace(get=lambda *a, **k: None))\n"
                "def test_runtime_timeout(monkeypatch):\n"
                "    import http_mod\n"
                "    seen = {}\n"
                "    def fake_get(url, **kw):\n        seen.update(kw)\n        if 'timeout' not in kw: raise TimeoutError('unbounded call')\n        return 'ok'\n"
                "    monkeypatch.setattr(http_mod.requests, 'get', fake_get)\n"
                "    assert http_mod.call() == 'ok'\n"
                "    assert seen['timeout'] == 5\n",
                "import sys, types\n"
                "sys.modules.setdefault('requests', types.SimpleNamespace(get=lambda *a, **k: 'ok'))\n"
                "import http_mod\ndef test_callable():\n    assert callable(http_mod.call)\n",
            ),
        ]
        for fname, src, ln, repro_code, reg_code in fixtures:
            docker_attempted += 1
            good_res, bad_res = run_git_fixture(fname, src, ln, repro_code, reg_code)
            if good_res.get("verification_level") == "behaviorally_verified":
                docker_verified += 1
            if bad_res.get("verification_level") == "verification_failed":
                bad_rejected += 1

    return {
        "patch_cases": len(cases),
        "applicable_patches": applicable,
        "patch_applicability_rate": round(applicable / len(cases), 4),
        "syntax_valid_rate": round(syntax_valid / max(1, applicable), 4),
        "docker_behaviorally_verified": docker_verified,
        "docker_attempted": docker_attempted,
        "verified_repair_success_rate": round(docker_verified / max(1, docker_attempted), 4) if docker_attempted else None,
        "bad_patch_rejected_rate": round(bad_rejected / max(1, docker_attempted), 4) if docker_attempted else None,
    }


def collect() -> None:
    dataset = build_dataset()
    for item in dataset:
        print(json.dumps(item))


def score(dataset: list[dict[str, Any]], ranking_only=False) -> None:
    sys.path.insert(0, str(ROOT / "apps" / "api"))
    import evidence
    import intelligence

    splits = {
        "dev": [s for s in dataset if s["split"] == "dev"],
        "validation": [s for s in dataset if s["split"] == "validation"],
        "held_out": [s for s in dataset if s["split"] == "held_out"],
    }
    engines = [
        ("original", lambda spans: intelligence.analyze_graph(spans)["candidate_ranking"]),
        ("trace_local_v1", evidence.rank_v1),
        ("enhanced", evidence.rank_enhanced),
    ]

    report: dict[str, Any] = {
        "total_scenarios": len(dataset),
        "split_counts": {k: len(v) for k, v in splits.items()},
        "results": {},
    }
    for split_name, scs in splits.items():
        report["results"][split_name] = [evaluate_engine(ename, algo, scs) for ename, algo in engines]

    held_spans = [s["spans"] for s in splits["held_out"]] * 10
    t0 = time.perf_counter()
    c0 = time.process_time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(evidence.rank_enhanced, held_spans))
    wall = time.perf_counter() - t0
    cpu = time.process_time() - c0
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mib = rss_kb / (1024 * 1024) if sys.platform == "darwin" else rss_kb / 1024

    report["throughput_and_resources"] = {
        "investigations_run": len(held_spans),
        "concurrent_workers": 8,
        "wall_seconds": round(wall, 4),
        "cpu_seconds": round(cpu, 4),
        "throughput_traces_per_sec": round(len(held_spans) / wall, 1) if wall > 0 else 0.0,
        "peak_rss_mib": round(rss_mib, 2),
    }
    report["patch_metrics"] = None if ranking_only else evaluate_patches()
    print(json.dumps(report, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true", help="Collect 66 OTLP scenarios to stdout JSONL")
    parser.add_argument("--score", action="store_true", help="Score JSONL scenarios from stdin")
    parser.add_argument("--ranking-only", action="store_true", help="Skip verification fixtures and Docker")
    args = parser.parse_args()
    if args.collect:
        collect()
    elif args.score:
        dataset = [json.loads(line) for line in sys.stdin if line.strip()]
        score(dataset, ranking_only=args.ranking_only)
    else:
        score(build_dataset(), ranking_only=args.ranking_only)


if __name__ == "__main__":
    main()
