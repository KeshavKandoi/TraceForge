# Reproduction and measurements

## Bounded queue and cache measurement

The [updated mock exercise](validation/tinybird-bounded.json) sent 32 unique log markers and 32 identical reads across four waves of eight concurrent operations. It checked that each log arrived exactly once. The transport observed four writes and one read, with 28 merged writes, seven concurrent read joins and 24 cache hits. CPU time was 0.0143 s and throughput 95.13 operations/s. P50, P95 and P99 were 11.89, 164.57 and 165.09 ms. The simulated provider waits 10 ms per call. Replay suppression and throttling have separate contract tests. These results supersede earlier repeated-payload runs for capacity planning.

## Resumed local measurements

[Ranking report](validation/rca-ranking.json) uses 66 controlled scenarios with 20 development, 16 validation and 30 held-out cases. The held-out split has 24 failures and six controls. The positive cases share scenario families. These are in-process ranking times.

|Engine|Top 1|Top 3|MRR|Precision|Recall|F1|False positives|p95 ms|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|Original graph (default)|83.33%|100%|0.9167|76.92%|83.33%|0.8000|6/6|0.029|
|Trace-local v1|75%|100%|0.875|100%|75%|0.8571|0/6|0.0144|
|Enhanced|100%|100%|1|100%|100%|1|0/6|0.1923|

The graph returned a candidate on every healthy control. The concurrent scorer exercise recorded 300 evaluations at eight workers, 8,828 evaluations/s, 0.0342 CPU seconds and 28.7 MiB peak RSS. See the report for per-engine p50 and p99.

[Mock Tinybird transport](validation/tinybird-local.json) used eight concurrent callers and 10 ms simulated responses. Four writes and one read served 64 operations at 95.92 operations/s. P50/P95/P99 measured 11.74/163.67/164.93 ms with 0.0083 CPU seconds. Reproduce with `python scripts/benchmark_tinybird.py`. The burst shares a workspace and cache key. Live consumption and regional latency remain unknown.

[Local constrained container](validation/local-resource-run.json) used 0.1 CPU and 512 MiB. The small knowledge endpoint burst reached 45.74 requests/s and p99 399.273 ms with 0.115 CPU seconds and peak 97,828,864 bytes. This covers startup, rejection and knowledge lookups. Render cold starts, sustained ingestion, account workloads and remote query memory remain unmeasured.

Use Python 3.12 in the repository root. The raw files preserve individual observations including slow samples.

```sh
python -m scripts.benchmark_evidence
python -m scripts.evaluate_ranking
python scripts/benchmark_signals.py
```

## Trace-local work

The [previous trace sample](evidence.jsonl) and [current rerun](evidence-current.jsonl) each contain 100 calls per failed chain size. The second sample was collected while other local validation was running. Memory is process-wide high-water RSS on macOS. Percentiles use nearest rank. Timing covers ranking only.

|Spans|Previous P95 ms|Current P50 ms|Current P95 ms|Current P99 ms|Current peak RSS bytes|
|---:|---:|---:|---:|---:|---:|
|100|0.547|0.520|1.421|2.904|19,152,896|
|1,000|6.008|7.101|12.509|17.544|20,430,848|
|5,000|30.448|30.951|42.435|72.119|26,181,632|

Tail latency increased across all three sizes. The uncontrolled load and changed code prevent attributing that increase to any particular feature. Concurrent API capacity has no measured guarantee.

## Ranking comparison

The [raw comparison](ranking.jsonl) uses identical, hand-authored spans with five labeled failures and two negative cases. Ranking latency includes Python graph analysis for the existing engine and ranking alone for the trace-local method. Only the existing graph sees the full structural analysis task. Retain the existing graph in Intelligence for its broader analysis.

|Method|Top 1|Top 3|MRR|Abstentions on negatives|
|---|---:|---:|---:|---:|
|Existing|4/5|5/5|0.90|0/2|
|Trace local|5/5|5/5|1.00|2/2|

Selection of these tuning cases and the small denominator make a general accuracy estimate inappropriate. No PageRank, CUSUM, knowledge retrieval, static, history or provider advantage was established. The existing ranking can legitimately nominate a latency candidate in a successful trace, which affects the abstention comparison.

## Signal processing

[Raw measurements](signals.jsonl) include 100 normalizations per batch size, payload sizes, CPU seconds and running peak RSS. The loop measures parsing, filtering, hashing and JSON serialization. The SDK smoke and this generator are separate exercises. Rows per second measure total input points divided by normalization wall time. No network, database writes or retries are included.

|Signal|Batch|P50 ms|P95 ms|P99 ms|Points/s|CPU seconds per 100 batches|
|---|---:|---:|---:|---:|---:|---:|
|Log|1|0.0142|0.0209|0.1007|55,396|0.0018|
|Log|100|0.8835|1.0253|1.2493|109,736|0.0903|
|Log|1,000|8.8308|9.6057|10.1097|112,133|0.8843|
|Gauge|1|0.0131|0.0136|0.0191|74,588|0.0014|
|Gauge|100|0.6535|0.7538|0.7931|149,288|0.0669|
|Gauge|1,000|6.6419|6.9305|7.0970|150,044|0.6634|

Local high-water RSS reached 58,425,344 bytes for this process. The API, model training and database are excluded. No deployment-specific memory limit was measured. A hosted assessment requires a disposable stack with the same limits, workload and service versions. Measure database overhead, concurrent readers, end-to-end ingestion and repair outcomes there.

## Controlled checkout workload

Run the SDK probe and the analyzers in their separate environments.

```sh
/path/to/sdk/bin/python -m scripts.fault_comparison > /tmp/tf-controlled.jsonl
python -m scripts.fault_comparison --score < /tmp/tf-controlled.jsonl
```

The [recorded SDK spans](fault-spans.jsonl) came from a local exercise with SQLite, a real future wait deadline, controlled permission and connection exceptions, retries, a recovered error and a healthy request. The mixed case handled a failed fallback before a policy failure propagated. Services are named operations within one instrumented Python process. Each scenario was executed once. The [ranking file](fault-comparison.jsonl) measures 100 repeat analyses per observation. Latency quantiles include ranking only and use nearest rank. The instrumentation library supplies start times and status codes. Neither algorithm was modified after observing this experiment.

|Algorithm|Top 1|Top 3|MRR|Precision|Recall|F1|Negative abstentions|P50/P95/P99 µs|
|---|---:|---:|---:|---:|---:|---:|---:|---|
|existing|1.0|1.0|1.0|0.714|1.0|0.833|0/2|16.46 / 27.83 / 34.5|
|trace-local|0.8|1.0|0.9|0.8|0.8|0.8|2/2|9.12 / 15.46 / 15.62|

Primary service labels were assigned by the fault injector. Repeated attempts on one service collapse into one predicted label. Top-k and MRR cover five positives. Precision counts a wrong top choice as a false positive and recall counts the missed primary as a false negative. Any candidate on either healthy or recovered-only input counts as a false alarm under this particular protocol. The existing graph produced a result in both controls. Trace-local analysis abstained on both, but favored the earlier failed fallback on the mixed case. That regression rules out automatically replacing the existing graph on this evidence. Distinct application stacks and blind held-out incidents are still needed. These results are unsuitable for calibration or production accuracy claims.
