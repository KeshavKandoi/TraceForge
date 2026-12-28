# Validation report

**Decision: development only.** No production databases, hosted environments, App installations, live provider keys or remote repositories were changed. All new code remains in the current working tree.

|Run|Observed outcome|Scope|
|---|---|---|
|Restored Python baseline|76 passed, 36 skipped|Pinned API stack on Python 3.12.|
|Expanded run after adding instrumentation, PostgreSQL, repository and repair tests|113 passed, 15 skipped|Included the optional SDK relay and an isolated database.|
|Nonstandard Next 15 plus Sentry dependency directory|114 passed, one failure and 15 skipped|Developer hook reported runtime initialization failure and exported no spans. Retain this as a compatibility issue in that fixture.|
|Final expanded Python suite|111 passed, 19 skipped, two deprecation warnings in 77.66 seconds|API, local SDK, regular Next.js web modules, signal histogram summaries, mock advice, signed events, disposable PostgreSQL and embedded ClickHouse.|
|CI-pinned Next 16 dependency directory|13 passed in 111.37 seconds|Independent Next instrumentation run. Includes four Sentry tests omitted from regular modules. Overlaps other results.|
|Node root tests|12 passed, zero failures|Includes JavaScript and TypeScript candidate checks.|
|Playwright|2 passed, zero failures|Existing account and responsive workspace suites using local services.|
|Web checks|TypeScript, selected ESLint rules and production build passed|No repository lint script. Six pages generated. Private repository access was mocked.|
|Storage and instrumentation|Local round trips passed|See [storage boundaries](TEST_REPORT.md). Standard collector transport was simulated. No hosted ClickHouse acceptance.|
|Diff hygiene|Passed|git diff --check and local link inspection.|

The 19 skips in the full run include 4 Sentry cases run successfully in the CI fixture, 1 opt-in legacy database case, 1 opt-in load test and 13 Docker-related cases. The two warnings concern framework telemetry and the Starlette HTTP test client. The extra fixture does not resolve the unsupported dependency combination. Actual provider, signed live installation, browser-based external consent, untrusted patch execution and hosted telemetry throughput remain untested.

## Artifacts

- [Commands and limitations](TEST_REPORT.md)
- [Measurement tables](BENCHMARKS.md), [current evidence runs](evidence-current.jsonl), [previous ranking timings](evidence.jsonl), [synthetic rankings](ranking.jsonl), [OTLP normalization timings](signals.jsonl)
- [Implementation checklist](IMPLEMENTATION_STATUS.md) and [development migration instructions](DEPLOYMENT.md)
- [Security boundaries](SECURITY.md) and [change inventory](CHANGED_FILES.md)

## Next acceptance gate

Start a disposable container runtime, apply the schema and least-privilege grants to both modes and run the CI service suite with a controlled workload. Exercise a reviewed candidate on a trusted fixture under the documented limits, compare original and changed behavior, and check trace/log navigation in a browser using the new storage. The remaining checklist requires additional implementation even after these integration checks pass.

The [instrumented fault run](BENCHMARKS.md#controlled-checkout-workload) includes an observed mixed-failure regression. Raw observations and their replay script remain available for the next comparison.
