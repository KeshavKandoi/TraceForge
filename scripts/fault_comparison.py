"""Controlled local SDK workload. Pipe the exporter to the API environment with --score."""
import json
import sqlite3
import statistics
import sys
import time


def collect():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import StatusCode
    from concurrent.futures import ThreadPoolExecutor
    import threading

    sink = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    tracer = provider.get_tracer("checkout")

    def database():
        with sqlite3.connect(":memory:") as conn:
            conn.execute("select total from absent")

    def deadline():
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(time.sleep, 0.03)
            future.result(timeout=0.001)

    def rejected():
        raise PermissionError("controlled access denial")

    def unavailable():
        raise ConnectionError("injected transport interruption")

    cases = [
        ("missing table", "sql", database, False),
        ("expired wait", "deadline", deadline, False),
        ("access denial", "policy", rejected, False),
        ("bounded retries", "transport", unavailable, False),
        ("recovered error", None, database, True),
        ("healthy", None, lambda: max(2, 3), False),
        ("mixed faults", "policy", rejected, False),
    ]
    for case, expected, action, handled in cases:
        sink.clear()
        begin = time.perf_counter_ns()
        try:
            with tracer.start_as_current_span("checkout"):
                with tracer.start_as_current_span("gateway"):
                    if case == "mixed faults":
                        try:
                            with tracer.start_as_current_span("fallback"):
                                unavailable()
                        except ConnectionError:
                            pass
                    for attempt in range(3 if case == "bounded retries" else 1):
                        try:
                            with tracer.start_as_current_span(expected or "cache",
                                    set_status_on_exception=not handled):
                                action()
                        except Exception:
                            if not handled and (case != "bounded retries" or attempt == 2):
                                raise
        except (sqlite3.OperationalError, PermissionError, ConnectionError, TimeoutError):
            pass
        spans = []
        for record in sink.get_finished_spans():
            spans.append(dict(span_id=format(record.context.span_id, "016x"), service=record.name,
                parent_id=format(record.parent.span_id, "016x") if record.parent else "",
                operation="request", start_ns=str(record.start_time), end_ns=str(record.end_time),
                failed=record.status.status_code == StatusCode.ERROR,
                event_attributes=[{"exception.type":event.attributes["exception.type"]}
                                  for event in record.events if event.name=="exception"]))
        print(json.dumps(dict(case=case, expected=expected, spans=sorted(spans,key=lambda row:int(row["start_ns"])),
                              fixture_ns=time.perf_counter_ns()-begin)))
    provider.shutdown()


def score():
    from apps.api.evidence import rank_v1 as rank
    from apps.api.intelligence import analyze_graph
    cases = [json.loads(row) for row in sys.stdin]
    for name, algorithm in [("existing",lambda spans:analyze_graph(spans)["candidate_ranking"]),("trace-local",rank)]:
        results = []
        for item in cases:
            labels = {row["span_id"]:row["service"] for row in item["spans"]}
            latencies = []
            for _ in range(100):
                start = time.perf_counter_ns()
                candidates = algorithm(item["spans"])
                latencies.append(time.perf_counter_ns()-start)
            services = list(dict.fromkeys(labels[row["span_id"]] for row in candidates))
            expected = item["expected"]
            results.append(dict(case=item["case"], expected=expected, ordered=services, ns=latencies,
                                position=services.index(expected)+1 if expected in services else None))
        positives = [r["position"] for r in results if r["expected"]]
        abstain = sum(not r["ordered"] for r in results if not r["expected"])
        correct = positives.count(1)
        predicted = sum(bool(r["ordered"]) for r in results)
        denominator = len(positives)
        print(json.dumps(dict(algorithm=name, top1=correct/denominator,
             top3=sum(0<(p or 100)<=3 for p in positives)/denominator,
             mrr=statistics.mean(1/p if p else 0 for p in positives),
             negative_abstentions=abstain, precision=correct/predicted if predicted else 0,
             recall=correct/denominator, f1=2*correct/(predicted+denominator), results=results)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--score"]:
        score()
    else:
        collect()
