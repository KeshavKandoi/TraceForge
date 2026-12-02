import re

TRACE_ID = re.compile(r"[0-9a-f]{32}")
TABLE = "otel_traces"
WORKSPACE_FILTER = "ResourceAttributes['traceforge.workspace_id'] = {workspace:String}"
STAMP = "toUnixTimestamp64Nano(Timestamp)"
DURATION = f"least(Duration, toUInt64(31536000000000000))"
TRACE_END = f"{STAMP} + toInt64({DURATION})"
ERROR = "lower(toString(StatusCode)) IN ('error', 'status_code_error')"


def trace_search(minutes, limit, service, operation, error, cursor, minimum_ms, *,
                 route=None, method=None, attribute_key=None, attribute_value=None, workspace=None):
    parameters = {"minutes": minutes, "limit": limit + 1, "minimum_ms": minimum_ms}
    conditions = ["TraceId != ''"]
    if workspace is not None:
        conditions.append(WORKSPACE_FILTER)
        parameters["workspace"] = workspace
    matches = []
    if service:
        matches.append("ServiceName = {service:String}")
        parameters["service"] = service
    if operation:
        matches.append("positionCaseInsensitiveUTF8(SpanName, {operation:String}) > 0")
        parameters["operation"] = operation
    if route:
        matches.append("SpanAttributes['http.route'] = {route:String}")
        parameters["route"] = route
    if method:
        matches.append(
            "coalesce(nullIf(SpanAttributes['http.request.method'], ''), "
            "SpanAttributes['http.method']) = {method:String}"
        )
        parameters["method"] = method
    if attribute_key is not None:
        matches.append(
            "mapContains(SpanAttributes, {attribute_key:String}) "
            "AND SpanAttributes[{attribute_key:String}] = {attribute_value:String}"
        )
        parameters.update(attribute_key=attribute_key, attribute_value=attribute_value)
    having = ["duration_ms >= {minimum_ms:Float64}"]
    if matches:
        having.append("countIf(" + " AND ".join(matches) + ") > 0")
    if error is not None:
        having.append("failed = {error:UInt8}")
        parameters["error"] = int(error)
    if cursor:
        start, trace_id = cursor
        having.append("(start_ns, trace_id) < ({start:Int64}, {cursor_id:String})")
        parameters.update(start=start, cursor_id=trace_id)
    conditions.append("Timestamp >= now() - toIntervalMinute({minutes:UInt32})")
    sql = f"""
        SELECT TraceId AS trace_id, min({STAMP}) AS start_ns,
          argMin(toString(SpanName), (not empty(ParentSpanId), Timestamp, SpanId)) AS operation,
          argMinIf(toString(ServiceName), (Timestamp, SpanId), empty(ParentSpanId)) AS root_service,
          arraySort(groupUniqArray(ServiceName)) AS services,
          (max({TRACE_END}) - min({STAMP})) / 1000000 AS duration_ms,
          uniqExact(SpanId) AS span_count, max({ERROR}) AS failed
        FROM {TABLE}
        WHERE {' AND '.join(conditions)}
        GROUP BY TraceId
        HAVING {' AND '.join(having)}
        ORDER BY start_ns DESC, trace_id DESC
        LIMIT {{limit:UInt16}}
    """
    return sql, parameters


SPAN_QUERY = f"""
    SELECT SpanId AS span_id, ParentSpanId AS parent_id, ServiceName AS service,
      SpanName AS operation, SpanKind AS kind, toString({STAMP}) AS start_ns,
      toString({TRACE_END}) AS end_ns, {DURATION} / 1000000 AS duration_ms,
      {ERROR} AS failed, SpanAttributes AS attributes,
      ResourceAttributes AS resource, Events.Name AS event_names,
      Events.Timestamp AS event_times, Events.Attributes AS event_attributes,
      Links.TraceId AS link_traces, Links.SpanId AS link_spans,
      Links.Attributes AS link_attributes
    FROM {TABLE}
    WHERE TraceId = {{trace_id:String}} AND {WORKSPACE_FILTER}
    ORDER BY Timestamp, SpanId
    LIMIT 5001
"""

GRAPH_QUERY = f"""
    SELECT parent.ServiceName AS source, child.ServiceName AS target,
      uniqExact(tuple(child.TraceId, child.SpanId)) AS retained_calls,
      uniqExactIf(tuple(child.TraceId, child.SpanId), {ERROR.replace("StatusCode", "child.StatusCode")}) AS failed_calls,
      quantileTDigest(0.95)(child.Duration) / 1000000 AS p95_ms
    FROM {TABLE} AS child
    ANY INNER JOIN (
      SELECT TraceId, SpanId, ServiceName FROM {TABLE}
      WHERE {WORKSPACE_FILTER} AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
    ) AS parent ON child.TraceId = parent.TraceId AND child.ParentSpanId = parent.SpanId
    WHERE child.{WORKSPACE_FILTER} AND child.Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
      AND child.ServiceName != parent.ServiceName
    GROUP BY source, target
    ORDER BY retained_calls DESC, source, target
    LIMIT 501
"""


OVERVIEW_QUERY = f"""
    SELECT count() AS traces, countIf(failed) AS failed_traces,
      uniqExactArray(services) AS services,
      if(count() = 0, NULL, quantileTDigest(0.50)(duration_ms)) AS p50_ms,
      if(count() = 0, NULL, quantileTDigest(0.95)(duration_ms)) AS p95_ms,
      if(count() = 0, NULL, quantileTDigest(0.99)(duration_ms)) AS p99_ms
    FROM (
      SELECT max({ERROR}) AS failed, groupUniqArray(ServiceName) AS services,
        (max({TRACE_END}) - min({STAMP})) / 1000000 AS duration_ms
      FROM {TABLE}
      WHERE {WORKSPACE_FILTER} AND TraceId != ''
        AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
      GROUP BY TraceId
    )
"""


OVERVIEW_TRENDS_QUERY = f"""
    SELECT intDiv(start_ms, {{bucket_ms:UInt64}}) * {{bucket_ms:UInt64}} AS bucket_ms,
      count() AS traces, countIf(failed) AS failed_traces,
      quantileTDigest(0.95)(duration_ms) AS p95_ms
    FROM (
      SELECT toUInt64(intDiv(min({STAMP}), 1000000)) AS start_ms,
        max({ERROR}) AS failed, (max({TRACE_END}) - min({STAMP})) / 1000000 AS duration_ms
      FROM {TABLE}
      WHERE {WORKSPACE_FILTER} AND TraceId != ''
        AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
      GROUP BY TraceId
    )
    GROUP BY bucket_ms
    ORDER BY bucket_ms
    LIMIT 30
"""


OVERVIEW_SERVICES_QUERY = f"""
    SELECT ServiceName AS name, uniqExact(tuple(TraceId, SpanId)) AS spans,
      uniqExactIf(tuple(TraceId, SpanId), {ERROR}) AS failed_spans,
      quantileTDigest(0.95)({DURATION}) / 1000000 AS p95_ms
    FROM {TABLE}
    WHERE {WORKSPACE_FILTER} AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
    GROUP BY ServiceName
    ORDER BY spans DESC, name
    LIMIT 8
"""

OVERVIEW_OPERATIONS_QUERY = f"""
    SELECT ServiceName AS service, SpanName AS name,
      quantileTDigest(0.95)({DURATION}) / 1000000 AS p95_ms,
      uniqExact(tuple(TraceId, SpanId)) AS spans
    FROM {TABLE}
    WHERE {WORKSPACE_FILTER} AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
    GROUP BY ServiceName, SpanName
    ORDER BY p95_ms DESC, spans DESC, service, name
    LIMIT 8
"""


LITE_METRICS_QUERY = f"""
    SELECT count() AS requests, countIf({ERROR}) AS errors,
      countIf(NOT ({ERROR})) AS successful_requests,
      if(count() = 0, NULL, avg(Duration) / 1e9) AS average_seconds,
      if(count() = 0, NULL, min(Duration) / 1e9) AS min_seconds,
      if(count() = 0, NULL, max(Duration) / 1e9) AS max_seconds,
      if(count() = 0, NULL, quantileTDigest(0.50)(Duration) / 1e9) AS p50_seconds,
      if(count() = 0, NULL, quantileTDigest(0.90)(Duration) / 1e9) AS p90_seconds,
      if(count() = 0, NULL, quantileTDigest(0.95)(Duration) / 1e9) AS p95_seconds,
      if(count() = 0, NULL, quantileTDigest(0.99)(Duration) / 1e9) AS p99_seconds
    FROM {TABLE}
    WHERE {WORKSPACE_FILTER}
      AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
      AND SpanKind = 'Server'
"""
