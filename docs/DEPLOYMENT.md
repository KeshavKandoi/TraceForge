# Development rollout procedure

For TraceForge 2.0 use the [Render, Vercel, PostgreSQL and Tinybird release checklist](RELEASE_2.md). It includes rollback and exporter retry requirements.

## Render build selection

For the full API select Docker, the repository root, and `apps/api/Dockerfile.tinybird`. The context-specific ignore rules exclude local environment files, repositories, dependency trees and test reports. The standard Dockerfile can continue serving ClickHouse or Tinybird if JavaScript review is disabled. Use the [deployment values and smoke checks](TINYBIRD.md) and set the public storage selector at web build time. Keep both Tinybird tokens private to the API. Retain the PostgreSQL account database. No command in this guide is triggered by loading the dashboard.

For Render Singapore use the [Tinybird operator procedure](TINYBIRD.md) with one API process, existing PostgreSQL and the reviewed Hong Kong region. The ClickHouse steps below apply only to ClickHouse installations. Keep the verifier secret separate from ingestion and optional provider keys.

[Tinybird deployment and retention settings](TINYBIRD.md) support direct ingestion in Hong Kong without ClickHouse or a Collector.

Keep the current [operations guide](operations.md) for the original deployment. The following work applies to disposable infrastructure first. No hosted service was changed.

1. Install Python 3.12 and API requirements, then install the web lockfile. The API Dockerfile already includes the new top-level Python modules. Deploy the backend before rolling out the new UI. No additional always-on service is required.
2. For new Standard Compose volumes, set CLICKHOUSE_WRITER_PASSWORD to a distinct high-entropy secret before first initialization. The new SQL mount and reader initialization provision the table and writer. Existing volumes skip initializers. Apply infrastructure/clickhouse/migrations/002_signals.sql with the database set to traceforge. Provision trace_ingest with INSERT on traceforge.tf_signals and trace_reader with SELECT on that table. Configure CLICKHOUSE_URL, CLICKHOUSE_WRITER_PASSWORD and CLICKHOUSE_READER_PASSWORD on the backend. Use TLS outside the local network. Keep existing trace permissions.
3. For Lite, review the new migration and grants in scripts/setup_clickhouse.py. Follow the existing migration-ledger procedure on a development instance. Both modes require the existing trace ingestion key. Verify signal write and read with a disposable workspace before enabling exporters. For PostgreSQL the Intelligence initializer adds a resolution column. The optional deployment handler creates its own table on first access. Review the DDL and required permissions before rollout.
4. Configure optional [source access](GITHUB_INTEGRATION.md) and [advice](LLM_INTEGRATION.md) using backend secrets only. A shared account with multiple workspaces requires unique per-workspace bindings. Leave these options absent for deterministic tracing. No developer machine is required by the hosted signal reader, ranking or incident store.
5. For rollback, disable new exporters and external bindings, revert the application release through the normal approval process and retain additive storage for investigation. Avoid resetting volumes or dropping incident data.

Seven-day retention bounds age. It does not limit tenant bytes. Check actual ingestion rate, database limits and available memory before enabling high-volume metrics. Static and type checks only establish local framework compatibility. Render and Vercel capacity and billing have not been tested.


### Local image acceptance

The root-context Tinybird build and disposable restart passed [local k6 acceptance](validation/docker-k6.json) using a catalog route. Keep monitoring disabled during initial setup. Add a workspace only after inspecting the quota. Review [environment, tokens, rollback and isolation checks](TINYBIRD.md) before any manual cloud change. Local tests do not validate the Render region, free plan, private database or live Tinybird.
