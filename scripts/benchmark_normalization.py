"""Measure local protobuf normalization separately from network and storage."""
import cProfile
import pstats
import statistics
import sys
import time
from pathlib import Path

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
import native


def main():
    batch = ExportTraceServiceRequest()
    root = batch.resource_spans.add()
    root.resource.attributes.add(key="service.name").value.string_value = "checkout"
    scope = root.scope_spans.add()
    for index in range(500):
        start = 1700000000000000000 + index * 100000
        span = scope.spans.add(
            name="GET /checkout", kind=2, trace_id=(index // 5 + 1).to_bytes(16, "big"),
            span_id=(index + 1).to_bytes(8, "big"), start_time_unix_nano=start,
            end_time_unix_nano=start + 500000,
        )
        span.attributes.add(key="http.request.method").value.string_value = "GET"
        span.events.add(name="request", time_unix_nano=start + 20000)
    payload = batch.SerializeToString()

    def once():
        assert native.normalize_traces(payload, "fixture").retained == 500

    for _ in range(12):
        once()
    samples = []
    cpu = time.process_time()
    for _ in range(150):
        start = time.perf_counter()
        once()
        samples.append((time.perf_counter() - start) * 1000)
    ordered = sorted(samples)
    print(
        f"500 spans/batch, 150 batches, p50={statistics.median(samples):.3f}ms "
        f"p95={ordered[142]:.3f}ms p99={ordered[148]:.3f}ms CPU={time.process_time() - cpu:.3f}s"
    )
    if "--profile" in sys.argv:
        profiler = cProfile.Profile()
        profiler.enable()
        for _ in range(30):
            once()
        profiler.disable()
        pstats.Stats(profiler).sort_stats("cumulative").print_stats(14)


if __name__ == "__main__":
    main()
