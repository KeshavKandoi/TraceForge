# Operator resolution history

The incident update and solution write share a transaction. A rejected or stale solution stays retired even if an operator resubmits the original, still-valid verifier receipt. A previously verified patch requires fresh matching evidence for another update. The API returns HTTP 409 on conflicts. Review the current incident and submit a distinct, reviewed solution instead of replaying the old report.

In a multi-user development workspace with PostgreSQL, select Intelligence → incident → record recovery evidence. POST /api/v1/intelligence/incidents/{id}/state accepts the existing state field plus an optional resolution object containing cause, action and recovery from the server enums. The schema initializer adds a nullable JSONB column to the existing incident table. Older rows remain readable.

The latest report stores a version, operator method and server timestamp. Reopening or updating without evidence clears it. Similar incidents display resolution details for resolved signature matches within the same workspace. Human reports remain unverified. Current storage has no immutable feedback ledger, accepted patch linkage, independent tests, compatibility checks or stale-fix detection. The original incident algorithm still controls matching. No learning improvement has been demonstrated.
