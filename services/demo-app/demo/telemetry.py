from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def setup():
    provider = TracerProvider(resource=Resource.create({}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(timeout=2), max_queue_size=2048)
    )
    trace.set_tracer_provider(provider)
