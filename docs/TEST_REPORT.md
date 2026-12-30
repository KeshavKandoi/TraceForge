# Local validation procedure

Use the current [validation report](VALIDATION_REPORT.md) for local regression, container, browser and fault injection results. To reproduce the additional unit subset from the root, activate the API environment and run `python -m pytest -q tests/test_investigation.py tests/test_runtime_impact.py tests/test_incident_additions.py`. The two replay scripts in [benchmarks](BENCHMARKS.md) use saved scenarios and controlled local calls. The k6 script targets loopback only. The authenticated smoke tool is offline by default.

For the latest regression counts and exclusions see [local acceptance](VALIDATION_REPORT.md). Earlier runs below have different scopes.

Use disposable storage. Commands assume the repository root and an isolated Python 3.12 environment. CI declares the API requirements and pytest pins. The existing 3.14 release environment lacks the pinned psycopg binary wheel.

```sh
uv venv --python 3.12 .venv-tf
uv pip install --python .venv-tf/bin/python -r apps/api/requirements.txt pytest==8.4.0 PyYAML==6.0.2 chdb==4.6.0
uv venv --python 3.12 /tmp/tf-sdk
uv pip install --python /tmp/tf-sdk/bin/python opentelemetry-exporter-otlp-proto-http==1.34.1
.venv-tf/bin/python -m pytest -q tests -rs
node --test tests/*.cjs
(cd apps/web && npm run typecheck && npm run build)
```

For wider coverage use the installed framework fixtures in .github/workflows/ci.yml. Set TRACEFORGE_TEST_PYTHON_BIN to the isolated SDK bin directory, TRACEFORGE_TEST_NODE_PROJECT to the temporary npm project, TRACEFORGE_TEST_OTEL_EXPORTER=1 and TRACEFORGE_TEST_NEXT=1. Add TRACEFORGE_TEST_NEXT_MODULES pointing to the separate Next 15 dependency directory containing @sentry/nextjs. Set TF_SDK_PYTHON to the isolated exporter interpreter. Set TF_DISPOSABLE_PG only to a **new empty test database**. The local test used PostgreSQL 18 with a private Unix socket, a temporary data directory and no TCP listener. No application database credentials are needed.

The SDK smoke uses a real log exporter and metric exporter with a test-only local HTTP relay and intercepted ClickHouse writer. Embedded ClickHouse tests use chDB. The Standard trace test substitutes native decoding for the collector and uses a compatible trace schema. The Lite test exercises the native decoder and read view. HTTP parameter substitution at the embedded database boundary is test-only. A live Collector and ClickHouse HTTP authentication, retries, Docker provisioning, browser interactions and remote providers remain outside this coverage.

Initial make test could not import pytest. Restoring the API environment yielded 76 passed, 36 skipped. Installing a different SDK in that interpreter broke framework telemetry logger initialization. Restoring its OpenTelemetry API and isolating exporters fixed it. A non-UTC ClickHouse session exposed a timestamp mismatch that was corrected in migration 002. Two new round-trip assertions failed after introducing abstention because exception events were recorded without failure status. Fault fixtures now mark a failed span and a separate test checks handled exceptions. The subsequent expanded run passed 113 tests with 15 skips before the latest advisor and metric changes.

There is no npm lint script. The external ESLint 9 run used the TypeScript parser with React hook rules and basic debugger, unreachable-code and duplicate-case checks. The initial hook dependency warning prompted a stable callback in the integration guide. The final pass reported no diagnostics. This was a scoped lint configuration. Production Next build, TypeScript and Node test summaries are recorded in [validation](VALIDATION_REPORT.md).

## Fixture-specific reruns

The unofficial temporary Sentry plus Next 15 fixture failed its development hook once with an empty export (114 passed, one failed, 15 skipped). The regular repository web dependency tree passed the same test. The separate supported CI fixture uses the pinned Next 16 versions in the workflow. Run it separately with the fixture modules variable and the repository Node runtime dependencies. Do not substitute the temporary Next 15 Sentry tree for the workspace installation.

The lint configuration is scripts/eslint-review.cjs. Install ESLint 9.39.1, @typescript-eslint/parser 8.48.1 and eslint-plugin-react-hooks 5.2.0 in an isolated directory. Copy the configuration into that directory, then from apps/web run the isolated eslint binary with --config pointing to the copied configuration and app as the target. The linter checks selected hooks and control-flow issues. The temporary npm installation warned about deprecated ESLint and the optional Sentry fixture dependencies. No runtime package manifests were changed for these tools.

## Additional command matrix

- Run `node --test tests/browser/*.cjs` after the production build with Playwright Chromium available.
- Run `python -m pytest -q tests/test_next_sdk.py` with the supported CI Next 16 modules path and the Next fixture flag set to 1.
- The final wider suite enabled the Python wheel, Node package fixture, ordinary Next.js dependencies, SDK exporter, ephemeral PostgreSQL and chDB. Docker and the gated load test were left disabled.
- The optional Next 16 job passed all 13 tests, including the four instrumentation interoperability tests skipped in the regular run.
