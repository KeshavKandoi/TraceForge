# Trace-local ranking

Each failed span starts with two points. A recorded exception adds two. A direct failed child subtracts one. A failed caller with compatible end ordering adds one. Traverse up to 16 steps and stop on reversed end times, missing parents or cycles. This cannot establish causality across hosts. Handled exceptions alone are insufficient for ranking. The UI links each retained path to span inspection. The cap is ten hypotheses.

Fingerprints group service, exception type and sanitized frames. The parser examines up to 32 event attribute maps per span. Frame names and line numbers can collide or change on release. Missing evidence and counterexamples accompany suggestions. The graph in the existing Intelligence panel has separate scoring semantics. Logs and metrics remain observations in the signal panel and currently do not adjust these weights.

The [synthetic comparison](BENCHMARKS.md) exposed a case where a handled exception outranked a failing caller. The new eligibility rule addresses that case. These scenarios informed tuning. No held-out accuracy claim is justified.
