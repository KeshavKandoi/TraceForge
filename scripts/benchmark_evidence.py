"""Run from repository root via python -m scripts.benchmark_evidence."""
import json
import resource
import time
from apps.api.evidence import rank

for size in (100, 1000, 5000):
    spans = [dict(span_id=str(i), service="worker", parent_id=str(i-1),
                  failed=True, end_ns=str(size-i)) for i in range(size)]
    samples = []
    for _ in range(100):
        start = time.perf_counter()
        rank(spans)
        samples.append(round((time.perf_counter()-start)*1000, 3))
    print(json.dumps(dict(spans=size, milliseconds=samples,
                          maxrss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))
