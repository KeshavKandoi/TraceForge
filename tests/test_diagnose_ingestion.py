import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

import diagnose_ingestion as diagnose


def test_synthetic_batch_has_current_timestamps_and_valid_parentage():
    trace_id, root_id, payload = diagnose.synthetic_batch()
    scopes = ExportTraceServiceRequest.FromString(payload).resource_spans[0].scope_spans
    root, *children = scopes[0].spans
    assert len(children) == 2
    assert root.span_id.hex() == root_id
    assert not root.parent_span_id
    assert all(span.trace_id.hex() == trace_id and span.start_time_unix_nano < span.end_time_unix_nano
               for span in (root, *children))
    assert all(child.parent_span_id == root.span_id for child in children)


def test_diagnostic_receipts_distinguish_unverified_and_rejected_batches():
    headers = {"Content-Type": "application/x-protobuf"}
    assert not diagnose.receipt((200, headers, b""), 3)
    with pytest.raises(diagnose.SetupError, match="did not confirm"):
        diagnose.receipt((200, {**headers, "X-TraceForge-Decoded-Spans": "0",
                               "X-TraceForge-Stored-Spans": "0"}, b""), 3)
    rejection = ExportTraceServiceResponse()
    rejection.partial_success.rejected_spans = 2
    rejection.partial_success.error_message = "private information"
    with pytest.raises(diagnose.SetupError, match="rejected") as error:
        diagnose.receipt((200, headers, rejection.SerializeToString()), 3)
    assert "private information" not in str(error.value)


def test_diagnostic_refuses_sending_a_workspace_key_to_a_different_host():
    key = "tf_" + "a" * 32 + "." + "b" * 64
    with pytest.raises(diagnose.SetupError, match="differs") as error:
        diagnose.endpoint_and_key({
            "TRACEFORGE_API_URL": "https://traceforge.example",
            "TRACEFORGE_DSN": f"https://other.example/v1/traces#{key}",
            "TRACEFORGE_MULTI_USER": "1",
        })
    assert key not in str(error.value)
