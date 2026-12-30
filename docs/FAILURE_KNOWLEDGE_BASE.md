# Diagnostic checklist inventory

## Current inventory

35 catalog entries passed local fixture checks, ranking and healthy comparisons. Added subprocess expiry, ZIP and gzip failures, two text codec errors, missing configuration sections and options, invalid IP literals, decimal invalid operations and a directory supplied to a file reader. Each uses a failing library operation and a successful comparison. A safe failure input does not demonstrate a general verified patch. Run `python scripts/audit_catalog.py` locally to collect evidence before accepting additions. Do not count untested variants or descriptions toward the 200 goal.

## Scope of validation

The catalog includes 25 entries. See [retrieval results](validation/catalog-ranking.json) for the full-catalog ranking of the recorded evidence and matched healthy examples. A runtime exception without a stack no longer qualifies as a stack-supported failure. Even a recorded stack is insufficient proof of a terminated worker. New entries require an independently recorded trigger, a healthy comparison and an observed recovery before they can be counted as independently repaired. No hosted incident success rate is available.

The five local checks in apps/api/evidence.py cover caller deadlines, database waits, throttling, authorization and Python division. Matching requires a span failure plus observed context. Each includes an alternative explanation and a verification step. They are investigation prompts with no trusted patch promotion. The count of independently verified entries meeting the requested schema is **zero of 200**.

The controlled SDK exception and repair fixtures validate parts of the processing path. A pattern still needs documented version applicability, a trusted source, reproducible failure and counterexample, reviewed remediation, outcome testing and an independent holdout before promotion. There is no persistent verified corpus or BM25 retrieval index.
