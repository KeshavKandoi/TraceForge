"""Failure knowledge base with BM25 retrieval, structured evidence matching, and validation."""
from collections import Counter
from dataclasses import dataclass
import math
import re
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9_]+")
TRUSTED_URL_RE = re.compile(r"^https://[a-zA-Z0-9.-]+/")


@dataclass(frozen=True)
class KnowledgeMatch:
    entry_id: str
    title: str
    category: str
    score: float
    validation_status: str
    matched_evidence: list[str]
    contradictions: list[str]
    diagnostic_checks: list[dict[str, str]]
    recommended_fixes: list[str]
    known_limitations: list[str]
    trusted_references: list[str]
    applicable_frameworks: list[dict[str, str]]


def _entry(
    entry_id: str,
    title: str,
    category: str,
    summary: str,
    frameworks: list[dict[str, str]],
    references: list[str],
    required_evidence: dict[str, Any],
    contradictory_evidence: dict[str, Any],
    diagnostic_checks: list[dict[str, str]],
    recommended_fixes: list[str],
    known_limitations: list[str],
    positive_fixture: dict[str, Any],
    counterexample_fixture: dict[str, Any],
    *,
    legacy_rule: str | None = None,
    repair_pattern: str | None = None,
    keywords: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "id": entry_id,
        "title": title,
        "category": category,
        "summary": summary,
        "applicable_frameworks": frameworks,
        "trusted_references": references,
        "required_evidence": required_evidence,
        "contradictory_evidence": contradictory_evidence,
        "diagnostic_checks": diagnostic_checks,
        "recommended_fixes": recommended_fixes,
        "known_limitations": known_limitations,
        "reproducible_fixture": {
            "positive": positive_fixture,
            "counterexample": counterexample_fixture,
        },
        "legacy_rule": legacy_rule,
        "repair_pattern": repair_pattern,
        "keywords": list(keywords),
        # Entries start as documented until validate_catalog() verifies their fixtures.
        "validation_status": "documented",
    }


CATALOG: list[dict[str, Any]] = [
    _entry(
        "db.connection_exhaustion",
        "Database connection pool exhaustion",
        "database",
        "Requests fail or stall waiting for a database connection because pool capacity is saturated by slow queries or leaked checkouts.",
        [
            {"framework": "SQLAlchemy", "versions": ">=2.0,<2.1", "languages": "python"},
            {"framework": "psycopg_pool", "versions": ">=3.1,<4.0", "languages": "python"},
            {"framework": "pg", "versions": ">=8.0", "languages": "node"},
        ],
        [
            "https://docs.sqlalchemy.org/en/20/errors.html#timeout-error-on-pool",
            "https://www.postgresql.org/docs/current/runtime-config-connection.html",
        ],
        {"requires_failed": True, "db_system_required": True, "any_exception_in": ["PoolTimeout", "TimeoutError", "TooManyConnections"]},
        {"forbidden_exception_in": ["SyntaxError", "ZeroDivisionError"], "requires_healthy_forbidden": True},
        [{"step": "Compare pool checkout wait time against SQL execution time and max_connections.",
          "alternative": "A single long lock wait can stall every worker behind it even when pool size is adequate.",
          "verify": "Replay concurrent traffic and confirm pool utilization returns to baseline."}],
        ["Bound query and lock timeouts before increasing pool size.",
         "Ensure every borrowed connection is returned in a context manager or finally block."],
        ["Cannot distinguish pool starvation from network packet loss without pool wait metrics or stack frames."],
        {"failed": True, "db_system": "postgresql", "exception_types": ["PoolTimeout"], "duration_ms": 5020},
        {"failed": True, "db_system": "", "exception_types": ["ZeroDivisionError"], "duration_ms": 12},
        legacy_rule="database.wait",
        repair_pattern="python.db_connection_release",
        keywords=("pool", "max_connections", "checkout", "exhausted", "acquire"),
    ),
    _entry(
        "db.connection_leak",
        "Database connection leak on exception path",
        "database",
        "Connections opened outside a context manager or try/finally block remain unclosed when an error occurs, gradually exhausting the pool.",
        [
            {"framework": "psycopg", "versions": ">=3.0", "languages": "python"},
            {"framework": "sqlite3", "versions": "stdlib 3.10+", "languages": "python"},
            {"framework": "pg", "versions": ">=8.0", "languages": "node"},
        ],
        [
            "https://www.psycopg.org/psycopg3/docs/basic/usage.html#connection-context",
            "https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection",
        ],
        {"requires_failed": True, "db_system_required": True, "any_signal_prefix": ["db.connections.leaked", "db.pool.checked_out"], "any_exception_in": ["PoolTimeout", "OperationalError", "ResourceWarning"]},
        {"requires_healthy_forbidden": True, "forbidden_status_in": [200, 204]},
        [{"step": "Inspect active checked-out connection count trend and unclosed connection call sites.",
          "alternative": "Traffic bursts above pool capacity produce similar timeouts without an actual leak.",
          "verify": "Run failing requests repeatedly and confirm active connections return to baseline."}],
        ["Wrap database connection lifecycles in `with` (Python) or `try ... finally { await client.release() }` (Node)."],
        ["Requires either connection pool gauge metrics or leak diagnostics alongside DB span errors."],
        {"failed": True, "db_system": "postgresql", "exception_types": ["OperationalError"], "signal_labels": ["db.pool.checked_out.leaked"]},
        {"failed": False, "db_system": "postgresql", "exception_types": [], "signal_labels": ["db.pool.checked_out.leaked"]},
        repair_pattern="python.db_connection_release",
        keywords=("leak", "unclosed", "finally", "context manager", "pool"),
    ),
    _entry(
        "db.slow_query",
        "Slow database query exceeding latency budget",
        "database",
        "A database span dominates trace critical path latency, causing upstream request timeouts or SLO violations.",
        [
            {"framework": "PostgreSQL", "versions": ">=14", "languages": "sql"},
            {"framework": "SQLAlchemy", "versions": ">=2.0", "languages": "python"},
            {"framework": "Prisma", "versions": ">=5.0", "languages": "node"},
        ],
        [
            "https://www.postgresql.org/docs/current/using-explain.html",
            "https://opentelemetry.io/docs/specs/semconv/database/",
        ],
        {"db_system_required": True, "min_duration_ms": 500},
        {"max_duration_ms": 200},
        [{"step": "Run EXPLAIN (ANALYZE, BUFFERS) on the normalized query template and check sequential scans or lock waits.",
          "alternative": "Client-side serialization or connection establishment overhead can inflate DB span duration.",
          "verify": "Confirm P95 query span duration drops below the caller budget after indexing or query tuning."}],
        ["Add selective indexes matching WHERE/ORDER BY predicates and set statement_timeout."],
        ["Trace spans omit bind values and full SQL statements by design to protect sensitive data."],
        {"failed": True, "db_system": "postgresql", "exception_types": ["QueryCanceled"], "duration_ms": 1450},
        {"failed": False, "db_system": "postgresql", "exception_types": [], "duration_ms": 25},
        keywords=("slow", "query", "explain", "index", "sequential scan", "latency"),
    ),
    _entry(
        "db.n_plus_one",
        "N+1 sequential database query pattern",
        "database",
        "An endpoint issues many repeated identical database queries in sequence inside a loop, multiplying round-trip latency.",
        [
            {"framework": "SQLAlchemy", "versions": ">=2.0", "languages": "python"},
            {"framework": "Django ORM", "versions": ">=4.2,<6.0", "languages": "python"},
            {"framework": "Prisma", "versions": ">=5.0", "languages": "node"},
        ],
        [
            "https://docs.djangoproject.com/en/5.0/ref/models/querysets/#select-related",
            "https://docs.sqlalchemy.org/en/20/orm/queryguide/relationships.html",
        ],
        {"db_system_required": True, "min_db_queries": 10},
        {"max_db_queries": 4},
        [{"step": "Count repeated identical db.operation.name spans under the same parent request span.",
          "alternative": "Legitimate paginated batching or multi-shard fanout can issue multiple queries in parallel.",
          "verify": "Confirm DB span count per request drops to O(1) after eager loading or batching."}],
        ["Use eager loading (`select_related` / `joinedload` / `IN` batch queries) instead of per-item queries."],
        ["Requires per-query DB spans to be recorded by instrumentation."],
        {"failed": False, "db_system": "postgresql", "child_db_queries": 25, "duration_ms": 420},
        {"failed": False, "db_system": "postgresql", "child_db_queries": 2, "duration_ms": 42},
        keywords=("n+1", "repeated", "loop", "orm", "batch", "eager"),
    ),
    _entry(
        "db.deadlock",
        "Database transaction deadlock or serialization failure",
        "database",
        "Concurrent transactions acquire locks in conflicting order, forcing the database engine to abort one transaction.",
        [
            {"framework": "PostgreSQL", "versions": ">=14", "languages": "sql"},
            {"framework": "psycopg", "versions": ">=3.0", "languages": "python"},
        ],
        [
            "https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-DEADLOCKS",
            "https://www.postgresql.org/docs/current/errcodes-appendix.html",
        ],
        {"requires_failed": True, "db_system_required": True, "any_exception_in": ["DeadlockDetected", "SerializationFailure", "OperationalError"]},
        {"requires_healthy_forbidden": True, "forbidden_exception_in": ["ConnectTimeout"]},
        [{"step": "Check database deadlock logs for conflicting lock acquisition order across tables/rows.",
          "alternative": "Transient OperationalError can also reflect dropped TCP connections rather than deadlocks.",
          "verify": "Execute concurrent competing updates and verify consistent lock order prevents aborts."}],
        ["Order multi-row updates consistently by primary key and keep transactions short."],
        ["SQLite and PostgreSQL both emit OperationalError subclasses; inspect error type or DB logs to confirm deadlock."],
        {"failed": True, "db_system": "postgresql", "exception_types": ["DeadlockDetected"], "duration_ms": 310},
        {"failed": True, "db_system": "postgresql", "exception_types": ["ConnectTimeout"], "duration_ms": 3000},
        keywords=("deadlock", "lock", "serialization", "40P01", "transaction"),
    ),
    _entry(
        "http.connection_failure",
        "Upstream HTTP connection refused or reset",
        "network",
        "An outbound HTTP client call failed before receiving an HTTP response due to refused connection, reset peer, or closed socket.",
        [
            {"framework": "httpx", "versions": ">=0.27", "languages": "python"},
            {"framework": "requests", "versions": ">=2.31", "languages": "python"},
            {"framework": "undici / fetch", "versions": "Node.js 22.x", "languages": "node"},
        ],
        [
            "https://www.python-httpx.org/exceptions/",
            "https://nodejs.org/api/errors.html#common-system-errors",
        ],
        {"requires_failed": True, "http_client_required": True, "any_exception_in": ["ConnectError", "ConnectionError", "ConnectionRefusedError", "ECONNREFUSED", "ECONNRESET"]},
        {"requires_healthy_forbidden": True, "http_status_present_forbidden": True},
        [{"step": "Verify target host health, listening port, and security group / service discovery binding.",
          "alternative": "A connection reset mid-flight can follow upstream OOM kill or idle keepalive timeout.",
          "verify": "Check downstream readiness and confirm outbound span receives HTTP status."}],
        ["Verify service endpoint configuration and add bounded retry with jitter for idempotent GETs."],
        ["When a response status code is present, the failure occurred after connection establishment."],
        {"failed": True, "http_client": True, "exception_types": ["ConnectionRefusedError"], "http_status": None},
        {"failed": True, "http_client": True, "exception_types": ["HTTPStatusError"], "http_status": 500},
        keywords=("econnrefused", "connection", "reset", "socket", "unreachable"),
    ),
    _entry(
        "http.timeout",
        "Outbound HTTP request exceeded deadline",
        "network",
        "An HTTP client span aborted after reaching connect or read timeout while waiting on a slow downstream dependency.",
        [
            {"framework": "requests", "versions": ">=2.31", "languages": "python"},
            {"framework": "httpx", "versions": ">=0.27", "languages": "python"},
            {"framework": "fetch / undici", "versions": "Node.js 22.x", "languages": "node"},
        ],
        [
            "https://requests.readthedocs.io/en/latest/user/quickstart/#timeouts",
            "https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/timeout_static",
        ],
        {"requires_failed": True, "http_client_required": True, "any_exception_in": ["ConnectTimeout", "ReadTimeout", "TimeoutError", "AbortError"]},
        {"requires_healthy_forbidden": True},
        [{"step": "Compare caller deadline with downstream server processing latency.",
          "alternative": "Local event loop blocking or threadpool starvation can delay reading a fast response.",
          "verify": "Replay against a delayed endpoint and confirm clean timeout error handling."}],
        ["Align client timeout below caller SLA and ensure fallback/error handling degrades gracefully."],
        ["ConnectTimeout vs ReadTimeout distinction depends on client instrumentation granularity."],
        {"failed": True, "http_client": True, "http_method": "GET", "exception_types": ["ReadTimeout"], "duration_ms": 5010},
        {"failed": False, "http_client": True, "http_method": "GET", "exception_types": [], "duration_ms": 40},
        legacy_rule="network.deadline",
        keywords=("timeout", "readtimeout", "connecttimeout", "abortsignal", "deadline"),
    ),
    _entry(
        "http.missing_timeout",
        "Unbounded outbound HTTP request missing explicit timeout",
        "network",
        "An outbound HTTP client call hung for an unusually long duration without a configured timeout, stalling caller workers.",
        [
            {"framework": "requests", "versions": ">=2.31", "languages": "python"},
            {"framework": "fetch", "versions": "Node.js 22.x", "languages": "node"},
        ],
        [
            "https://requests.readthedocs.io/en/latest/user/advanced/#timeouts",
            "https://nodejs.org/api/globals.html#fetch",
        ],
        {"http_client_required": True, "has_timeout_attr": False, "min_duration_ms": 10000},
        {"has_timeout_attr": True, "max_duration_ms": 2000},
        [{"step": "Inspect client call site at the recorded stack frame for an explicit timeout or AbortSignal.",
          "alternative": "A legitimately large file stream or long-poll endpoint may intentionally exceed 10s.",
          "verify": "Apply an explicit timeout and verify stalled downstream calls abort within budget."}],
        ["Add `timeout=...` to Python `requests` calls or `{ signal: AbortSignal.timeout(...) }` to JS/TS `fetch`."],
        ["Span attributes may not record configured client timeouts unless explicitly captured."],
        {"failed": True, "http_client": True, "has_timeout_attr": False, "duration_ms": 30000, "exception_types": ["TimeoutError"]},
        {"failed": False, "http_client": True, "has_timeout_attr": True, "duration_ms": 250},
        repair_pattern="python.requests_timeout",
        keywords=("missing timeout", "unbounded", "hang", "requests.get", "fetch"),
    ),
    _entry(
        "dns.failure",
        "DNS resolution failure on outbound request",
        "network",
        "Hostname resolution failed before opening a TCP socket, typically due to misconfigured hostnames or CoreDNS/VPC DNS issues.",
        [
            {"framework": "socket / httpx / urllib3", "versions": "Python 3.10+", "languages": "python"},
            {"framework": "Node.js dns / undici", "versions": "Node.js 22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/library/socket.html#socket.gaierror",
            "https://nodejs.org/api/errors.html#common-system-errors",
        ],
        {"requires_failed": True, "any_exception_in": ["gaierror", "ENOTFOUND", "EAI_AGAIN", "DNSLookupError"]},
        {"requires_healthy_forbidden": True, "http_status_present_forbidden": True},
        [{"step": "Verify destination hostname spelling, environment variables, and container/VPC DNS resolver health.",
          "alternative": "Transient EAI_AGAIN can indicate DNS server saturation rather than an invalid hostname.",
          "verify": "Resolve the configured destination host inside the runtime environment."}],
        ["Validate service hostnames at startup and configure DNS caching/retries where appropriate."],
        ["Some HTTP wrappers wrap gaierror into ConnectionError without preserving the inner exception type."],
        {"failed": True, "http_client": True, "exception_types": ["gaierror"]},
        {"failed": True, "http_client": True, "exception_types": ["HTTPStatusError"], "http_status": 502},
        keywords=("dns", "gaierror", "enotfound", "eai_again", "hostname"),
    ),
    _entry(
        "tls.failure",
        "TLS handshake or certificate verification failure",
        "security",
        "An HTTPS or TLS connection aborted during handshake due to expired, untrusted, or mismatched certificates or protocol mismatch.",
        [
            {"framework": "ssl / httpx / requests", "versions": "Python 3.10+", "languages": "python"},
            {"framework": "Node.js tls", "versions": "Node.js 22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/library/ssl.html#ssl.SSLError",
            "https://nodejs.org/api/tls.html",
        ],
        {"requires_failed": True, "any_exception_in": ["SSLCertVerificationError", "SSLError", "CERT_HAS_EXPIRED", "UNABLE_TO_VERIFY_LEAF_SIGNATURE", "ERR_TLS_CERT_ALTNAME_INVALID"]},
        {"requires_healthy_forbidden": True},
        [{"step": "Check certificate expiry, SAN hostnames, and CA bundle configuration (e.g. NODE_EXTRA_CA_CERTS / SSL_CERT_FILE).",
          "alternative": "Corporate proxies or unconfigured self-signed internal CAs cause verification errors even on valid hosts.",
          "verify": "Connect with TLS verification enabled using the configured trust bundle."}],
        ["Renew expired certificates or supply the trusted private CA bundle; never disable certificate verification."],
        ["Requires TLS/SSL exception class preservation by the HTTP client."],
        {"failed": True, "http_client": True, "exception_types": ["SSLCertVerificationError"]},
        {"failed": False, "http_client": True, "exception_types": []},
        keywords=("tls", "ssl", "certificate", "handshake", "x509", "ca"),
    ),
    _entry(
        "http.rate_limit",
        "HTTP 429 rate limit throttling",
        "network",
        "A service or upstream API rejected requests with HTTP 429 Too Many Requests after exceeding quota or burst limits.",
        [
            {"framework": "FastAPI / Starlette", "versions": ">=0.115", "languages": "python"},
            {"framework": "Next.js / Express", "versions": "15.x-16.x", "languages": "node"},
        ],
        [
            "https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/429",
            "https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Retry-After",
        ],
        {"requires_failed": True, "http_status_in": [429]},
        {"forbidden_status_in": [200, 201, 204, 401, 403, 500]},
        [{"step": "Compare request bursts with server quota and Retry-After header handling.",
          "alternative": "Check whether an upstream gateway emitted 429 or local admission control rejected overload.",
          "verify": "Simulate throttling and verify clients honor Retry-After with bounded backoff."}],
        ["Honor Retry-After headers, add exponential backoff with jitter, and cap concurrent requests."],
        ["HTTP 429 without Retry-After leaves clients guessing optimal backoff intervals."],
        {"failed": True, "http_status": 429, "exception_types": []},
        {"failed": True, "http_status": 401, "exception_types": []},
        legacy_rule="http.throttle",
        keywords=("429", "throttle", "rate limit", "quota", "retry-after"),
    ),
    _entry(
        "auth.failure",
        "Authentication or authorization denial (HTTP 401/403)",
        "security",
        "Requests failed with HTTP 401/403 or PermissionError due to missing credentials, invalid signatures, or insufficient scope.",
        [
            {"framework": "FastAPI", "versions": ">=0.115", "languages": "python"},
            {"framework": "Next.js", "versions": "15.x-16.x", "languages": "node"},
        ],
        [
            "https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/401",
            "https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/403",
        ],
        {"requires_failed": True, "any_http_or_exception": {"statuses": [401, 403], "exceptions": ["PermissionError", "Unauthorized", "Forbidden"]}},
        {"requires_healthy_forbidden": True, "forbidden_status_in": [200, 429, 500]},
        [{"step": "Verify credential binding, token audience, and workspace/role permissions without logging secrets.",
          "alternative": "On login endpoints, 401/403 rejections can represent expected invalid user attempts.",
          "verify": "Test both authorized and unauthorized identities and verify expected status codes."}],
        ["Verify workspace/App token binding and permission scopes in secret storage."],
        ["Expected user sign-in rejections must be distinguished from service-to-service credential errors."],
        {"failed": True, "http_status": 403, "exception_types": ["PermissionError"]},
        {"failed": False, "http_status": 200, "exception_types": []},
        legacy_rule="http.access",
        keywords=("401", "403", "permission", "unauthorized", "forbidden", "auth"),
    ),
    _entry(
        "auth.expired_token",
        "Expired authentication token or credential",
        "security",
        "Previously working integration requests begin failing with 401/token-expired errors when short-lived tokens are not refreshed.",
        [
            {"framework": "GitHub App / OAuth2", "versions": "REST v3", "languages": "http"},
            {"framework": "JWT / PyJWT", "versions": ">=2.0", "languages": "python"},
        ],
        [
            "https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app",
            "https://datatracker.ietf.org/doc/html/rfc7519#section-4.1.4",
        ],
        {"requires_failed": True, "any_exception_in": ["ExpiredSignatureError", "TokenExpiredError"], "http_status_in": [401]},
        {"requires_healthy_forbidden": True, "forbidden_status_in": [200, 500]},
        [{"step": "Check token issuance timestamp, TTL, and clock synchronization between issuer and verifier.",
          "alternative": "Revoked tokens or key rotation produce identical 401 responses without expiry metadata.",
          "verify": "Mint or refresh the short-lived credential and confirm 200 OK."}],
        ["Implement automatic token refresh before expiry with clock-skew buffer."],
        ["Never log token payloads or claims in telemetry."],
        {"failed": True, "http_status": 401, "exception_types": ["TokenExpiredError"]},
        {"failed": True, "http_status": 500, "exception_types": ["ValueError"]},
        keywords=("expired", "jwt", "token", "refresh", "401", "ttl"),
    ),
    _entry(
        "runtime.memory_exhaustion",
        "Process memory exhaustion or OOM pressure",
        "runtime",
        "Memory usage approaches container limits or triggers MemoryError / OOM kills during large payload or cache growth.",
        [
            {"framework": "CPython", "versions": "3.10-3.13", "languages": "python"},
            {"framework": "Node.js V8", "versions": "22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/library/exceptions.html#MemoryError",
            "https://nodejs.org/api/cli.html#--max-old-space-sizesize-in-megabytes",
        ],
        {"any_signal_prefix": ["process.memory", "runtime.memory", "container.memory"], "any_exception_in": ["MemoryError", "ERR_WORKER_OUT_OF_MEMORY"]},
        {"requires_healthy_forbidden": False, "forbidden_exception_in": ["ZeroDivisionError"]},
        [{"step": "Inspect peak RSS trend, request payload sizes, and unbounded in-memory caches.",
          "alternative": "A transient spike from concurrent large uploads can trigger OOM without a permanent leak.",
          "verify": "Run sustained load under container memory limits and verify RSS plateaus."}],
        ["Enforce streaming limits, bounded LRU caches, and payload size caps."],
        ["Hard SIGKILL OOM events may prevent the process from flushing its final span."],
        {"failed": True, "exception_types": ["MemoryError"], "signal_labels": ["process.memory.rss"]},
        {"failed": True, "exception_types": ["ZeroDivisionError"], "signal_labels": []},
        keywords=("memory", "oom", "rss", "heap", "leak", "limit"),
    ),
    _entry(
        "runtime.cpu_saturation",
        "CPU saturation or threadpool contention",
        "runtime",
        "CPU utilization hits core/quota limits, inflating request latency across unrelated endpoints simultaneously.",
        [
            {"framework": "Uvicorn / FastAPI", "versions": ">=0.30", "languages": "python"},
            {"framework": "Node.js", "versions": "22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/library/asyncio-dev.html#running-blocking-code",
            "https://opentelemetry.io/docs/specs/semconv/system/process-metrics/",
        ],
        {"any_signal_prefix": ["process.cpu", "system.cpu", "cpu"], "min_duration_ms": 200},
        {"max_duration_ms": 20, "signal_labels_empty_forbidden": True},
        [{"step": "Correlate elevated CPU metric minutes with latency spikes across independent routes.",
          "alternative": "Downstream I/O waits increase duration without elevated process CPU.",
          "verify": "Profile hot CPU paths or cap concurrent CPU-bound workers."}],
        ["Offload CPU-heavy work, bound concurrency semaphores, and optimize tight loops."],
        ["Requires CPU metric ingestion alongside trace latency."],
        {"failed": False, "signal_labels": ["process.cpu.utilization"], "duration_ms": 850},
        {"failed": False, "signal_labels": [], "duration_ms": 15},
        keywords=("cpu", "saturation", "throttling", "latency", "concurrency"),
    ),
    _entry(
        "node.blocking_event_loop",
        "Node.js event loop blocking",
        "runtime",
        "Synchronous CPU work or Sync I/O blocks the single Node.js event loop thread, stalling concurrent requests and health checks.",
        [
            {"framework": "Node.js", "versions": "22.x", "languages": "node"},
            {"framework": "Next.js", "versions": "15.x-16.x", "languages": "node"},
        ],
        [
            "https://nodejs.org/en/learn/asynchronous-work/dont-block-the-event-loop",
            "https://nodejs.org/api/perf_hooks.html#perf_hooksmonitoreventloopdelayoptions",
        ],
        {"any_signal_prefix": ["nodejs.eventloop.delay", "event_loop.lag"], "min_duration_ms": 100},
        {"max_duration_ms": 20, "signal_labels_empty_forbidden": True},
        [{"step": "Check event-loop delay metrics and inspect synchronous crypto, JSON, or Sync fs/child_process calls.",
          "alternative": "Slow downstream awaits delay individual spans without elevating event loop lag.",
          "verify": "Measure event loop p99 delay under load after converting blocking work to async/worker threads."}],
        ["Replace `*Sync` APIs and heavy synchronous loops with async APIs or worker threads."],
        ["Requires event-loop lag metrics or synchronous child spans to confirm."],
        {"failed": False, "signal_labels": ["nodejs.eventloop.delay.p99"], "duration_ms": 480},
        {"failed": False, "signal_labels": [], "duration_ms": 10},
        keywords=("event loop", "blocking", "sync", "nodejs", "lag"),
    ),
    _entry(
        "runtime.resource_leak",
        "Unclosed file or OS descriptor leak",
        "runtime",
        "Files, sockets, or streams opened without a context manager leak OS descriptors until EMFILE/TooManyOpenFiles occurs.",
        [
            {"framework": "CPython", "versions": "3.10+", "languages": "python"},
            {"framework": "Node.js fs", "versions": "22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/tutorial/inputoutput.html#reading-and-writing-files",
            "https://nodejs.org/api/fs.html#filehandlereadfileoptions",
        ],
        {"requires_failed": True, "any_exception_in": ["OSError", "EMFILE", "ENFILE", "TooManyOpenFiles"]},
        {"requires_healthy_forbidden": True},
        [{"step": "Inspect open file descriptor counts and check file/stream opens without `with` or `try/finally`.",
          "alternative": "OS ulimit nofile caps may be set too low for legitimate concurrent socket demand.",
          "verify": "Verify file descriptors remain constant across repeated normal and failing requests."}],
        ["Use `with open(...)` in Python or `try ... finally { await handle.close() }` in Node.js."],
        ["`OSError` covers many filesystem failures; confirm descriptor exhaustion via errno/ulimit."],
        {"failed": True, "exception_types": ["EMFILE"], "has_stacktrace": True},
        {"failed": False, "exception_types": []},
        repair_pattern="python.file_context_manager",
        keywords=("emfile", "file descriptor", "open", "leak", "close"),
    ),
    _entry(
        "resilience.retry_storm",
        "Retry storm amplifying downstream failure",
        "resilience",
        "Unbounded or aggressive retries under failure multiply request volume against an already degraded dependency.",
        [
            {"framework": "urllib3 / requests", "versions": ">=2.0", "languages": "python"},
            {"framework": "Celery / tenacity", "versions": ">=5.3", "languages": "python"},
        ],
        [
            "https://sre.google/sre-book/handling-overload/",
            "https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry",
        ],
        {"requires_failed": True, "min_retry_count": 3},
        {"max_retry_count": 1},
        [{"step": "Check sequential sibling spans to the same target and total amplification ratio across callers.",
          "alternative": "Legitimate paginated fetches look similar unless targeting the same failing operation.",
          "verify": "Cap retry attempts, add exponential backoff + jitter, and confirm downstream QPS stays bounded."}],
        ["Cap retries (<=3), require exponential backoff with jitter, and disable retries on non-idempotent writes."],
        ["Requires parent-child span correlation showing repeated attempts."],
        {"failed": True, "retry_count": 5, "exception_types": ["ConnectionError"]},
        {"failed": True, "retry_count": 1, "exception_types": ["ConnectionError"]},
        repair_pattern="python.bounded_retry",
        keywords=("retry", "storm", "amplification", "backoff", "jitter"),
    ),
    _entry(
        "resilience.cascading_failure",
        "Multi-hop cascading service failure",
        "resilience",
        "A leaf dependency failure propagates synchronously up multiple callers because intermediate services lack isolation or fallbacks.",
        [
            {"framework": "Distributed Microservices", "versions": "OTLP", "languages": "polyglot"},
        ],
        [
            "https://opentelemetry.io/docs/concepts/signals/traces/",
            "https://sre.google/sre-book/addressing-cascading-failures/",
        ],
        {"requires_failed": True, "min_failure_chain_depth": 3},
        {"max_failure_chain_depth": 1, "requires_healthy_forbidden": True},
        [{"step": "Trace the failure propagation chain to the deepest failed leaf span that ended before its callers.",
          "alternative": "An earlier caught fallback failure on the same parent can mimic a leaf origin if not filtered temporally.",
          "verify": "Confirm fixing or isolating the deepest leaf stops upstream propagation."}],
        ["Add circuit breakers, bulkheads, and strict per-hop deadlines."],
        ["Partial traces with missing spans may truncate the true leaf origin."],
        {"failed": True, "failure_chain_depth": 4, "exception_types": ["OperationalError"]},
        {"failed": True, "failure_chain_depth": 1, "exception_types": ["ValueError"]},
        keywords=("cascade", "propagation", "chain", "circuit breaker", "bulkhead"),
    ),
    _entry(
        "runtime.service_crash",
        "Unhandled runtime exception with a recorded stack",
        "runtime",
        "A failed request recorded an exception with stack evidence. Check worker exit records before diagnosing a process crash.",
        [
            {"framework": "Python", "versions": "3.10+", "languages": "python"},
            {"framework": "Node.js", "versions": "22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/library/exceptions.html#ZeroDivisionError",
            "https://nodejs.org/api/process.html#event-uncaughtexception",
        ],
        {"has_stacktrace": True, "requires_failed": True, "any_exception_in": ["ZeroDivisionError", "TypeError", "AttributeError", "KeyError", "ReferenceError", "SegmentationFault"]},
        {"requires_healthy_forbidden": True},
        [{"step": "Inspect the exception type and sanitized file:line stack frames on the origin span.",
          "alternative": "Verify whether upstream callers sent malformed input that bypassed schema validation.",
          "verify": "Add a unit regression test for the failing input and confirm clean handling."}],
        ["Validate inputs at boundaries and add targeted regression tests."],
        ["Hard native SIGSEGV/SIGKILL crashes may fail before span export completes."],
        {"failed": True, "exception_types": ["ZeroDivisionError"], "has_stacktrace": True},
        {"failed": False, "exception_types": []},
        legacy_rule="python.division",
        keywords=("crash", "unhandled", "zerodivisionerror", "typeerror", "fatal"),
    ),
    _entry(
        "deploy.regression",
        "Post-deployment error or latency regression",
        "deployment",
        "Errors or elevated latency began immediately after a new service revision or deployment event.",
        [
            {"framework": "GitHub Deployments / OTel", "versions": "service.version", "languages": "polyglot"},
        ],
        [
            "https://opentelemetry.io/docs/specs/semconv/resource/#service",
            "https://docs.github.com/en/rest/deployments/statuses",
        ],
        {"requires_failed": True, "deployment_changed": True},
        {"deployment_changed": False},
        [{"step": "Compare the failing trace timestamp and service.version against recorded deployment_status commits.",
          "alternative": "External upstream outages or traffic spikes coinciding with a release can look like a code regression.",
          "verify": "Diff the deployed commit against the prior good SHA or verify rollback recovery."}],
        ["Inspect commit diff at the deployed SHA and roll back if error rates do not stabilize."],
        ["Timestamp alignment does not by itself prove which worker served a trace unless service.version is emitted."],
        {"failed": True, "deployment_changed": True, "exception_types": ["RuntimeError"]},
        {"failed": True, "deployment_changed": False, "exception_types": ["RuntimeError"]},
        keywords=("deployment", "regression", "release", "rollback", "commit", "version"),
    ),
    _entry(
        "config.error",
        "Runtime configuration or environment variable error",
        "configuration",
        "Service requests fail due to missing, malformed, or mismatched environment configuration or DSN values.",
        [
            {"framework": "FastAPI / Pydantic", "versions": ">=2.0", "languages": "python"},
            {"framework": "Node.js", "versions": "22.x", "languages": "node"},
        ],
        [
            "https://12factor.net/config",
            "https://docs.pydantic.dev/latest/concepts/pydantic_settings/",
        ],
        {"requires_failed": True, "any_exception_in": ["ConfigurationError", "ValidationError", "KeyError", "ImproperlyConfigured"]},
        {"requires_healthy_forbidden": True},
        [{"step": "Check startup validation logs and non-secret configuration keys for missing or invalid values.",
          "alternative": "Check whether a recent environment edit omitted a required key in one worker replica.",
          "verify": "Validate configuration at startup before accepting traffic."}],
        ["Validate all required environment settings eagerly during application startup."],
        ["Never print secret values in configuration error messages or telemetry."],
        {"failed": True, "exception_types": ["ConfigurationError"]},
        {"failed": False, "exception_types": []},
        keywords=("config", "env", "dsn", "improperlyconfigured", "validationerror"),
    ),
    _entry(
        "code.missing_exception_handling",
        "Missing exception handling on non-fatal or external call",
        "code",
        "An unhandled exception from an optional or external call crashes the entire parent request instead of degrading cleanly.",
        [
            {"framework": "Python", "versions": "3.10+", "languages": "python"},
            {"framework": "TypeScript / Node.js", "versions": "22.x", "languages": "node"},
        ],
        [
            "https://docs.python.org/3/tutorial/errors.html#handling-exceptions",
            "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Statements/try...catch",
        ],
        {"requires_failed": True, "has_stacktrace": True, "any_exception_in": ["JSONDecodeError", "ValueError", "HTTPError", "RuntimeError"]},
        {"requires_healthy_forbidden": True, "has_stacktrace_required_forbidden": False},
        [{"step": "Inspect the recorded stack frame and check whether the caller handles expected error classes.",
          "alternative": "Do not swallow unexpected fatal errors with bare `except:`.",
          "verify": "Add explicit exception handling for expected failures and test both error and fallback paths."}],
        ["Catch specific expected exception classes (never bare `except:`) and return bounded error responses."],
        ["Requires stack frames or exception attributes to pinpoint the unguarded call site."],
        {"failed": True, "has_stacktrace": True, "exception_types": ["JSONDecodeError"]},
        {"failed": False, "has_stacktrace": False, "exception_types": []},
        repair_pattern="python.bare_except_fix",
        keywords=("exception", "try", "catch", "unhandled", "except"),
    ),
    _entry(
        "async.cleanup_failure",
        "Asynchronous client or task cleanup failure",
        "async",
        "Async HTTP clients or background tasks created without `async with` or proper await/close leak sessions or fail on loop shutdown.",
        [
            {"framework": "httpx AsyncClient", "versions": ">=0.27", "languages": "python"},
            {"framework": "aiohttp", "versions": ">=3.9", "languages": "python"},
            {"framework": "asyncio", "versions": "Python 3.10+", "languages": "python"},
        ],
        [
            "https://www.python-httpx.org/async/",
            "https://docs.python.org/3/library/asyncio-task.html",
        ],
        {"requires_failed": True, "any_exception_in": ["RuntimeError", "CancelledError", "GeneratorExit", "AsyncTimeoutError"]},
        {"requires_healthy_forbidden": True, "forbidden_exception_in": ["ZeroDivisionError"]},
        [{"step": "Inspect async client instantiation and cancellation/cleanup paths at the failing stack frame.",
          "alternative": "Client cancellation due to upstream disconnect emits CancelledError even when cleanup is correct.",
          "verify": "Run async workload including cancellation and confirm zero unclosed session warnings."}],
        ["Manage AsyncClient/ClientSession lifecycles with `async with` or application lifespan hooks."],
        ["`CancelledError` also occurs naturally when callers disconnect early."],
        {"failed": True, "exception_types": ["CancelledError"], "has_stacktrace": True},
        {"failed": True, "exception_types": ["ZeroDivisionError"]},
        repair_pattern="python.async_client_cleanup",
        keywords=("async", "aclose", "asyncclient", "cancellederror", "session", "cleanup"),
    ),
    _entry(
        "external.dependency_failure",
        "External third-party API 5xx failure",
        "external",
        "An outbound HTTP dependency returned a 5xx server error, causing downstream-dependent operations to fail.",
        [
            {"framework": "OTLP HTTP Client", "versions": "SemConv 1.24+", "languages": "polyglot"},
        ],
        [
            "https://opentelemetry.io/docs/specs/semconv/http/http-spans/",
            "https://developer.mozilla.org/en-US/docs/Web/HTTP/Status#server_error_responses",
        ],
        {"requires_failed": True, "http_client_required": True, "http_status_min": 500},
        {"requires_healthy_forbidden": True, "forbidden_status_in": [200, 201, 204, 401, 403]},
        [{"step": "Check the external destination host, HTTP 5xx status code, and whether retries or fallback succeeded.",
          "alternative": "An invalid request payload sent by the caller can sometimes trigger 500/502 on brittle APIs.",
          "verify": "Verify upstream status recovery or graceful degradation under simulated 502/503."}],
        ["Add bounded timeouts, circuit breaking, and fallback degradation for non-critical external APIs."],
        ["Cannot inspect third-party internal server state beyond recorded HTTP status and latency."],
        {"failed": True, "http_client": True, "http_status": 502, "exception_types": []},
        {"failed": True, "http_client": True, "http_status": 200, "exception_types": []},
        keywords=("500", "502", "503", "504", "external", "third-party", "upstream"),
    ),
]

# A positive exception is an observed symptom. Cause and recovery still need a reproduction.
def _runtime_check(name, title, module, exception, inspect, remedy, control, confounder):
    return _entry(name, title, "runtime", inspect,
        [{"framework":"Python standard library","versions":"3.11+","languages":"python"}],
        ["https://docs.python.org/3/library/"+module+".html"],
        {"requires_failed":True, "any_exception_in":[exception]},
        {"requires_healthy_forbidden":True},
        [{"step":inspect,"alternative":confounder,"verify":control}],
        [remedy], [confounder],
        {"failed":True,"exception_types":[exception]},
        {"failed":True,"exception_types":["ConnectionResetError"]},
        repair_pattern="python.process_timeout" if exception=="TimeoutExpired" else None,
        keywords=(module,exception))


CATALOG.extend([
    _runtime_check("runtime.process_timeout","Child process exceeded its deadline","subprocess","TimeoutExpired",
        "Compare child elapsed time, timeout and exit status.", "Bound the job and supervise cancellation.",
        "Exercise a blocked worker and a fast worker, then check no child remains.", "Scheduling delay can exhaust the same deadline."),
    _runtime_check("archive.invalid_zip","Unreadable ZIP central directory","zipfile","BadZipFile",
        "Check the archive header and trailer before extracting.", "Reacquire a complete archive and verify the checksum.",
        "Open a known archive and list its entries.", "An HTML download error may have replaced the archive."),
    _runtime_check("archive.invalid_gzip","Invalid compressed stream header","gzip","BadGzipFile",
        "Compare transport encoding with the actual stream header.", "Decode the gzip layer once at the boundary.",
        "Round trip the original bytes through gzip.", "An intermediary may already have decompressed the response."),
    _runtime_check("text.invalid_decode","Input cannot be decoded with the declared codec","codecs","UnicodeDecodeError",
        "Inspect charset metadata and chunk boundaries.", "Use an incremental decoder with the producer encoding.",
        "Replay multibyte characters split across chunks.", "Binary content may be mislabeled as text."),
    _runtime_check("text.invalid_encode","Destination encoding rejects application text","codecs","UnicodeEncodeError",
        "Inspect the destination encoding on the failing sink.", "Select a Unicode-capable sink and explicitly encode output.",
        "Send non-ASCII labels and read them back unchanged.", "A restrictive downstream protocol may require escaping."),
    _runtime_check("config.absent_section","Required configuration section unavailable","configparser","NoSectionError",
        "Compare required section names with loaded configuration paths.", "Validate mandatory sections at startup.",
        "Load an isolated sample containing the expected section.", "The process may have read an empty file."),
    _runtime_check("config.absent_option","Required setting absent in selected section","configparser","NoOptionError",
        "Check option presence in the effective profile without printing values.", "Validate required option names before start.",
        "Exercise profile overrides and missing settings.", "An environment overlay may select the wrong profile."),
    _runtime_check("network.address_format","Invalid IP address literal","ipaddress","AddressValueError",
        "Inspect the configured address family and separator format.", "Parse and validate the address before creating clients.",
        "Try loopback and an invalid octet offline.", "A hostname might have been passed to an IP-only parser."),
    _runtime_check("numeric.invalid_operation","Invalid decimal arithmetic","decimal","InvalidOperation",
        "Check precision, input type and context traps.", "Reject malformed numeric input and define rounding explicitly.",
        "Evaluate a known decimal and a nonnumeric sentinel.", "A precision constraint can also trigger this condition."),
    _runtime_check("storage.directory_as_file","A directory was supplied to a file reader","exceptions","IsADirectoryError",
        "Check the resolved file type and volume mount.", "Mount an individual file or select the correct leaf path.",
        "Compare reads of an ordinary file and its directory.", "A missing volume can leave an empty mount directory."),
    _runtime_check("db.duplicate_write","Relational constraint blocked a write","sqlite3","IntegrityError",
        "Compare the violated key and transaction's repeat history.", "Use an idempotency contract and honor integrity failures.",
        "Retry a primary key and insert a distinct key.", "A foreign key or CHECK violation can also raise IntegrityError."),
    _runtime_check("archive.tar_header","Archive read rejected before member listing","tarfile","ReadError",
        "Check the first complete block and selected tar mode.", "Verify the received size and compression mode before reading.",
        "List an empty controlled member without extracting files.", "An underlying stream could have been interrupted."),
    _runtime_check("runtime.producer_backlog","Thread queue refused immediate admission","queue","Full",
        "Inspect consumer progress and queue capacity during the exception.", "Slow the producer and use a bounded wait.",
        "Drain one slot and retry the same operation.", "A deliberately nonblocking shed may be expected."),
    _runtime_check("async.producer_backlog","Async queue refused immediate admission","asyncio-queue","QueueFull",
        "Compare event loop delay with queue occupancy.", "Use await put with a bounded caller deadline.",
        "Allow the consumer to drain and repeat the enqueue.", "A paused consumer may intentionally throttle admission."),
    _runtime_check("runtime.aborted_barrier","Concurrent phase synchronization broke","threading","BrokenBarrierError",
        "Review which peer timed out or abandoned the barrier.", "Coordinate thread termination and recreate the broken barrier.",
        "Synchronize the complete participant set.", "Another participant may have cancelled deliberately."),
    _runtime_check("runtime.double_completion","Future state rejected a second completion","concurrent.futures","InvalidStateError",
        "Identify the callbacks competing to resolve a future.", "Serialize completion ownership and handle cancellation.",
        "Race cancellation against normal completion and check one result.", "This class also appears on premature reads of asyncio futures."),
    _runtime_check("archive.xz_decode","XZ boundary rejected a compressed stream","lzma","LZMAError",
        "Check the actual stream format and dictionary constraints.", "Set an explicit decoder memory bound and validate framing.",
        "Compress and restore a known payload.", "A mismatched container format can produce the same exception."),
    _runtime_check("network.prefix_format","Network mask outside address-family bounds","ipaddress","NetmaskValueError",
        "Inspect the prefix length independently from the address.", "Validate network prefixes before policy load.",
        "Apply an IPv4 prefix within 0 to 32.", "An IPv6 prefix may have been used in an IPv4 field."),
    _runtime_check("xml.element_mismatch","Malformed XML document boundary","xml.etree.elementtree","ParseError",
        "Identify the parser failure offset without retaining element content.", "Fix serialization and validate the document before publishing.",
        "Parse a balanced control with a bounded local parser.", "Other libraries also use the name ParseError."),
    _runtime_check("config.duplicate_section","Duplicated section in strict configuration","configparser","DuplicateSectionError",
        "Inspect duplicate profile declarations in one file.", "Merge settings before validation with explicit precedence.",
        "Load one declaration for each section.", "Concatenation during packaging may introduce duplicate headers."),

])


def _tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def _entry_tokens(entry: dict[str, Any]) -> list[str]:
    parts = [
        entry["id"].replace(".", " "),
        entry["title"],
        entry["category"],
        entry["summary"],
        " ".join(entry.get("keywords", [])),
        " ".join(f["framework"] for f in entry["applicable_frameworks"]),
        " ".join(c["step"] for c in entry["diagnostic_checks"]),
    ]
    return _tokenize(" ".join(parts))


_DOC_TOKENS = [_entry_tokens(e) for e in CATALOG]
_AVG_DOC_LEN = sum(len(d) for d in _DOC_TOKENS) / max(1, len(_DOC_TOKENS))
_DF = Counter(tok for doc in _DOC_TOKENS for tok in set(doc))


def bm25_score(query: str, doc_index: int, *, k1: float = 1.5, b: float = 0.75) -> float:
    q_tokens = _tokenize(query)
    if not q_tokens:
        return 0.0
    doc = _DOC_TOKENS[doc_index]
    tf = Counter(doc)
    n_docs = len(CATALOG)
    dl = len(doc) or 1
    score = 0.0
    for term in q_tokens:
        freq = tf.get(term, 0)
        if not freq:
            continue
        df = _DF.get(term, 0)
        idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
        denom = freq + k1 * (1.0 - b + b * (dl / _AVG_DOC_LEN))
        score += idf * ((freq * (k1 + 1.0)) / denom)
    return score


def match_entry(entry: dict[str, Any], context: dict[str, Any]) -> tuple[bool, float, list[str], list[str]]:
    req = entry["required_evidence"]
    contra = entry["contradictory_evidence"]
    matched: list[str] = []
    contradictions: list[str] = []

    failed = bool(context.get("failed"))
    exceptions = {str(e).split(".")[-1] for e in context.get("exception_types", []) if e}
    status = context.get("http_status")
    db_system = str(context.get("db_system") or "")
    http_client = bool(context.get("http_client")) or bool(context.get("http_method"))
    duration_ms = float(context.get("duration_ms") or 0)
    signals = [str(s) for s in context.get("signal_labels", [])]
    retry_count = int(context.get("retry_count") or 1)
    db_queries = int(context.get("child_db_queries") or 0)
    chain_depth = int(context.get("failure_chain_depth") or 1)
    has_stack = bool(context.get("has_stacktrace"))
    deploy_changed = bool(context.get("deployment_changed"))
    has_timeout_attr = context.get("has_timeout_attr")

    # A missing table also produces OperationalError. Generic database errors
    # do not establish cyclic contention or leaked connections.
    if entry["id"] == "db.deadlock" and "OperationalError" in exceptions and not context.get("db_deadlock_cycle"):
        exceptions.discard("OperationalError")
    if entry["id"] == "db.connection_leak" and not any(
            label.startswith(("db.connections.leaked", "db.pool.checked_out")) for label in signals):
        contradictions.append("Missing pool checkout evidence")
    if entry["id"] == "auth.expired_token" and not ({"ExpiredSignatureError", "TokenExpiredError"} & exceptions):
        contradictions.append("Unauthorized response alone does not establish expiration")
    if entry["id"] == "runtime.resource_leak" and "OSError" in exceptions and context.get("errno") not in (23,24):
        exceptions.discard("OSError")
    # Contradiction checks
    if contra.get("requires_healthy_forbidden") and not failed:
        contradictions.append("Trace/span did not fail")
    if status is not None and status in set(contra.get("forbidden_status_in", [])):
        contradictions.append(f"HTTP status {status} contradicts failure class")
    if contra.get("http_status_present_forbidden") and status is not None:
        contradictions.append(f"HTTP response {status} indicates connection succeeded")
    if exceptions & set(contra.get("forbidden_exception_in", [])):
        contradictions.append("Recorded exception contradicts rule")
    if "max_duration_ms" in contra and duration_ms <= contra["max_duration_ms"] and duration_ms > 0:
        contradictions.append(f"Duration {duration_ms}ms below threshold")
    if "max_db_queries" in contra and db_queries <= contra["max_db_queries"]:
        contradictions.append("Database query count does not show repetition")
    if "max_retry_count" in contra and retry_count <= contra["max_retry_count"]:
        contradictions.append("No repeated retries observed")
    if "max_failure_chain_depth" in contra and chain_depth <= contra["max_failure_chain_depth"]:
        contradictions.append("Single-hop failure does not show multi-hop cascade")
    if contra.get("signal_labels_empty_forbidden") and not signals:
        contradictions.append("Supporting runtime metric signals absent")
    if contra.get("deployment_changed") is False and not deploy_changed:
        contradictions.append("No recent deployment change recorded")
    if contra.get("has_timeout_attr") is True and has_timeout_attr is True:
        contradictions.append("Explicit timeout already configured")

    # Required evidence checks
    missing = False
    if req.get("requires_failed") and not failed:
        missing = True
    elif req.get("requires_failed"):
        matched.append("Observed span/request failure")

    if req.get("db_system_required"):
        if not db_system:
            missing = True
        else:
            matched.append(f"Database system: {db_system}")

    if req.get("http_client_required"):
        if not http_client:
            missing = True
        else:
            matched.append("Outbound HTTP client call")

    if "has_timeout_attr" in req:
        if has_timeout_attr is not req["has_timeout_attr"]:
            missing = True
        else:
            matched.append("No explicit timeout attribute recorded")

    if "any_exception_in" in req and "http_status_in" not in req and "any_signal_prefix" not in req:
        hits = exceptions & set(req["any_exception_in"])
        if not hits:
            missing = True
        else:
            matched.append(f"Exception: {', '.join(sorted(hits))}")
    elif "any_exception_in" in req and "http_status_in" in req:
        ex_hits = exceptions & set(req["any_exception_in"])
        st_hit = status in set(req["http_status_in"]) if status is not None else False
        if not (ex_hits or st_hit):
            missing = True
        if ex_hits:
            matched.append(f"Exception: {', '.join(sorted(ex_hits))}")
        if st_hit:
            matched.append(f"HTTP status {status}")
    elif "any_exception_in" in req and "any_signal_prefix" in req:
        ex_hits = exceptions & set(req["any_exception_in"])
        sig_hits = [s for s in signals if any(s.startswith(p) for p in req["any_signal_prefix"])]
        if not (ex_hits or sig_hits):
            missing = True
        if ex_hits:
            matched.append(f"Exception: {', '.join(sorted(ex_hits))}")
        if sig_hits:
            matched.append(f"Signal: {', '.join(sig_hits)}")

    if "http_status_in" in req and "any_exception_in" not in req:
        if status not in set(req["http_status_in"]):
            missing = True
        else:
            matched.append(f"HTTP status {status}")

    if "http_status_min" in req:
        if status is None or status < req["http_status_min"]:
            missing = True
        else:
            matched.append(f"HTTP {status} error response")

    if "any_http_or_exception" in req:
        spec = req["any_http_or_exception"]
        ex_hits = exceptions & set(spec.get("exceptions", []))
        st_hit = status in set(spec.get("statuses", [])) if status is not None else False
        if not (ex_hits or st_hit):
            missing = True
        if ex_hits:
            matched.append(f"Exception: {', '.join(sorted(ex_hits))}")
        if st_hit:
            matched.append(f"HTTP status {status}")

    if "any_signal_prefix" in req and "any_exception_in" not in req:
        sig_hits = [s for s in signals if any(s.startswith(p) for p in req["any_signal_prefix"])]
        if not sig_hits:
            missing = True
        else:
            matched.append(f"Signal: {', '.join(sig_hits)}")

    if "min_duration_ms" in req:
        if duration_ms < req["min_duration_ms"]:
            missing = True
        else:
            matched.append(f"Duration {duration_ms:.0f}ms >= {req['min_duration_ms']}ms")

    if "min_db_queries" in req:
        if db_queries < req["min_db_queries"]:
            missing = True
        else:
            matched.append(f"{db_queries} sequential DB queries")

    if "min_retry_count" in req:
        if retry_count < req["min_retry_count"]:
            missing = True
        else:
            matched.append(f"{retry_count} retry attempts")

    if "min_failure_chain_depth" in req:
        if chain_depth < req["min_failure_chain_depth"]:
            missing = True
        else:
            matched.append(f"Failure chain depth {chain_depth}")

    if req.get("has_stacktrace"):
        if not has_stack:
            missing = True
        else:
            matched.append("Stack trace frames present")

    if req.get("deployment_changed"):
        if not deploy_changed:
            missing = True
        else:
            matched.append("Deployment revision changed before incident")

    is_match = not missing and not contradictions and len(matched) > 0
    evidence_score = float(len(matched)) * 2.0 if is_match else 0.0
    return is_match, evidence_score, matched, contradictions


def validate_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Validate schema integrity and positive + counterexample fixtures."""
    errors = []
    refs = entry.get("trusted_references", [])
    if not refs or not all(TRUSTED_URL_RE.match(url) for url in refs):
        errors.append("Missing valid HTTPS trusted_references")
    if not entry.get("applicable_frameworks"):
        errors.append("Missing applicable_frameworks")
    if not entry.get("diagnostic_checks") or not entry.get("recommended_fixes") or not entry.get("known_limitations"):
        errors.append("Incomplete guidance metadata")

    pos = entry["reproducible_fixture"]["positive"]
    neg = entry["reproducible_fixture"]["counterexample"]
    pos_ok, _, pos_matched, pos_contra = match_entry(entry, pos)
    neg_ok, _, neg_matched, neg_contra = match_entry(entry, neg)
    if not pos_ok:
        errors.append(f"Positive fixture did not match (contra={pos_contra})")
    if neg_ok:
        errors.append(f"Counterexample fixture unexpectedly matched (matched={neg_matched})")

    verified = len(errors) == 0
    entry["validation_status"] = "experimentally_verified" if verified else "documented"
    return {
        "id": entry["id"],
        "verified": verified,
        "validation_status": entry["validation_status"],
        "positive_matched": pos_matched,
        "counterexample_contradictions": neg_contra,
        "errors": errors,
    }


def validate_catalog() -> dict[str, Any]:
    reports = [validate_entry(entry) for entry in CATALOG]
    verified_count = sum(1 for r in reports if r["verified"])
    return {
        "total_entries": len(CATALOG),
        "verified_count": verified_count,
        "documented_only_count": len(CATALOG) - verified_count,
        "target_catalog_size": 200,
        "reports": reports,
    }


def retrieve(context: dict[str, Any], *, query: str = "", limit: int = 5, verified_only: bool = False) -> list[KnowledgeMatch]:
    """Retrieve matching knowledge entries combining strict evidence match and BM25."""
    results: list[KnowledgeMatch] = []
    search_text = " ".join(
        [query, *context.get("exception_types", []), str(context.get("db_system") or ""),
         str(context.get("http_status") or ""), *context.get("signal_labels", [])]
    ).strip()
    for idx, entry in enumerate(CATALOG):
        if verified_only and entry["validation_status"] != "experimentally_verified":
            continue
        matched, ev_score, ev_list, contra = match_entry(entry, context)
        if not matched:
            continue
        lexical = bm25_score(search_text, idx) if search_text else 0.0
        total = round(ev_score + lexical, 3)
        results.append(KnowledgeMatch(
            entry_id=entry["id"],
            title=entry["title"],
            category=entry["category"],
            score=total,
            validation_status=entry["validation_status"],
            matched_evidence=ev_list,
            contradictions=contra,
            diagnostic_checks=entry["diagnostic_checks"],
            recommended_fixes=entry["recommended_fixes"],
            known_limitations=entry["known_limitations"],
            trusted_references=entry["trusted_references"],
            applicable_frameworks=entry["applicable_frameworks"],
        ))
    results.sort(key=lambda item: (-item.score, item.entry_id))
    return results[:limit]


# Validate catalog on import so verified_count reflects actual passed validation.
VALIDATION_SUMMARY = validate_catalog()
