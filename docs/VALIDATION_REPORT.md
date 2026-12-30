# Validation report

## Local completion pass

The final broad Python run used disposable PostgreSQL. It recorded **122 passed, 37 skipped, two deselected and two deprecation warnings**. The exclusions create a repository and local commits. Separate local Docker storage and SDK checks passed 2/2 including standard and Lite ClickHouse. A targeted authenticated simulation executed the complete six-record Tinybird probe against embedded SQL with HTTP intercepted. It passed. The query uses form-encoded SQL. No real provider tokens or cloud sessions were used.

The subsequent PostgreSQL replay and operator checks passed 3/3. The reviewed source test passed and local JS and TS parser checks passed. Production web build and typecheck succeeded. All [nine local behavioral replays](validation/reviewed-replays.jsonl) passed after binding the displayed JS changes. The previous negative control remains separate. The source comparison and signature form have no hosted acceptance result. The new Dockerfile's Node base was unavailable locally for an offline build.

[Full catalog ranking](validation/catalog-ranking.json) evaluates each captured mechanism against all 25 entries without search hints. Before the fix, the crash rule outranked retry, propagation and deployment evidence on three cases (22/25). Requiring stack evidence improved this controlled replay to 25/25 with zero healthy matches. Four knowledge checks passed, including a loopback socket test rerun after the sandbox prevented binding. This is a development-set correction using controlled and simulated observations. Independent production fixes and 200 entries remain unvalidated.

## Earlier records

## Latest local acceptance

The final Python run with temporary PostgreSQL recorded 119 passed, 37 skipped, two deselected and two warnings. Two fixtures initialize and commit a repository and were excluded under the working-tree constraint. Opt-in infrastructure and SDK tests remain distinct runs. Earlier disposable ClickHouse and SDK checks recorded 36 passes and the separate collector and direct-mode round trip passed. Node unit tests passed 14/14. Web typecheck and production build passed. No complete all-gates run or hosted browser acceptance is claimed.

Tinybird checks use mocked HTTP and embedded SQL execution. They cover credential separation, authentication, normalization, tenant filters, batching, cache isolation, quarantine and quotas without a running ClickHouse service. Real ClickHouse container coverage does not certify hosted Tinybird SQL or retention.

[Catalog controls](validation/catalog-controls.json) recorded 25 hits and 25 healthy rejections across local mechanisms and simulations. The catalog remains at 25. These checks assess classification. Independent remediation validation remains open.

[Docker runs](validation/repair-outcomes.jsonl) reproduced and resolved all nine controlled fixtures. Python covers file lifetime, SQLite release, HTTP timeout, async client cleanup, retry limits and exception narrowing. JavaScript covers fetch timeout, bounded retries and async resource cleanup. A [deliberately wrong replacement](validation/negative-replay.json) failed verification. Fixture success does not establish general patch precision.

[Ranking and resource measurements](BENCHMARKS.md) supersede earlier point estimates for this run. Hosted GitHub Actions, external AI, Render and production Tinybird were outside the local test boundary.

## Earlier validation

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
