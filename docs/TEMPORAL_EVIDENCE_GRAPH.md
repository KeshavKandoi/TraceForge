# Trace-local ranking

The current overlay augments the default graph as diagnostic context. Propagation edges run from failure toward affected ancestors. A separate service call graph follows recorded caller to callee. Multiple credible origins, disconnected fragments, clock skew, partial trees or handled failures can lead to abstention. Only span-linked error logs are supporting errors. Same-minute metrics and deployment timing are context. See [algorithm comparison](BENCHMARKS.md). The evaluated strict overlay loses recall on the recorded SDK split and is not the default scorer.

Each failed span starts with two points. A recorded exception adds two. A direct failed child subtracts one. A failed caller with compatible end ordering adds one. Traverse up to 16 steps and stop on reversed end times, missing parents or cycles. This cannot establish causality across hosts. Handled exceptions alone are insufficient for ranking. The UI links each retained path to span inspection. The cap is ten hypotheses.

Fingerprints group service, exception type and sanitized frames. The parser examines up to 32 event attribute maps per span. Frame names and line numbers can collide or change on release. Missing evidence and counterexamples accompany suggestions. The graph in the existing Intelligence panel has separate scoring semantics. Logs and metrics remain observations in the signal panel and currently do not adjust these weights.

The [synthetic comparison](BENCHMARKS.md) exposed a case where a handled exception outranked a failing caller. The new eligibility rule addresses that case. These scenarios informed tuning. No held-out accuracy claim is justified.

## Decision evidence

The recorded SDK replay found 24 positives and six healthy controls. The graph found 20 correct services at rank 1 and returned a nonempty list on all six controls. The strict overlay found nine at rank 1 and abstained on all six controls. The local three-fault injection experiment measured a separate narrower family and had a perfect overlay score. Report both distributions and rerun in a larger external corpus before considering any change to the primary scorer.
