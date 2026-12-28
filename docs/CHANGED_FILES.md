# Continuation file inventory

Baseline work from the earlier turn and the continuation share this working tree. Paths are grouped by component. Files remain uncommitted.

## apps/api

- [apps/api/intelligence_api.py](../apps/api/intelligence_api.py) · modified
- [apps/api/main.py](../apps/api/main.py) · modified
- [apps/api/advisor.py](../apps/api/advisor.py) · added
- [apps/api/evidence.py](../apps/api/evidence.py) · added
- [apps/api/repair.py](../apps/api/repair.py) · added
- [apps/api/repository.py](../apps/api/repository.py) · added
- [apps/api/signals.py](../apps/api/signals.py) · added

## apps/web

- [apps/web/app/api/[...path]/route.ts](../apps/web/app/api/%5B...path%5D/route.ts) · modified
- [apps/web/app/workspace/dashboard.tsx](../apps/web/app/workspace/dashboard.tsx) · modified
- [apps/web/app/workspace/integration-guide.tsx](../apps/web/app/workspace/integration-guide.tsx) · modified
- [apps/web/app/workspace/intelligence.tsx](../apps/web/app/workspace/intelligence.tsx) · modified
- [apps/web/app/workspace/trace-timing.ts](../apps/web/app/workspace/trace-timing.ts) · modified
- [apps/web/app/workspace/advisor.tsx](../apps/web/app/workspace/advisor.tsx) · added
- [apps/web/app/workspace/signals.tsx](../apps/web/app/workspace/signals.tsx) · added
- [apps/web/app/workspace/source-review.tsx](../apps/web/app/workspace/source-review.tsx) · added

## scripts

- [scripts/setup_clickhouse.py](../scripts/setup_clickhouse.py) · modified
- [scripts/benchmark_evidence.py](../scripts/benchmark_evidence.py) · added
- [scripts/benchmark_signals.py](../scripts/benchmark_signals.py) · added
- [scripts/eslint-review.cjs](../scripts/eslint-review.cjs) · added
- [scripts/evaluate_ranking.py](../scripts/evaluate_ranking.py) · added
- [scripts/export_signals.py](../scripts/export_signals.py) · added
- [scripts/propose_fetch.cjs](../scripts/propose_fetch.cjs) · added
- [scripts/propose_timeout.py](../scripts/propose_timeout.py) · added
- [scripts/verify_candidate.py](../scripts/verify_candidate.py) · added

## tests

- [tests/repair.cjs](../tests/repair.cjs) · added
- [tests/test_advisor.py](../tests/test_advisor.py) · added
- [tests/test_embedded_trace.py](../tests/test_embedded_trace.py) · added
- [tests/test_evidence.py](../tests/test_evidence.py) · added
- [tests/test_repository.py](../tests/test_repository.py) · added
- [tests/test_resolution.py](../tests/test_resolution.py) · added
- [tests/test_signals.py](../tests/test_signals.py) · added
- [tests/test_verification.py](../tests/test_verification.py) · added

## infrastructure

- [infrastructure/clickhouse/reader.sh](../infrastructure/clickhouse/reader.sh) · modified
- [infrastructure/clickhouse/migrations/002_signals.sql](../infrastructure/clickhouse/migrations/002_signals.sql) · added

## docs

- [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) · added
- [docs/BENCHMARKS.md](../docs/BENCHMARKS.md) · added
- [docs/CHANGED_FILES.md](../docs/CHANGED_FILES.md) · added
- [docs/CONTINUOUS_LEARNING.md](../docs/CONTINUOUS_LEARNING.md) · added
- [docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md) · added
- [docs/FAILURE_KNOWLEDGE_BASE.md](../docs/FAILURE_KNOWLEDGE_BASE.md) · added
- [docs/GITHUB_INTEGRATION.md](../docs/GITHUB_INTEGRATION.md) · added
- [docs/IMPLEMENTATION_STATUS.md](../docs/IMPLEMENTATION_STATUS.md) · added
- [docs/LLM_INTEGRATION.md](../docs/LLM_INTEGRATION.md) · added
- [docs/PATCH_GENERATION.md](../docs/PATCH_GENERATION.md) · added
- [docs/PATCH_VERIFICATION.md](../docs/PATCH_VERIFICATION.md) · added
- [docs/SECURITY.md](../docs/SECURITY.md) · added
- [docs/TELEMETRY_CORRELATION.md](../docs/TELEMETRY_CORRELATION.md) · added
- [docs/TEMPORAL_EVIDENCE_GRAPH.md](../docs/TEMPORAL_EVIDENCE_GRAPH.md) · added
- [docs/TEST_REPORT.md](../docs/TEST_REPORT.md) · added
- [docs/VALIDATION_REPORT.md](../docs/VALIDATION_REPORT.md) · added
- [docs/evidence-current.jsonl](../docs/evidence-current.jsonl) · added
- [docs/evidence.jsonl](../docs/evidence.jsonl) · added
- [docs/ranking.jsonl](../docs/ranking.jsonl) · added
- [docs/signals.jsonl](../docs/signals.jsonl) · added

## root

- [.env.example](../.env.example) · modified
- [README.md](../README.md) · modified
- [docker-compose.yml](../docker-compose.yml) · modified

- [scripts/fault_comparison.py](../scripts/fault_comparison.py) · added

- [docs/fault-spans.jsonl](../docs/fault-spans.jsonl) · added

- [docs/fault-comparison.jsonl](../docs/fault-comparison.jsonl) · added
