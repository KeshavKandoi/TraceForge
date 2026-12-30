# Local fault injection and mixed traffic

The engine source hashes were frozen before generating 112 local cases. Seven mechanisms each have eight timing and ordering variants, paired with successful controls containing handled errors. The triggers exercise cascades, lost updates, retained allocations, SQLite contention, pool exhaustion, revision changes and concurrent origins. These are seven synthetic families. A function swap models deployment and bounded retention models a leak. Independent production labels remain outstanding.

| Engine | Recall@1 | Recall@3 | MRR | F1 | Control FP rate | Correct control abstention |
|---|---:|---:|---:|---:|---:|---:|
| graph | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 1.000 |
| local | 1.000 | 1.000 | 1.000 | 0.667 | 1.000 | 0.000 |
| enhanced | 1.000 | 1.000 | 1.000 | 0.667 | 1.000 | 0.000 |
| temporal | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 1.000 |
| primary | 0.857 | 0.857 | 0.857 | 0.923 | 0.000 | 1.000 |

Recall credits any expected service. F1 uses first-choice precision and recall. Enhanced recovered 87.5% of all origins at three. The other ranked lists recovered all origins. Primary is the temporal single-cause decision. It withheld all eight ambiguous decisions. Run scripts/score_injections.py against the saved corpus to check the freeze. [Per-case results](validation/independent-ranking.json)

Keep graph as default. The revised graph requires failure propagation and separates timing anomalies. Temporal retains competing origins in the shortlist. The [prior baseline](validation/prior-injection-baseline.json) also scored perfectly on these new controls. The split demonstrates no gain over that baseline. On the previously seen SDK set, historical graph Recall@1 fell from 83.3% to 58.3% and control false alarms fell from 6/6 to 0/6. Historical temporal single-choice recall rose from 37.5% to 58.3%. All four replay outputs have identical aggregate scores. Audit the replay adapters and obtain independently labeled partial traces before promotion. [Historical run](validation/temporal-overlay.json) · [Development replay](validation/development-ranking-replay.json)

## Eight paced clients

ASGI HTTP requests include OTLP writes, investigations and rotating dashboard views. Tinybird uses simulated HTTP with embedded SQL and injected delay. ClickHouse runs locally in Docker. API process memory excludes the separate database. RSS high-water samples cannot establish long-term stability.

### [clickhouse-sustained](validation/clickhouse-sustained.json)

1351 requests in 61.21s at 22.07/s. Process CPU 8.79s. Warm / final / peak RSS in MiB 72.9 / 72.9 / 72.9.

| Operation | Count | p50 ms | p95 | p99 | p99.5 |
|---|---:|---:|---:|---:|---:|
| logs | 220 | 12.409 | 30.696 | 64.524 | 116.752 |
| traces | 432 | 13.103 | 33.621 | 76.817 | 104.5 |
| metrics | 221 | 12.195 | 34.833 | 81.79 | 82.616 |
| investigation | 238 | 111.681 | 230.764 | 358.766 | 391.026 |
| dashboard | 240 | 105.919 | 353.106 | 595.934 | 606.503 |

### [tinybird-sustained](validation/tinybird-sustained.json)

1604 requests in 90.58s at 17.71/s. Process CPU 11.60s. Warm / final / peak RSS in MiB 228.6 / 228.6 / 228.6.

| Operation | Count | p50 ms | p95 | p99 | p99.5 |
|---|---:|---:|---:|---:|---:|
| investigation | 460 | 4.14 | 13.239 | 72.821 | 91.151 |
| dashboard | 456 | 4.62 | 68.078 | 150.343 | 246.218 |
| logs | 173 | 278.21 | 300.144 | 473.065 | 990.388 |
| metrics | 173 | 275.549 | 295.99 | 576.509 | 932.87 |
| traces | 342 | 277.114 | 293.874 | 551.87 | 964.514 |

Both runs returned HTTP 200 throughout. The Tinybird simulation consumed 437 attempts (345 writes and 92 reads). At this pace a 900-attempt daily allowance lasts about three minutes. Sustained traffic requires lower sampling or upstream aggregation. Remote delivery, Render memory headroom and multi-hour recovery remain unmeasured.
