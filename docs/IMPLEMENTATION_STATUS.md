# TraceForge 2.0 implementation status

Latest local checkpoint supersedes earlier counts. [RCA and traffic measurements](LOCAL_VALIDATION.md). Graph remains default pending field validation. Catalog covers 45 controlled patterns including ten new runtime pairs. The eleventh repair adds a bounded SQLite busy timeout with a disposable lock replay. Strict signing still requires a provisioned project image. PostgreSQL persists burn transitions and suppresses repeated notices. Configure TRACEFORGE_MONITOR_WORKSPACES with up to three comma-separated IDs and TRACEFORGE_MONITOR_SECONDS (default 1800). Active incidents shorten polling and low quota slows it. Logging is local. External delivery, distributed quotas, live Tinybird, production isolation review and extended soak testing remain open.


## Autonomous investigation · current local scope

- [x] Add bounded temporal failure paths, cross-service calls, conflicting evidence, multiple-origin abstention, release metadata and opt-in signal joins. Preserve the graph default. Record the new local evidence and fresh fault controls.
- [x] Reuse overview data for service RED, sample budget burn, recovery observations, bounded sampling advice, CUSUM and adaptive smoothing. Add an opt-in workspace scheduler with one cycle at a time, recurrence links and log notifications.
- [x] Add scoped Python and JS/TS syntax-tree inspection, frame-file and hunk ranking, dependency changes and timeline comparison against the observed revision and most recent matching signed deployment.
- [x] Add a bounded process deadline proposal. Nine prior offline positive checks, a new timeout fixture, a negative control and reviewed-diff tests are recorded. Human sign-off remains mandatory.
- [x] Combine trusted structured retrieval with BM25 and reciprocal rank fusion. Exercise ten new controlled failures with corrected inputs. The current count is 35. The original 25 include controlled simulations.
- [x] Constrain the optional model to a closed set of rule IDs and validated refs. Diagnostic joins and recommendations run locally. The default path needs no provider or provider key.
- [x] Build the Tinybird image, start it with disposable secrets, validate restart and run local k6. Exercise both local browser suites. No external accounts or production database writes used.
- [ ] Review live storage and cloud provider contracts manually. A production ground truth set, telemetry cost ledger spanning replicas, restart-proof notification deduplication, time-to-recovery history, exact SLO denominators and externally approved GitHub replay remain outside local evidence. No autonomous code application or pull requests.
- [ ] Further catalog expansion depends on independent failure and recovery examples. The new change detector and temporal overlay are observational. They cannot establish causation on their own.

[Evaluation](BENCHMARKS.md) · [Testing](VALIDATION_REPORT.md) · [Operator settings](TINYBIRD.md)

## Earlier development checkpoints

## Local completion pass

- [x] Exercise the two-workspace six-row probe with HTTP simulation and embedded SQL. Test the reader form, schema columns, metric/log and trace reads, cancellation, replay handling, OTLP pressure and throttling. Validate both ClickHouse access paths separately on Docker.
- [x] Add tenant-scoped retry suppression, write deadlines, serialized query cache accounting and bounded pending writes. Keep read misses short and respect provider Retry-After.
- [x] Show graph candidates linked to exact-span errors and same-minute service metrics in the trace dashboard without a second trace fetch. Preserve the default trace ranking. Add bounded GitHub comparisons and reviewed-candidate download.
- [x] Require matching JavaScript diffs before replay and enable local signing. Reject stale receipt replays in the solution database. Run nine offline Docker fixtures after the verifier change.
- [x] Measure full-catalog ranking against the recorded controls, correct generic exception overmatching, and disclose the evidence scope. Keep the catalog at 25 until new entries have independent evidence.
- [ ] Validate the new Dockerfile on a host with the pinned build dependencies. Browser acceptance, live Tinybird, hosted Render measurements, provider calls, installed GitHub App and authorized Actions are still pending. No cloud release or database mutation was performed.

[Local results](VALIDATION_REPORT.md) · [Tinybird and Render settings](TINYBIRD.md)

## Previous checkpoint · 30 December 2026

**Local validation complete for the scopes below. Production acceptance remains open.** The cancellation audit below is historical. Its next task, inventory, defaults and test counts describe the earlier checkpoint.

- [x] Select Tinybird for direct trace, log and metric ingestion and investigation reads without a ClickHouse service. Preserve the ClickHouse path and PostgreSQL. Added scoped data sources, TTL, bounded reads, batched writes, retry limits, workspace accounting, cached queries and dashboard usage. [Operator settings](TINYBIRD.md)
- [x] Restore the original graph default. Compare it with both trace-local alternatives on the same split, including healthy controls. Keep enhanced scoring opt-in. [Results](BENCHMARKS.md)
- [x] Exercise 25 catalog matches and 25 healthy controls. Hold expansion pending independent application-level recovery evidence. Inspect linked logs, metrics, spans, retries and fallback timing. Automatic joint causal scoring across all signals remains open.
- [x] Replay all nine controlled repairs offline including SQLite cleanup. Reject an ineffective patch. Require server-checked receipts for behavioral claims. Connect the Python replay runner and incident form. JavaScript replay supports signed reviewed replacement hunks.
- [x] Exercise incident retrieval, feedback and receipt checks with disposable PostgreSQL. Support scoped GitHub source review and an approval-gated Actions definition. Add per-request provider selection, a transient key and local fallback in the dashboard.
- [ ] Obtain approval for a disposable Tinybird workspace, apply both schemas there and measure authenticated OTLP round trips, tenant isolation, quotas and SQL compatibility. This is the next acceptance task. Keep the production workspace untouched.
- [ ] Run reviewed hosted Actions and GitHub App flows, live optional provider tests, end-to-end browser verification and sustained hosted resource tests. Validate additional catalog entries before promotion. Monitor historical recommendation quality over repeated incidents.

[Latest test boundaries](VALIDATION_REPORT.md) · [Receipt procedure](PATCH_VERIFICATION.md)

## Historical record

## Cancellation audit · 29 December 2026

**Partial implementation. Production acceptance remains open.** This audit supersedes the older checklists and their uncommitted-file descriptions. The working tree was clean on main at the same local revision as origin/main before this document edit. The inventory uses the first trace evidence API change through the inspected HEAD because implementation spans multiple commits. Session ownership of individual commits cannot be established from the diff.

**First task on resumption:** Restore the existing Intelligence graph as the default investigation path and put the enhanced trace-local ordering behind explicit opt-in. Add a regression case where a handled fallback fails before a later policy denial propagates. Freeze the scoring rules, then compare the graph, trace-local v1 and enhanced engine on identical, split inputs with scripts/evaluate_rca_holdout.py. Save the per-case results before changing the default again. A failed descendant alone does not prove propagation.

## Ranking evidence

[Recorded controlled exercise](fault-comparison.jsonl) with five failures and two controls, separate from the [synthetic examples](ranking.jsonl). These are small development samples. The added enhanced algorithm has no saved evaluation in the inspected files.

|Method|Top 1|Top 3|MRR|Abstained on controls|
|---|---:|---:|---:|---:|
|Existing Intelligence graph|5/5|5/5|1.00|0/2|
|Earlier trace-local method|4/5|5/5|0.90|2/2|
|Current enhanced method|Unknown|Unknown|Unknown|Unknown|

The earlier local method chose the failed fallback ahead of the policy denial. The newer scorer considers caller paths, error propagation, timestamps, retry groups, contradictions and alternative explanations. Trace detail still defaults to enhanced. TRACEFORGE_RCA_ENGINE=original or v1 selects the earlier trace-local method. The graph is separate. Replaying a script that imports rank without pinning the mode may change the historical comparison. [Benchmark details](BENCHMARKS.md)

## Implementation checklist

|Area|Status|What exists and what remains|
|---|---|---|
|Telemetry and investigation UI|Partially implemented|Workspace-scoped OTLP logs, numeric metrics, histogram summaries, retention, severity filtering, trace/span links, service-minute associations, exception groups, stack parsing and failure paths. Log bodies and arbitrary dimensions discarded. Full cross-signal and incident-level causal analysis, cardinality controls and replay deduplication pending.|
|GitHub|Partially implemented|Workspace-bound installation token, permission and expiry checks, commit-pinned source and diff reads, stack path mapping, signed deployment events, replay checks and source UI. Local Git and mocked API fixtures exist. Live installation, token lifecycle, PR attribution and private access validation outstanding.|
|Failure catalog|Partially implemented|Read-only inspection of the import-time summary returned **25/25 fixture-validated entries**, 0 documented-only, target 200. BM25, evidence requirements, counterexamples, contradictions, references and knowledge API exist. The verifier checks metadata and example matching. Independent real-fault verification of all 25 is unestablished. No independently certified total is available.|
|Candidate repairs|Partially implemented|Six Python patterns: file context management, database connection lifetime, async HTTP session cleanup, network timeouts, retry bounds and bare exception narrowing. Three JS/TS patterns: fetch deadline, retry cap and asynchronous file cleanup. Static checks, diff review, revision selection and rejection cases exist. Each transformation supports restricted shapes. No automatic merge or deployment.|
|Isolated verification|Implemented but unverified end to end|Approval-gated CLI checks a Git revision and original content, packs bounded snapshots and runs before/after syntax, reproduction and regression checks in limited offline containers. Separate manual Actions workflow exists. Earlier classification and snapshot tests passed. The local tf-verifier:test image exists. No saved Docker or Actions outcome establishes a successful behavioral repair or bad-patch rejection rate. No automated attestation into the dashboard.|
|Learning|Partially implemented|Workspace PostgreSQL resolution and solution records, fingerprints, preconditions, version compatibility, trust filters, stale detection, feedback, retrieval, reranking and workspace UI. Feedback alone cannot promote an unverified patch. The state handler can trust a submitted behavioral verification label. Require independent runner evidence before trusting a repair. History, poisoning resistance and measured benefit remain open.|
|Optional advice|Partially implemented|Consent, operator settings and per-request credential handling, fixed provider endpoints, redaction, prompt screening, bounded calls and structured ordering with evidence references and fallback. Gemini, Groq, OpenRouter, OpenAI and Anthropic adapters exist. Check browser key forwarding and live provider behavior. No trusted model-generated patch or production credential test.|
|Diagnostics, UI and infrastructure|Partially implemented|Workspace signal, source, incident and advice panels, API proxy routes, ClickHouse signals schema and grants, resource endpoint, evaluation and free-tier benchmark scripts, security regression cases. Hosted quotas, full dashboard workflows, security audit, live storage modes and production capacity remain unverified.|

## Fixes visible in the changes

- Python 3.12 and a separate SDK interpreter resolved missing pytest, driver-wheel and telemetry API conflicts. Explicit UTC fixed the embedded ClickHouse recent-event window.
- Failed-span fixtures now mark failure explicitly. Handled exceptions alone no longer qualify under the original trace-local failure check. Propagation paths stop on cycles and incompatible ordering.
- Repair guards cover malformed trailing-comma edits, shadowed bindings, existing deadlines and escaping handles. Reviewed rollback and test guidance accompany candidates. SQLite connection context exit alone does **not** close a connection. Review that transformation before use.
- The workspace forwards signal authorization and links to the recorded span. A stable refresh callback addressed a hook warning. Node preload now retries dependency resolution from the real package path for symlinks. The nonstandard Next 15/Sentry failure has no recorded passing rerun on that exact combination.
- Added tenant controls, bounded source paths and responses, signed delivery checks, replay handling, restricted candidate inputs, provider fallback and rejection gates. New test files establish intended coverage only.

## Completed runs and interruption boundaries

The retained logs predate the latest commits. No suite was rerun in this audit. Counts below are separate executions with overlapping tests.

|Saved run|Outcome|
|---|---|
|Python baseline and intermediate|76 passed, 36 skipped. Later 80 passed, 36 skipped.|
|Earlier expanded Python run|113 passed, 15 skipped.|
|Nonstandard Next 15 plus Sentry fixture|114 passed, 1 failed, 15 skipped. Development hook emitted no spans.|
|Latest available full Python log, tf-all.log|111 passed, 19 skipped, 2 warnings. Includes embedded ClickHouse, controlled SDK logs/metrics and disposable PostgreSQL. Standard Collector transport substituted.|
|Separate CI Next fixture, tf-next-ci.log|13 passed, including four Sentry cases skipped above.|
|Node and browser logs|12 Node tests and 2 browser tests passed. Both show zero cancellations.|
|Earlier web validation|Production build, typecheck and scoped ESLint passed. No project lint script. See [commands](TEST_REPORT.md) and [prior report](VALIDATION_REPORT.md).|

No named test could be confirmed interrupted. The 19 skips comprise four alternate-fixture cases, one opt-in database check, one load check and 13 Docker-related checks. No final aggregate log for the later commits, no saved enhanced 66-scenario scores, no isolated repair outcome report and no free-tier measurements were located. Their completion or cancellation is unknown. The pytest cache contains no listed failures, which cannot establish full-suite success.

## Repository and runtime

Before this edit there were no tracked edits, untracked files reported by Git, staged changes or unmerged entries. The historical range has extra trailing blank lines in three test files (advisor, repository and resolution). Earlier status and inventory documents lag the code. The main unresolved issues are the default ranking choice, the catalog verification label, SQLite cleanup semantics and trust in reported verification. No obvious partial file write was found in the inspected changes. No active TraceForge test, benchmark, verification process or running TraceForge container was identified. Docker was reachable. One unrelated MySQL container was running. Stopped containers, the verifier image and temporary fixtures were left alone.

After ranking, validate both live ClickHouse modes and Collector, repeat the failing exact SDK fixture, independently reproduce catalog entries, verify good and deliberately bad patches, validate GitHub and advisor consent end to end, and close the held-out, free-tier, security and browser coverage gaps. See [deployment](DEPLOYMENT.md) and [security scope](SECURITY.md).

## Complete Git inventory

The 71 paths below cover the evidence feature series including the continuation. Git reports 56 additions and 15 modifications. This audit only updated this existing status document.

### Added

- `.github/workflows/verify-patch.yml`
- `apps/api/advisor.py`
- `apps/api/evidence.py`
- `apps/api/knowledge_base.py`
- `apps/api/learning.py`
- `apps/api/repair.py`
- `apps/api/repository.py`
- `apps/api/signals.py`
- `apps/web/app/workspace/advisor.tsx`
- `apps/web/app/workspace/signals.tsx`
- `apps/web/app/workspace/source-review.tsx`
- `docs/ARCHITECTURE.md`
- `docs/BENCHMARKS.md`
- `docs/CHANGED_FILES.md`
- `docs/CONTINUOUS_LEARNING.md`
- `docs/DEPLOYMENT.md`
- `docs/FAILURE_KNOWLEDGE_BASE.md`
- `docs/GITHUB_INTEGRATION.md`
- `docs/IMPLEMENTATION_STATUS.md`
- `docs/LLM_INTEGRATION.md`
- `docs/PATCH_GENERATION.md`
- `docs/PATCH_VERIFICATION.md`
- `docs/SECURITY.md`
- `docs/TELEMETRY_CORRELATION.md`
- `docs/TEMPORAL_EVIDENCE_GRAPH.md`
- `docs/TEST_REPORT.md`
- `docs/VALIDATION_REPORT.md`
- `docs/evidence-current.jsonl`
- `docs/evidence.jsonl`
- `docs/fault-comparison.jsonl`
- `docs/fault-spans.jsonl`
- `docs/ranking.jsonl`
- `docs/signals.jsonl`
- `infrastructure/clickhouse/migrations/002_signals.sql`
- `scripts/benchmark_evidence.py`
- `scripts/benchmark_free_tier.py`
- `scripts/benchmark_signals.py`
- `scripts/eslint-review.cjs`
- `scripts/evaluate_ranking.py`
- `scripts/evaluate_rca_holdout.py`
- `scripts/export_signals.py`
- `scripts/fault_comparison.py`
- `scripts/propose_fetch.cjs`
- `scripts/propose_timeout.py`
- `scripts/verify_candidate.py`
- `tests/repair.cjs`
- `tests/test_advisor.py`
- `tests/test_embedded_trace.py`
- `tests/test_evidence.py`
- `tests/test_knowledge_base.py`
- `tests/test_repair_patterns.py`
- `tests/test_repository.py`
- `tests/test_resolution.py`
- `tests/test_security.py`
- `tests/test_signals.py`
- `tests/test_verification.py`

### Modified

- `.env.example`
- `README.md`
- `apps/api/intelligence_api.py`
- `apps/api/main.py`
- `apps/web/app/api/[...path]/route.ts`
- `apps/web/app/workspace/dashboard.tsx`
- `apps/web/app/workspace/integration-guide.tsx`
- `apps/web/app/workspace/intelligence.tsx`
- `apps/web/app/workspace/trace-timing.ts`
- `apps/web/public/traceforge.cjs`
- `docker-compose.yml`
- `infrastructure/clickhouse/reader.sh`
- `runtimes/node/preload.cjs`
- `scripts/setup_clickhouse.py`
- `tests/test_node_preload.cjs`
