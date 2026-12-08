import re

TRACE_ID = re.compile(r"[0-9a-f]{32}")
TABLE = "otel_traces"
WORKSPACE_FILTER = "ResourceAttributes['traceforge.workspace_id'] = {workspace:String}"
STAMP = "toUnixTimestamp64Nano(Timestamp)"
DURATION = f"least(Duration, toUInt64(31536000000000000))"
TRACE_END = f"{STAMP} + toInt64({DURATION})"
ERROR = "lower(toString(StatusCode)) IN ('error', 'status_code_error')"


# These read-time labels also work for already stored, structured OTLP metadata.
# Display fields never interpolate SQL text, raw URLs, query strings or headers.
ATTR = "SpanAttributes"
METHOD = f"coalesce(nullIf({ATTR}['http.request.method'], ''), {ATTR}['http.method'])"
STATUS = f"coalesce(nullIf({ATTR}['http.response.status_code'], ''), {ATTR}['http.status_code'])"
ROUTE = f"coalesce(nullIf({ATTR}['http.route'], ''), {ATTR}['traceforge.http.path_template'])"
HOST = f"lower(coalesce(nullIf({ATTR}['server.address'], ''), {ATTR}['net.peer.name']))"
DB = f"lower(coalesce(nullIf({ATTR}['db.system.name'], ''), {ATTR}['db.system']))"
DB_OPERATION = f"upper(coalesce(nullIf({ATTR}['db.operation.name'], ''), {ATTR}['db.operation']))"
ROOT_ORDER = "(not empty(ParentSpanId), Timestamp, SpanId)"

# Match only fixed GitHub API endpoint templates and recorded HTTP methods.
GITHUB_OPERATIONS = {
    ("GET", "/user"): "Get authenticated user",
    ("GET", "/user/repos"): "Fetch repositories",
    ("GET", "/{account_type}/{account}/repos"): "Fetch repositories",
    ("POST", "/graphql"): "GraphQL request",
    ("GET", "/installation/repositories"): "List installation repositories",
    ("GET", "/repos/{owner}/{repo}"): "Get repository",
    ("GET", "/repos/{owner}/{repo}/commits"): "List commits",
    ("GET", "/repos/{owner}/{repo}/commits/{ref}"): "Get commit",
    ("GET", "/repos/{owner}/{repo}/contents"): "Get repository contents",
    ("GET", "/repos/{owner}/{repo}/contents/{path}"): "Get repository contents",
    ("PUT", "/repos/{owner}/{repo}/contents/{path}"): "Create or update file contents",
    ("DELETE", "/repos/{owner}/{repo}/contents/{path}"): "Delete file contents",
    ("GET", "/repos/{owner}/{repo}/git/ref/{ref}"): "Get Git reference",
    ("GET", "/repos/{owner}/{repo}/git/matching-refs/{ref}"): "List matching Git references",
    ("POST", "/repos/{owner}/{repo}/git/refs"): "Create Git reference",
    ("PATCH", "/repos/{owner}/{repo}/git/refs/{ref}"): "Update Git reference",
    ("DELETE", "/repos/{owner}/{repo}/git/refs/{ref}"): "Delete Git reference",
    ("GET", "/repos/{owner}/{repo}/git/blobs/{sha}"): "Get Git blob",
    ("POST", "/repos/{owner}/{repo}/git/blobs"): "Create Git blob",
    ("GET", "/repos/{owner}/{repo}/git/trees/{sha}"): "Get Git tree",
    ("POST", "/repos/{owner}/{repo}/git/trees"): "Create Git tree",
    ("GET", "/repos/{owner}/{repo}/git/commits/{sha}"): "Get Git commit",
    ("POST", "/repos/{owner}/{repo}/git/commits"): "Create Git commit",
    ("POST", "/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches"): "Dispatch workflow",
}
_GITHUB_KEYS = ", ".join(f"'{method} {route}'" for method, route in GITHUB_OPERATIONS)
_GITHUB_LABELS = ", ".join(f"'GitHub · {label}'" for label in GITHUB_OPERATIONS.values())
GITHUB_LABEL = f"transform(concat(tf_method, ' ', tf_route), [{_GITHUB_KEYS}], [{_GITHUB_LABELS}], '')"

OPERATION_FIELDS = f"""
    if(match({METHOD}, '^[A-Z]{{1,16}}$'), {METHOD},
       if(match(toString(SpanName), '^(HTTP )?(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)$'),
          replaceOne(toString(SpanName), 'HTTP ', ''), '')) AS tf_method,
    if(match({STATUS}, '^[1-5][0-9]{{2}}$'), toUInt16OrZero({STATUS}), 0) AS tf_status,
    if(length({ROUTE}) <= 192 AND match(replaceAll(replaceAll({ROUTE}, '[', ''), ']', ''), '^/[-A-Za-z0-9_./:{{}}*]*$')
       AND NOT match({ROUTE}, '(^|/)[A-Fa-f0-9]{{16,}}(/|$)'),
       {ROUTE}, '') AS tf_route,
    lower(toString(SpanKind)) AS tf_kind,
    if(tf_kind IN ('client', 'span_kind_client') AND length({HOST}) <= 253
       AND match({HOST}, '^[a-z0-9][a-z0-9.-]*[.][a-z][a-z0-9-]+$'), {HOST},
       if(tf_kind IN ('client', 'span_kind_client') AND match({ATTR}['peer.service'], '^[a-z][a-z0-9_-]{{0,63}}$'),
          {ATTR}['peer.service'], '')) AS tf_destination,
    if({DB} IN ('postgres', 'postgresql', 'sqlite', 'redis', 'mysql', 'mariadb', 'mongodb', 'mssql'),
       if({DB} = 'postgres', 'postgresql', {DB}), '') AS tf_db,
    if({DB_OPERATION} IN ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP', 'ALTER',
       'COMMIT', 'ROLLBACK', 'BEGIN', 'WITH', 'GET', 'SET', 'DEL', 'HGET', 'HSET', 'MGET', 'MSET', 'PING', 'EXEC'),
       {DB_OPERATION}, '') AS tf_db_verb,
    {ATTR}['traceforge.job.system'] = 'apscheduler' AS tf_job,
    if(length({ATTR}['traceforge.job.function']) <= 64
       AND match({ATTR}['traceforge.job.function'], '^[a-z]+([._][a-z]+){{0,7}}$'),
       {ATTR}['traceforge.job.function'], '') AS tf_job_function,
    tf_method = 'OPTIONS' AND tf_kind IN ('server', 'span_kind_server') AND
        ({ATTR}['traceforge.http.preflight'] IN ('true', '1') OR
         (not empty({ATTR}['http.request.header.origin']) AND not empty({ATTR}['http.request.header.access_control_request_method'])))
       AS tf_preflight,
    tf_method = 'OPTIONS' AND tf_kind NOT IN ('client', 'span_kind_client') AND
       (tf_preflight OR {ATTR}['traceforge.http.preflight'] NOT IN ('false', '0')) AS tf_hidden_options,
    if(length({ATTR}['traceforge.http.handler']) <= 64
       AND match({ATTR}['traceforge.http.handler'], '^[A-Za-z][A-Za-z0-9_]*$'),
       {ATTR}['traceforge.http.handler'], '') AS tf_handler
"""

OPERATION_LABELS = f"""
    not empty({ATTR}['http.route']) OR match(tf_route,
       '^/(api/)?(v[1-9][0-9]?/)?((auth/)?(login|log-in|signin|sign-in|logout|log-out|signout|sign-out)|dashboards?|calendars?/events|schedules|scheduled-commits|health|ready|live)/?$')
       AS tf_intent_evidence,
    arrayFilter(segment -> match(segment, '^[a-z][a-z0-9_.-]*$'), splitByChar('/', lower(tf_route))) AS tf_segments,
    if(tf_intent_evidence, arrayElement(tf_segments, -1), '') AS tf_leaf,
    arrayElement(tf_segments, -2) AS tf_parent,
    {ATTR}['traceforge.operation.name'] AS tf_business,
    length(tf_business) <= 64 AND match(tf_business, '^[a-z]+([._][a-z]+){{1,7}}$') AS tf_has_business,
    if(tf_job, {ATTR}['traceforge.job.execution'], '') AS tf_execution,
    if(tf_job AND {ATTR}['traceforge.job.business_outcome'] IN ('completed', 'failed'),
       {ATTR}['traceforge.job.business_outcome'], '') AS tf_business_outcome,
    multiIf(tf_execution = 'cancelled', 'cancelled',
       {ERROR} OR tf_status >= 400 OR tf_execution = 'failed', 'failed',
       tf_execution = 'completed', 'execution_completed', tf_status = 202, 'accepted',
       tf_status = 304, 'not_modified', tf_status IN (301, 302, 303, 307, 308), 'redirected',
       tf_status >= 300, 'http_3xx', tf_status >= 200, 'http_ok',
       lower(toString(StatusCode)) IN ('ok', 'status_code_ok'), 'completed', 'unconfirmed') AS tf_outcome,

    multiIf(tf_job, 'Background job', not empty(tf_db), 'Database',
       not empty(tf_method) AND tf_kind IN ('server', 'span_kind_server'), 'Incoming HTTP',
       not empty(tf_method) AND tf_kind IN ('client', 'span_kind_client'), 'Outgoing HTTP',
       not empty(tf_method), 'HTTP', '') AS tf_category,
    if(not empty(tf_method)
       AND has([tf_method, concat('HTTP ', tf_method), concat(tf_method, ' ', tf_route)], {ATTR}['traceforge.span.original_name'])
       AND NOT endsWith({ATTR}['traceforge.span.original_name'], ' '),
       {ATTR}['traceforge.span.original_name'], toString(SpanName)) AS tf_recorded_name,
    multiIf(tf_has_business OR {ATTR}['traceforge.operation.source'] = 'explicit', 'explicit',
       not empty(tf_category), 'automatic', 'recorded') AS tf_source,
    multiIf(tf_destination = 'api.github.com', {GITHUB_LABEL},
       endsWith(tf_destination, '.supabase.co') AND tf_method = 'POST' AND tf_route = '/auth/v1/token', 'Supabase · Request authentication token',
       endsWith(tf_destination, '.supabase.co') AND tf_method = 'GET' AND tf_route = '/rest/v1/{{table}}', 'Supabase · Retrieve records',
       tf_destination IN ('www.googleapis.com', 'googleapis.com', 'calendar.googleapis.com') AND
          tf_method = 'GET' AND tf_route = '/calendar/v3/calendars/{{calendar}}/events', 'Google Calendar · Fetch events',
       tf_destination IN ('www.googleapis.com', 'googleapis.com', 'gmail.googleapis.com') AND
          tf_method = 'POST' AND tf_route = '/gmail/v1/users/{{user}}/messages/send', 'Gmail · Send email',
       tf_destination = 'generativelanguage.googleapis.com' AND tf_method = 'POST' AND
          tf_route = '/v1/models/{{model}}:generateContent', 'Gemini · Generate response', '') AS tf_external_operation,
    if(tf_kind IN ('internal', 'span_kind_internal') AND
       {ATTR}['traceforge.framework.operation'] IN ('asgi.receive', 'asgi.send') AND
       {ATTR}['asgi.event.type'] IN ('http.request', 'http.disconnect', 'http.response.start', 'http.response.body', 'http.response.trailers'),
       {ATTR}['traceforge.framework.operation'], '') AS tf_framework,
    multiIf(tf_preflight, 'CORS preflight',
       tf_method = 'OPTIONS', 'Check endpoint options',
       tf_method = 'POST' AND tf_leaf IN ('login', 'log-in', 'signin', 'sign-in'), 'Sign-in request',
       tf_method IN ('POST', 'DELETE') AND tf_leaf IN ('logout', 'log-out', 'signout', 'sign-out'), 'Sign-out request',
       tf_method = 'GET' AND tf_leaf IN ('dashboard', 'dashboards'), 'Request dashboard',
       tf_method = 'GET' AND tf_leaf = 'events' AND tf_parent IN ('calendar', 'calendars'), 'Fetch calendar events',
       tf_method = 'POST' AND tf_leaf = 'schedules' AND match(tf_route, '/schedules/?$'), 'Create schedule',
       tf_method = 'POST' AND tf_leaf = 'scheduled-commits' AND match(tf_route, '/scheduled-commits/?$'), 'Create scheduled commit',
       tf_method = 'POST' AND tf_intent_evidence AND tf_leaf IN ('execute', 'run') AND
           match(tf_route, '/workflows?/[^/]+/(execute|run)/?$'), 'Execute workflow',
       tf_method = 'GET' AND tf_leaf IN ('health', 'ready', 'live'), 'Health check',
       tf_kind IN ('server', 'span_kind_server')
         AND match(lower(tf_handler), '^(get|fetch|list|create|update|delete|execute|request|run|open|start)_[a-z]'),
         concat(upper(substring(tf_handler, 1, 1)), replaceAll(substring(tf_handler, 2), '_', ' ')),
       tf_kind IN ('server', 'span_kind_server') AND not empty(tf_handler)
         AND lower(tf_handler) NOT IN ('handler', 'index', 'dispatch', 'handle', 'main'),
         concat('Handle ', replaceAll(tf_handler, '_', ' ')),
       tf_method = 'GET', 'Read endpoint',
       tf_method = 'POST', 'Submit endpoint request',
       tf_method = 'PUT', 'Replace endpoint resource',
       tf_method = 'PATCH', 'Update endpoint resource',
       tf_method = 'DELETE', 'Delete endpoint resource',
       tf_method = 'HEAD', 'Check endpoint headers',
       'HTTP request') AS tf_http_label,
    multiIf(tf_has_business, replaceAll(replaceAll(tf_business, '.', ' '), '_', ' '),
       tf_source = 'explicit', toString(SpanName),
       tf_job, if(empty(tf_job_function), 'Run scheduled job',
          concat(upper(substring(tf_job_function, 1, 1)), replaceAll(substring(tf_job_function, 2), '_', ' '))),
       tf_framework = 'asgi.receive', 'ASGI request receive',
       tf_framework = 'asgi.send', 'ASGI response send',
       tf_db = 'redis' AND tf_db_verb IN ('GET', 'MGET', 'HGET'), 'Redis · Retrieve value',
       not empty(tf_db), if(empty(tf_db_verb), concat(tf_db, ' operation'), concat(tf_db_verb, ' · ', tf_db)),
       not empty(tf_external_operation), tf_external_operation,
       not empty(tf_method), concat(tf_http_label,
         if(tf_http_label IN ('Read endpoint', 'Submit endpoint request', 'Replace endpoint resource',
           'Update endpoint resource', 'Delete endpoint resource', 'Check endpoint headers', 'HTTP request')
           AND not empty(tf_route) AND (tf_route = '/' OR not empty(tf_segments)), concat(' · ', tf_route), ''),
         if(empty(tf_destination), '', concat(' · ', tf_destination))),
       toString(SpanName)) AS tf_operation

"""

OPERATION_CONTEXT = f"{OPERATION_FIELDS}, {OPERATION_LABELS}"


def trace_search(minutes, limit, service, operation, error, cursor, minimum_ms, *,
                 route=None, method=None, destination=None, hide_preflight=False,
                 attribute_key=None, attribute_value=None, workspace=None):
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
        matches.append("(positionCaseInsensitiveUTF8(tf_operation, {operation:String}) > 0 "
                       "OR positionCaseInsensitiveUTF8(SpanName, {operation:String}) > 0 "
                       "OR positionCaseInsensitiveUTF8(tf_route, {operation:String}) > 0 "
                       "OR positionCaseInsensitiveUTF8(tf_destination, {operation:String}) > 0)")
        parameters["operation"] = operation
    if route:
        matches.append("tf_route = {route:String}")
        parameters["route"] = route
    if destination:
        matches.append("tf_destination = lower({destination:String})")
        parameters["destination"] = destination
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
    if hide_preflight:
        having.append(f"NOT argMin(tf_hidden_options, {ROOT_ORDER})")
    if error is not None:
        having.append("failed = {error:UInt8}")
        parameters["error"] = int(error)
    if cursor:
        start, trace_id = cursor
        having.append("(start_ns, trace_id) < ({start:Int64}, {cursor_id:String})")
        parameters.update(start=start, cursor_id=trace_id)
    conditions.append("Timestamp >= now() - toIntervalMinute({minutes:UInt32})")
    sql = f"""
        WITH {OPERATION_CONTEXT}
        SELECT TraceId AS trace_id, min({STAMP}) AS start_ns,
          argMin(tf_operation, {ROOT_ORDER}) AS operation,
          argMin(tf_recorded_name, {ROOT_ORDER}) AS span_name,
          argMin(tf_category, {ROOT_ORDER}) AS operation_category,
          argMin(tf_source, {ROOT_ORDER}) AS operation_source,
          argMin(tf_route, {ROOT_ORDER}) AS route,
          argMin(tf_destination, {ROOT_ORDER}) AS destination,
          nullIf(argMin(tf_status, {ROOT_ORDER}), 0) AS http_status,
          argMin(tf_method, {ROOT_ORDER}) AS http_method,
          argMin(tf_handler, {ROOT_ORDER}) AS handler,
          argMin(tf_outcome, {ROOT_ORDER}) AS operation_outcome,
          argMin(tf_business_outcome, {ROOT_ORDER}) AS business_outcome,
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
    WITH {OPERATION_CONTEXT}
    SELECT SpanId AS span_id, ParentSpanId AS parent_id, ServiceName AS service,
      tf_operation AS operation, tf_recorded_name AS span_name, SpanKind AS kind,
      tf_category AS operation_category, tf_source AS operation_source,
      tf_route AS route, tf_destination AS destination, nullIf(tf_status, 0) AS http_status,
      tf_method AS http_method, tf_handler AS handler, tf_outcome AS operation_outcome,
      tf_business_outcome AS business_outcome, tf_framework AS framework_operation,
      toString({STAMP}) AS start_ns,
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
      avg(child.Duration) / 1000000 AS average_ms,
      if(retained_calls >= 20, quantileTDigest(0.95)(child.Duration) / 1000000, NULL) AS p95_ms,
      argMax(child.TraceId, child.Timestamp) AS trace_id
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


REMOTE_DEPENDENCIES_QUERY = f"""
    WITH {OPERATION_FIELDS},
      multiIf(tf_db = 'redis', 'cache', tf_db != '', 'database',
              tf_method != '', 'http', 'remote') AS dependency_kind,
      if(tf_destination != '', tf_destination, tf_db) AS destination
    SELECT ServiceName AS source, destination, dependency_kind,
      uniqExact(tuple(TraceId, SpanId)) AS retained_calls,
      uniqExactIf(tuple(TraceId, SpanId), {ERROR} OR tf_status >= 400) AS failed_calls,
      avg({DURATION}) / 1000000 AS average_ms,
      if(retained_calls >= 20, quantileTDigest(0.95)({DURATION}) / 1000000, NULL) AS p95_ms,
      argMax(TraceId, Timestamp) AS trace_id
    FROM {TABLE}
    WHERE {WORKSPACE_FILTER} AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
      AND TraceId != '' AND tf_kind IN ('client', 'span_kind_client') AND destination != ''
      AND (TraceId, SpanId) NOT IN (
        SELECT child.TraceId, child.ParentSpanId
        FROM {TABLE} AS child
        ANY INNER JOIN (
          SELECT TraceId, SpanId, ServiceName FROM {TABLE}
          WHERE {WORKSPACE_FILTER} AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
        ) AS parent ON child.TraceId = parent.TraceId AND child.ParentSpanId = parent.SpanId
        WHERE child.{WORKSPACE_FILTER} AND child.Timestamp >= now() - toIntervalMinute({{minutes:UInt32}})
          AND parent.ServiceName != child.ServiceName
      )
    GROUP BY source, destination, dependency_kind
    ORDER BY retained_calls DESC, source, destination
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
