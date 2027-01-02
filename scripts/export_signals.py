"""Local OTLP log and metric smoke fixture for legacy and current Python SDKs."""
import logging
import os
from opentelemetry.sdk.resources import Resource
try:
    from opentelemetry.logs import SeverityNumber
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import SimpleLogRecordProcessor
    from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
except ImportError:
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    SeverityNumber = None
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.trace import TracerProvider

resource = Resource.create({"service.name": "fault-worker", "service.version": "test-1"})
endpoint = os.environ["TF_TEST_ENDPOINT"]
headers = {"Authorization": "Bearer " + os.environ["TF_TEST_KEY"]}
logs = LoggerProvider(resource=resource)
logs.add_log_record_processor(SimpleLogRecordProcessor(OTLPLogExporter(endpoint=endpoint+"/v1/logs", headers=headers)))
if SeverityNumber is None:
    logger = logging.getLogger("worker")
    logger.addHandler(LoggingHandler(logger_provider=logs))
else:
    logger = logs.get_logger("worker")
reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=endpoint+"/v1/metrics", headers=headers))
provider = MeterProvider(resource=resource, metric_readers=[reader])
counter = provider.get_meter("worker").create_counter("worker.failures")
with TracerProvider(resource=resource).get_tracer("worker").start_as_current_span("divide") as span:
    try:
        print(1 / int(os.getenv("TF_TEST_DIVISOR", "0")))
    except ZeroDivisionError:
        if SeverityNumber is not None:
            logger.emit(severity_number=SeverityNumber.ERROR, body="private diagnostic",
                        attributes={"exception.type": "ZeroDivisionError"})
        else:
            logger.exception("private diagnostic", extra={"exception.type": "ZeroDivisionError"})
        counter.add(1)
        print(format(span.get_span_context().trace_id, "032x"))
provider.shutdown()
logs.shutdown()
