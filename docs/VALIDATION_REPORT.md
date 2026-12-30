# Validation report

## Autonomous investigation validation

- Broad regression on temporary PostgreSQL recorded **134 passed, 37 skipped, two excluded, two deprecation warnings**. Two tests create additional Git repositories. Other skips cover opt-in Docker, SDK artifacts and platform fixtures. The last advisor and workspace-monitor checks passed 4/4 separately. The new signed-release projection also passed an isolated Docker ClickHouse graph query. Counts overlap, so they are not summed.
- Local Tinybird transport fixtures use embedded SQL and HTTP doubles. The optional live signal join, SQL dialect, rollout and credentials require operator-run acceptance. The previous real local ClickHouse round trip, native signals, PostgreSQL lifecycle and two-tenant controls remain independently scoped.
- The reviewed Dockerfile built. The constrained run completed 160 local k6 checks and a cold process restart. The initial run lost the randomized host port after Docker restart. The harness now discovers it again. See [constrained measurements](validation/docker-k6.json). The UI production build and both local Playwright fixtures passed. The fixtures use local auth and synthetic telemetry. They do not exercise live private repository or provider credentials.
- The new [subprocess fixture](validation/process-timeout.json) reproduced the failure and then passed offline replay with a pinned image. It uses a controlled stand-in for a slow process. Together with the previous nine cases there are ten successful isolated examples. JavaScript and Python checks test syntax and fixture behavior. Project-wide static types, security equivalence and deployment readiness need separately reviewed target-specific checks.
- [Catalog controls](validation/catalog-controls.json) and [ranked retrieval](validation/catalog-ranking.json) cover 35 conditions and healthy observations. The ten additions execute local standard-library faults and a corrected input. The original 25 include simulations. Catalog matching does not establish a recovery rate in users’ applications.
- Local mock LLM, frame parser, telemetry contradictions, comparison, recovery, learning, stale receipt and queue cancellation checks have local evidence only. No cloud schemas, GitHub delivery, external AI calls, hosted billing data, production database changes or Render deployment occurred.

Older entries below preserve their original dates and test boundaries.

## Local completion pass

The final broad Python run used disposable PostgreSQL. It recorded **122 passed, 37 skipped, two deselected and two deprecation warnings**. The exclusions create a repository and local commits. Separate local Docker storage and SDK checks passed 2/2 including standard and Lite ClickHouse. A targeted authenticated simulation executed the complete six-record Tinybird probe against embedded SQL with HTTP intercepted. It passed. The query uses form-encoded SQL. No real provider tokens or cloud sessions were used.

The subsequent PostgreSQL replay and operator checks passed 3/3. The reviewed source test passed and local JS and TS parser checks passed. Production web build and typecheck succeeded. All [nine local behavioral replays](validation/reviewed-replays.jsonl) passed after binding the displayed JS changes. The previous negative control remains separate. The source comparison and signature form have no hosted acceptance result. The latest image result supersedes this earlier offline blocker.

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
