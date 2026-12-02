# Local production-hardening results

TraceForge supports Standard ingestion through the OpenTelemetry Collector and
Lite ingestion directly into ClickHouse. PostgreSQL holds account, session,
and Intelligence metadata. The public Node.js and Python runtime packages
continue to use authenticated OTLP/HTTP protobuf.

## Performance measurements

The normalization benchmark ran 150 warm batches of 500 spans on the same
Mac and Python 3.11 environment. Each span contained an attribute and an event.
The paired CPU profile attributed 1.95 of 2.36 seconds to timestamp formatting
before the change. The replacement preserves nine fractional digits and the
existing ClickHouse timestamp representation.

| Normalization metric | Before | After | Change |
| --- | ---: | ---: | ---: |
| Median batch time | 71.722 ms | 9.330 ms | −87.0% |
| P95 batch time | 79.109 ms | 11.388 ms | −85.6% |
| P99 batch time | 89.942 ms | 13.448 ms | −85.0% |
| CPU time for 150 batches | 10.851 s | 1.366 s | −87.4% |

The disposable Lite ramp used 50-span batches, three seconds per rate, the
in-process HTTP interface, and a real loopback ClickHouse container. Each
successful response contributed its storage receipt count. After each run,
the verifier queried unique spans from the read view. All receipt totals
matched observed storage, including rounds that rejected some requests.

| Offered spans/s | Baseline acknowledged/s | Optimized repeat acknowledged/s | P95 before / repeat |
| ---: | ---: | ---: | ---: |
| 100 | 99.9 | 100.0 | 19.5 / 29.0 ms |
| 500 | 499.8 | 499.8 | 28.2 / 29.2 ms |
| 1,000 | 999.9 | 999.6 | 18.5 / 25.3 ms |
| 2,500 | 2,499.2 | 2,497.4 | 13.1 / 16.1 ms |
| 5,000 | 4,799.3 | 4,999.9 | 12.0 / 10.8 ms |

The baseline rejected 12 batches at 5,000 spans/s. The first optimized run
rejected three at 2,500 spans/s, while the repeat rejected none through 5,000.
This variability precludes a stable saturation threshold. An optimized 60-second
run at 500 spans/s stored all 30,000 spans, with P95 28.4 ms, P99 35.0 ms, and
3.71 seconds of test/API process CPU. ClickHouse runs in a separate process and
its CPU is outside that number. These initial comparison and endurance runs
used the original API dependency versions to isolate the code change.
On the final dependency set, the three-second ramp again stored every
offered span through 2,500 spans/s. At 5,000 it acknowledged 11,750 of 15,000
spans, with 65 rejected batches and P95/P99 of 58.5/234.9 ms. All 11,750
acknowledged spans were queryable. The test/API process peaked at 79.0 MiB RSS,
and used 1.02 CPU seconds during that stage. No 10,000 spans/s run was attempted
after saturation. The suite does not establish long-duration stability or
production capacity.

In a separate final disposable HTTPS integration, the Intelligence overview
took 105.38 ms. Its two feature extraction queries took 6.52 and 6.17 ms each,
reading 120 rows and 22,103 bytes per query. This fixture measures query cost
at small scale. It provides no comparable before/after evidence for a schema
or query change, so none was made.

## Security review

| Finding | Assessment | Remediation and verification |
| --- | --- | --- |
| Next.js dependency advisories | Registry reported critical and high advisories on the original frontend tree. | Pinned Next.js 15.5.29 and PostCSS 8.5.34. Production npm audit returned zero findings. |
| Starlette dependency advisories | Python audit reported seven unique advisory IDs in the resolved Starlette 0.46.2 dependency. Applicability differs across Starlette features. | Pinned FastAPI 0.165.0 and the patched Starlette 1.10.0. The resolved API requirements audit returned zero findings. |
| Standard ingest admission and upload time | Medium resource-exhaustion risk for authenticated uploads. Concurrent uploads lacked the Lite admission cap and read deadline. | Apply a four-request per-process limit and ten-second upload deadline. Both modes have an admission regression test. |
| Password-hash admission and cancellation | Medium resource-exhaustion risk. Waiting requests were unbounded at the hashing stage, and an abandoned request could release its slot while scrypt still ran. | Reject at capacity and hold admission until the worker completes. A cancellation regression exercises the slot lifetime. |

Gitleaks found no matches across 104 available commits with its default rules,
and the Node runtime's production npm audit reported zero findings. These
scans have coverage limits and cannot confirm whether an externally shared
credential was exposed. If a workspace DSN has been shared outside its
intended secret store, the owner should review and rotate the affected
credential through the supported operator procedure.

Authorization derives the workspace from the server-side session or
validated ingestion credential. The existing two-account regression covers
trace retrieval, trace analysis, cached analysis, and integration key isolation.
The password-hash cap is per process. Account connection churn, application
log retention, and long-duration concurrency need separate measurement.
There are no schema changes in this pass.

## Reproduce locally

With the API requirements, pytest, PyYAML, npm dependencies, and Docker installed:

```sh
python3 scripts/benchmark_normalization.py --profile
python3 scripts/evaluate_intelligence.py
python3 scripts/evaluate_detector_holdout.py
TRACEFORGE_TEST_CLICKHOUSE=1 python3 -m pytest -q tests
TRACEFORGE_TEST_CLICKHOUSE=1 TRACEFORGE_TEST_LOAD=1 python3 -m pytest -s -q tests/test_local_load.py
TRACEFORGE_TEST_CLICKHOUSE=1 TRACEFORGE_TEST_LOAD=1 TRACEFORGE_LOAD_SECONDS=60 TRACEFORGE_LOAD_RATES=500 python3 -m pytest -s -q tests/test_local_load.py
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
node --test tests/test_trace_timing.cjs
npm audit --prefix apps/web --omit=dev
npm audit --prefix runtimes/node --omit=dev
pip-audit -r apps/api/requirements.txt
gitleaks git --redact=100 --log-opts=--all .
```

To compare against a clean baseline, archive the baseline commit into a
separate directory, copy the benchmark and load fixture into their equivalent
paths, and reuse the same interpreter and dependency versions. Run one load
test at a time. The load fixture launches a fresh local database for each run
and never connects to a configured deployment.

Rebuild both API and frontend images to pick up dependency fixes. Retain the
existing runtime environment and credentials. Verify deployment health and
send an authorized test trace, then check the storage receipt and retrieve
the trace by ID. No package releases or database migrations are needed.
