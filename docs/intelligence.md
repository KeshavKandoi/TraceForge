# TraceForge Intelligence

Intelligence runs on demand in the FastAPI process. It reads retained spans
with the authenticated workspace's ClickHouse filter, runs CPU analysis in
worker threads, and stores incident state and model metadata in PostgreSQL.
Ingestion does not call the intelligence subsystem. No inference API, model
download, API key, or GPU is used.

## Run locally

Use an account-enabled TraceForge instance backed by PostgreSQL and ClickHouse.
Prefer disposable databases while evaluating the feature. Install the API
requirements, start the existing frontend and backend, then sign in and open
**Intelligence**. In **Trace Explorer**, open a trace and select **Analyze trace**.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r apps/api/requirements.txt pytest==8.4.0 PyYAML==6.0.2
python scripts/evaluate_intelligence.py
TRACEFORGE_TEST_CLICKHOUSE=1 python -m pytest -q tests
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

Set `TRACEFORGE_INTELLIGENCE=0` on the API to disable its analysis routes.
Account-enabled API instances enable them by default. PostgreSQL lazily creates
the incident and model metadata tables using the existing account database role.

## Detection and analysis

- ClickHouse extracts up to 1,200 historical trace summaries and 300 recent
  summaries. The analysis window is 15 minutes to 24 hours and the historical
  window is 1–14 days. Results describe retained data, including when the
  sample reaches its cap.
- Baselines use rolling-window medians, MAD, robust variance, historical
  quantiles, and a winsorized EWMA. Current traces are excluded from training.
  Operation comparisons use the root service and stable operation identity and
  require 40 comparable traces. HTTP identity uses the method, normalized route
  or meaningful framework handler, direction and known destination. Database
  identity uses the recorded database system and verb. Named jobs and explicit
  operations use their recorded names. Intelligence uses the same read-time
  labels as Trace Explorer. Generic legacy HTTP spans without enough evidence
  still contribute to workspace totals and model features. They have no
  operation-level baseline or clustering signature. Historical estimates can still be biased by sampling
  or past incidents.
- Isolation Forest uses 48 trees, a fixed seed, logarithmic numeric features,
  and up to 256 samples per tree. Negative decision scores indicate unusual
  patterns. They are not probabilities. Duration, complexity, error counts,
  and recorded database and outbound HTTP timings contribute to the model.
  Zero timings indicate that no matching span was observed in the sample.
  Feature selection can be narrowed using `TRACEFORGE_INTELLIGENCE_FEATURES`
  on the API. Supported names are `duration_ms,spans,services,errors,database_ms,external_ms`.
  The engine uses a conservative robust latency threshold when comparable
  history supports it. Three consecutive elevated five-minute buckets with
  sufficient samples are required for a sustained change in latency, observed
  database or outbound HTTP span duration, or failed-trace proportion.
  The capped sample cannot establish a throughput regression.
- The trace graph uses recorded parent IDs, detects missing parents and
  cycles, clips child intervals to the parent envelope for exclusive-time
  calculations, and uses weighted interval scheduling on timed siblings.
  This highlights a compatible sequence of recorded work without treating
  recorded parent links as proof of blocking. Available in-trace span links
  appear as recorded links and are excluded from timing and propagation calculations.
- Failed leaves along contiguous recorded failed paths are origin candidates.
  Ranking adds up to 35 points for selected exclusive time relative to the
  largest exclusive span, 35 for recorded origin, 15 for up to two failed
  ancestors, and 15 for a comparable root's historical latency deviation.
  Multiple roots, partial traces and out-of-envelope timestamps are shown as
  limitations. Timing and error evidence can disagree. A single span provides
  no distributed causal evidence.
- DBSCAN groups candidates within matching root service, operation, and error
  presence, using log duration, span count, and time proximity. Noise stays
  unclustered. PostgreSQL reconciles the latest incident records by matching
  signature plus trace overlap or a bounded time gap. Identical reconciled
  payloads skip the write. Existing incidents keep their IDs and states. A
  new, more specific signature can begin a separate incident when legacy
  records cannot establish the same identity. Resolved cases are retained
  and never closed merely because telemetry stops. Similarity uses
  shared service, operation, and error pattern.
- The sampling estimate keeps observed failed and anomalous traces and uses
  a 10% normal-track tail ratio when at least 40 normal traces were observed.
  Its volume estimate applies only to the retained sample. It never modifies
  a policy and cannot recover traces already discarded.

## Lifecycle and API

The API admits two running analyses per process. Trace investigations
retain a one-per-workspace limit. Up to eight overview requests can be queued
or running per process after identical requests have been combined. Trace
investigations allow up to six seconds to retrieve recorded spans and build
their graph. History lookup has a separate bounded budget. A cold trace
investigation returns the graph and any available historical baseline while
the model fits in the background. Incident
lookup runs concurrently with a 1.5-second budget.
The outer ten-second deadline remains in effect. Responses include
`partial_reasons` when an optional stage cannot finish. A failed or missing
graph returns an error. Model scoring derives its features from the recorded spans already retrieved.
CPU workers retain their slots until they finish,
including after a client or enrichment stage times out.

Intelligence initializes its PostgreSQL tables lazily and once per API
process. Failed initialization can retry. Read-only incident lookups skip
the reconciliation lock. The API still opens short-lived PostgreSQL
connections through the existing Neon configuration, so deployments keep
their current connection settings. Reassess a bounded application pool if
the connection-stage measurements dominate after deployment.

Uvicorn logs `intelligence_stage` records with an opaque run ID, stage,
outcome and elapsed milliseconds. Correlate trace retrieval, history
retrieval, model fit and scoring, graph work, PostgreSQL checkout,
initialization, and incident lookup by run ID. The fit logs also distinguish
worker scheduling, scikit-learn import, feature extraction, and estimator
fitting. These records omit workspace
and trace IDs, SQL, and credentials.

The combined model and history cache holds eight entries for five minutes.
Training for the same workspace, cutoff bucket, history window and feature
set shares one task. Up to two foreground fits can use the shared CPU budget.
Trace investigations start at most one background fit at a time. A successful
worker publishes its model independently of the request that started it.
During refresh, an expired model for the exact same key can still score
traces for up to five additional minutes. The trace view checks for enrichment
with backoff for up to eight attempts or 60 seconds and cancels on navigation.
The cutoff is rounded down to the existing bucket, so the trace being
evaluated stays outside the training window.
The completed overview cache holds up to eight results for 45 seconds, keyed
by authorized workspace, analysis window, historical range and selected model
features. Identical uncached requests or refreshes share one bounded run.
Current extraction overlaps historical extraction and training. Refresh analysis
bypasses the completed result cache and can reuse an eligible historical model.
Changing an incident's state invalidates that workspace's cached overviews.
Recent investigations are populated at response time. Responses specify
`generated_at` and whether the result was computed, shared or cached. The
browser cancels superseded requests and labels the previous results by window
and completion time. A running shared analysis can finish for other waiters.

A restart refits from ClickHouse on the next request using the deterministic
training procedure. PostgreSQL keeps the latest training metadata and limited
incident records. No pickle, joblib, or model files are deserialized.
Worker limits and caches are per process. The default deployment uses one
API process. Continuous scanning, fleet-wide training locks and alerting are
outside this on-demand implementation.

Routes are under `/api/v1/intelligence` and require a valid workspace session.

| Method | Path | Result |
| --- | --- | --- |
| GET | `/overview?minutes=60&days=7&refresh=false` | Bounded sample, model readiness, anomaly activity, and incidents |
| GET | `/anomalies?minutes=60&limit=25&offset=0` | Paginated findings in the bounded sample |
| GET | `/models/status` | Most recent stored metadata and local cache status |
| GET | `/services/{service_name}/baseline?days=7` | Historical root-service summary |
| POST | `/traces/{trace_id}/analyze` | Timing, ranked candidates, and deterministic report |
| GET | `/traces/{trace_id}/analysis` | Recent cached result |
| GET | `/incidents` and `/incidents/{id}` | Latest incidents, detail, and similar cases |
| POST | `/incidents/{id}/state` | Set `state` to open, acknowledged, or resolved |
| GET | `/sampling/recommendations` | Illustrative tail sampling estimate |

Queries use server-side workspace scope and parameterized SQL. ClickHouse read
limits remain in effect. Graph analysis returns at most 1,000 spans. Raw
attributes, bodies, credentials and exception messages are excluded from
analysis outputs. Service and operation labels are screened for common
sensitive patterns. Choose sanitized span names at instrumentation time,
since label screening cannot identify arbitrary personal information.

## Local performance and responsive audit

The original overview always rebuilt the result. An existing historical
model saved fitting time, but current extraction, inference, clustering and
PostgreSQL reconciliation still ran on repeat visits. The current query also
waited for historical extraction and training. Intelligence consumed raw
`SpanName`, which combined unrelated routes that shared a generic HTTP name.

The audit seeded 90,000 synthetic spans across three workspaces in disposable
ClickHouse 25.3.6 and PostgreSQL 17. The same Lite read view, trace sample
limits and database host were used for both versions. Timings are local ASGI
request times with real storage. Each cell reports p50 / p95 / maximum in
milliseconds. Percentiles use nearest rank for p95. Seven runs were used for
the repeat, refresh and switch measurements. Three requests were used per
uncached window. The first request is one fresh Python process per version.

| Scenario | Before | After |
| --- | ---: | ---: |
| First load, Last hour | 1,086 / 1,086 / 1,086 | 1,357 / 1,357 / 1,357 |
| Repeat Last hour with warm model | 37 / 40 / 40 | 0.5 / 1.3 / 1.3 |
| Force refresh Last hour with warm model | 35 / 40 / 40 | 375 / 504 / 504 |
| Uncached Last 30 minutes | 117 / 122 / 122 | 435 / 441 / 441 |
| Uncached Last 6 hours | 117 / 129 / 129 | 498 / 519 / 519 |
| Uncached Last 24 hours | 114 / 159 / 159 | 454 / 472 / 472 |
| Switch windows and request fresh results | 45 / 118 / 118 | 325 / 444 / 444 |
| Two distinct workspaces, uncached Last hour | 172 successful, one HTTP 429 | 521 / 523 / 523 |
| Two identical Last 6 hours refreshes | 42 successful, one HTTP 429 | 314 / 314 / 314, one computation |

The stage profile below reports medians from local real-storage runs.
The old implementation required a benchmark wrapper for API serialization,
clustering, persistence and inference because it had no overview stage logs.

| Stage | Before (ms) | After (ms) |
| --- | ---: | ---: |
| New ClickHouse TCP connection in Docker | about 1 | 0.9–1.3 |
| Historical extraction | 47 | 375 |
| Current extraction | about 18 | 324 |
| In-process model cache lookup | <0.1 | <0.1 |
| Model fit, warm library / first import and fit | 33 / 1,147 | 32 / 827 |
| Model inference | 1.8 | 2.2 |
| Thresholds and regression detection | about 2.7, inferred from whole evaluation minus inference | 1.7 |
| DBSCAN grouping and clustering, warm | 0.7 | 1.8 |
| PostgreSQL connection | 10.0 | 10.7 |
| Incident read, reconciliation and persistence | 14.9 | 14.8 |
| API validation/serialization | 0.1 | 0.2 |
| Browser DOM update after response, fixture | 1.5 | 1 |

ClickHouse applies the workspace and bounded timestamp predicates before the
rollup, sorts on a numeric start time, and resolves labels after selecting one
representative span per trace. GitHub names use the same exact operation
lookup as Trace Explorer. The representative query read 32,768 rows and
4,505,668 bytes in both versions. The naming work adds real expense to uncached
queries, even with independent extractions running in parallel. It buys
separate route baselines and human-readable operations from the metadata
already stored. Local uncached requests stayed under the 3–5 second target.
The cache benefit is measured independently of that extra work.

Five read-only requests to the configured public Render readiness endpoint
took 197–419 ms, with p50 264 ms. They did not reproduce the reported
30–40 second wait or establish that the worker had been idle. A verified
hosted spin-up and an authenticated hosted Intelligence timing remain
unmeasured. Render Free services can spin down on idle, and wake-up latency
is separate from the FastAPI process, model and database timings above.
A separate idle-state check returned the application's 404 for
`/robots.txt`, without the idle-service response documented by Render.
[Render Free service behavior](https://render.com/docs/free#spinning-down-on-idle)

Chromium checked 11 routes or views across 320, 390, 768, 1024, 1280, 1440
and 1920 px and at actual browser zoom of 100%, 125%, 150% and 200%. Trace
Detail checks included the Waterfall and keyboard-opened Span Inspector.
The old narrow Waterfall overflowed by 53 px. The final matrix had no
page-level overflow. The Intelligence label now has an 8 px vertical gap
above its select. The page renders placeholders immediately, preserves
completed data through refresh and window changes, and gives retry controls
on errors. The frontend test observed the analysis structure in
30 / 46 / 46 ms (p50 / p95 / max, seven local fixture navigations). It uses
a 350 ms simulated upstream delay to exercise loading states. Detected
anomalies and sustained regressions show unavailable when their data or
history is insufficient.

Re-run the browser audit after a local production web build with
`node tests/browser/responsive.cjs`. It saves screenshots and the
per-viewport timing report to `/tmp/traceforge-responsive` by default.
The real ClickHouse test verifies route labels, the external GitHub label
and workspace isolation. Statistical regressions cover route isolation,
generic legacy operations, unchanged thresholds and historical cutoffs.
The existing chronological detector holdout produced the same metrics
below. The final CI-pinned database and SDK-artifact suite reported 92
passed and 14 opt-in cases skipped. The separate Lite load test, 11 Node
unit tests, web production build, typecheck, auth browser test and
responsive browser matrix passed. Parallel optional Next.js suites each
hit one intermittent development instrumentation-hook failure. Both
failed cases passed when rerun in isolation against the original and
updated workspaces. Four Next.js 15 Sentry cases skipped because that
dependency set did not include Sentry. The Next.js 16 matrix covered Sentry.
This change needs no SDK, environment, database migration or new deployment
service.

## Synthetic evaluation

A chronological test trained on 1,000 synthetic traces and evaluated on 200
later traces with injected database latency, outbound timeouts, and retry
patterns. One local run measured:

| Measurement | Result |
| --- | ---: |
| Isolation Forest precision / recall / F1 | 0.750 / 0.400 / 0.522 |
| Isolation Forest false positive rate / average precision | 0.080 / 0.687 |
| Simple duration rule precision / recall / F1 | 1.000 / 0.667 / 0.800 |
| Graph Recall@1 / Recall@3 / MRR on injected graph fixtures | 1.000 / 1.000 / 1.000 |
| DBSCAN groups produced | 2 |
| Training / scoring and clustering | 578 ms / 92 ms |
| Total CPU / peak process RSS | 707 ms / 130 MiB |
| Peak traced Python allocations | 10.3 MiB |

The duration rule performed better on this particular synthetic mix. Graph
metrics reflect deliberately identifiable injected branches. These numbers
provide neither a production accuracy claim nor a hosted resource sizing
guarantee.

In one separate disposable ClickHouse and PostgreSQL integration run, an
overview request trained on 45 retained historical fixture traces and returned
in 109.98 ms over local HTTPS. The two ClickHouse extraction queries each read
60 rows and 10,616 bytes, taking 4.85 ms and 4.74 ms respectively. This small
fixture does not measure production-volume query cost. Deployment correlation,
clustering accuracy against human labels, and real-world accuracy were not
benchmarked.

### Multi-operation holdout

Run `python3 scripts/evaluate_detector_holdout.py` to compare the detectors
across three independent seeds. Each run uses 1,000 chronological training,
300 validation, and 600 final holdout traces. Healthy operations vary by
latency distribution, topology, and frequency. Faults include database and
external latency, server errors, retries, and partial traces. The validation
split chooses the duration and calibrated Isolation Forest thresholds.

| Method | Precision | Recall | F1 | False-positive rate |
| --- | ---: | ---: | ---: | ---: |
| Duration threshold | 0.370 | 0.396 | 0.329 | 0.237 |
| Historical threshold | 1.000 | 0.390 | 0.560 | 0.000 |
| Isolation Forest default | 0.734 | 0.642 | 0.684 | 0.055 |
| Isolation Forest calibrated | 0.676 | 0.690 | 0.675 | 0.083 |
| Calibrated forest, historical threshold, and recorded failures | 0.746 | 0.991 | 0.848 | 0.083 |

Calibration increased false positives and lowered mean standalone F1, so
the production model and threshold were retained. The hybrid result measures
this particular synthetic fault mix. It includes deterministic recorded
errors and is reported separately from standalone model performance. The
older benchmark uses a different workload and remains a separate reference.
