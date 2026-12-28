"""Synthetic protobuf normalization cost. Does not measure HTTP or storage throughput."""
import json
from pathlib import Path
import resource
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"apps/api"))
from signals import TYPES, normalize

for kind in TYPES:
    for size in (1, 100, 1000):
        message = TYPES[kind]()
        resource_group = getattr(message, "resource_"+kind).add()
        resource_group.resource.attributes.add(key="service.name").value.string_value = "worker"
        scope = getattr(resource_group, "scope_"+kind).add()
        if kind == "logs":
            for n in range(size):
                record = scope.log_records.add(severity_number=17, trace_id=(n+1).to_bytes(16, "big"))
                record.attributes.add(key="exception.type").value.string_value = "TimeoutError"
                record.body.string_value = "controlled failure"
        else:
            gauge = scope.metrics.add(name="cpu.utilization").gauge
            for n in range(size):
                gauge.data_points.add(as_double=n/size, time_unix_nano=time.time_ns())
        payload = message.SerializeToString()
        elapsed = []
        cpu = time.process_time()
        for _ in range(100):
            start = time.perf_counter()
            body = normalize(payload, kind, "benchmark")
            elapsed.append(round((time.perf_counter()-start)*1000, 4))
        print(json.dumps(dict(kind=kind, size=size, input_bytes=len(payload), output_bytes=len(body),
                              cpu_seconds=time.process_time()-cpu,
                              maxrss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, milliseconds=elapsed)))
