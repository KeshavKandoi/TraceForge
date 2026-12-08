"""Allowlisted trace metadata. Raw request targets never leave the SDK."""

import re
from urllib.parse import urlsplit

ROUTE_SEGMENT = re.compile(r"(?:[A-Za-z][A-Za-z0-9_.-]{0,31}|\{[A-Za-z_][A-Za-z0-9_:]{0,31}\}|\[\[?\.{0,3}[A-Za-z_][A-Za-z0-9_]{0,31}\]\]?|:[A-Za-z_][A-Za-z0-9_]{0,31}|\*)")
HIGH_ENTROPY = re.compile(r"(?:^|/)[a-fA-F0-9]{16,}(?:/|$)")
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}")
STATIC_NAME = re.compile(r"[a-z]+(?:[._][a-z]+){1,7}")
PRIVATE_NAME = re.compile(r"(?:^|[._])(?:authorization|bearer|cookie|credentials?|email|key|password|passwd|secret|token)(?:$|[._])")
DB_SYSTEMS = {"postgresql", "sqlite", "redis", "mysql", "mariadb", "mongodb", "mssql"}
DB_VERBS = {"SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "COMMIT", "ROLLBACK",
            "BEGIN", "WITH", "GET", "SET", "DEL", "HGET", "HSET", "MGET", "MSET", "PING", "EXEC"}

# Only exact public endpoint shapes are recognized. No path parameter is copied.
GITHUB_PATHS = (
    (r"/repos/[^/]+/[^/]+/contents/.+", "/repos/{owner}/{repo}/contents/{path}"),
    (r"/repos/[^/]+/[^/]+/contents/?", "/repos/{owner}/{repo}/contents"),
    (r"/repos/[^/]+/[^/]+/commits/[^/]+", "/repos/{owner}/{repo}/commits/{ref}"),
    (r"/repos/[^/]+/[^/]+/commits", "/repos/{owner}/{repo}/commits"),
    (r"/repos/[^/]+/[^/]+/git/refs/.+", "/repos/{owner}/{repo}/git/refs/{ref}"),
    (r"/repos/[^/]+/[^/]+/git/ref/.+", "/repos/{owner}/{repo}/git/ref/{ref}"),
    (r"/repos/[^/]+/[^/]+/git/matching-refs/.+", "/repos/{owner}/{repo}/git/matching-refs/{ref}"),
    (r"/repos/[^/]+/[^/]+/git/(?:blobs|trees|commits)/[^/]+", None),
    (r"/repos/[^/]+/[^/]+/git/(?:refs|blobs|trees|commits)", None),
    (r"/repos/[^/]+/[^/]+/actions/workflows/[^/]+/dispatches", "/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches"),
    (r"/repos/[^/]+/[^/]+", "/repos/{owner}/{repo}"),
    (r"/(?:user|user/repos|graphql|installation/repositories)", None),
    (r"/(?:users|orgs)/[^/]+/repos", "/{account_type}/{account}/repos"),
)


def static_name(value):
    return (isinstance(value, str) and len(value) <= 64 and STATIC_NAME.fullmatch(value)
            and not PRIVATE_NAME.search(value))


def safe_route(value):
    if not isinstance(value, str) or len(value) > 192 or not value.startswith("/") or HIGH_ENTROPY.search(value):
        return None
    if all(not segment or ROUTE_SEGMENT.fullmatch(segment) for segment in value.split("/")):
        return value
    return None


# Raw paths are untrusted. Copy only fixed vocabulary, never arbitrary segments.
PATH_WORDS = frozenset("""
api auth authentication login log-in signin sign-in logout log-out signout sign-out
dashboard dashboards calendar calendars event events workflow workflows execute run runs
schedule schedules scheduled-commits commit commits health ready live status metrics
users user accounts account profile profiles projects project tasks task jobs job
""".split())


def path_shape(path):
    if not isinstance(path, str) or len(path) > 8192 or not path.startswith("/") or path.startswith("//"):
        return None
    segments = path.split("?", 1)[0].split("#", 1)[0].strip("/").split("/")
    if segments == [""]:
        return "/"
    safe = [part if part in PATH_WORDS or re.fullmatch(r"v[1-9][0-9]?", part) else "{segment}"
            for part in segments[:10]]
    return "/" + "/".join(safe + (["{segment}"] if len(segments) > 10 else []))


def handler_name(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", value):
        parts = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", value).lower()
        if not PRIVATE_NAME.search(parts):
            return value
    return None


def github_path(path):
    for pattern, template in GITHUB_PATHS:
        if re.fullmatch(pattern, path):
            if template:
                return template
            if path.startswith("/repos/"):
                suffix = path.split("/")[4:]
                return "/repos/{owner}/{repo}/" + "/".join(suffix[:2] + (["{sha}"] if len(suffix) == 3 else []))
            return path
    return None


EXTERNAL_PATHS = (
    (r".+\.supabase\.co", r"/auth/v1/token/?", "/auth/v1/token"),
    (r".+\.supabase\.co", r"/rest/v1/[^/]+/?", "/rest/v1/{table}"),
    (r"(?:www\.)?googleapis\.com|calendar\.googleapis\.com", r"/calendar/v3/calendars/[^/]+/events/?", "/calendar/v3/calendars/{calendar}/events"),
    (r"(?:www\.)?googleapis\.com|gmail\.googleapis\.com", r"/gmail/v1/users/[^/]+/messages/send/?", "/gmail/v1/users/{user}/messages/send"),
    (r"generativelanguage\.googleapis\.com", r"/v1(?:beta)?/models/[^/:]+:generateContent/?", "/v1/models/{model}:generateContent"),
)


def external_path(host, path):
    if host == "api.github.com":
        return github_path(path)
    for domain, pattern, template in EXTERNAL_PATHS:
        if host and re.fullmatch(domain, host) and re.fullmatch(pattern, path):
            return template
    return None


def safe_attributes(source, kind, product, request_evidence=None):
    result = {}
    for key in ("http.method", "http.request.method"):
        value = source.get(key)
        if isinstance(value, str) and re.fullmatch(r"[A-Z]{1,16}", value):
            result[key] = value
    for key in ("http.status_code", "http.response.status_code"):
        value = source.get(key)
        if isinstance(value, str) and re.fullmatch(r"[1-5][0-9]{2}", value):
            value = int(value)
        if type(value) is int and 100 <= value <= 599:
            result[key] = value
    route = safe_route(source.get("http.route"))
    if route:
        result["http.route"] = route
    if kind == "SERVER":
        evidence = request_evidence or {}
        handler = handler_name(source.get("traceforge.http.handler") or evidence.get("handler"))
        if handler:
            result["traceforge.http.handler"] = handler
        path = evidence.get("path") or path_shape(source.get("url.path") or source.get("http.target"))
        if path and not route:
            result["traceforge.http.path_template"] = path
        if "preflight" in evidence:
            result["traceforge.http.preflight"] = evidence["preflight"]
    if kind == "CLIENT":
        raw_url = source.get("url.full") or source.get("http.url")
        try:
            url = urlsplit(raw_url) if isinstance(raw_url, str) and len(raw_url) <= 8192 else None
            host = (url.hostname if url else None) or source.get("server.address") or source.get("net.peer.name")
            if isinstance(host, str) and len(host) <= 253 and HOST.fullmatch(host.lower()):
                result["server.address"] = host.lower()
            peer = source.get("peer.service")
            if isinstance(peer, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", peer):
                result["peer.service"] = peer
            path = source.get("url.path") or source.get("http.target")
            if url and url.scheme in ("http", "https") and not (url.username or url.password):
                path = url.path
            if isinstance(path, str) and len(path) <= 8192:
                known = external_path(result.get("server.address"), path.split("?", 1)[0].split("#", 1)[0])
                template = known or path_shape(path)
                if template:
                    result["traceforge.http.path_template"] = template
        except ValueError:
            pass
    system = source.get("db.system.name") or source.get("db.system")
    if system == "postgres":
        system = "postgresql"
    if isinstance(system, str) and system in DB_SYSTEMS:
        result["db.system.name"] = system
        verb = source.get("db.operation.name") or source.get("db.operation")
        # The instrumentors may provide only the statement. Retain only a
        # fixed verb, never the statement, table, parameters or command keys.
        if not verb:
            statement = source.get("db.query.text") or source.get("db.statement")
            tokens = statement[:40].lstrip().split(maxsplit=1) if isinstance(statement, str) else ()
            verb = tokens[0] if tokens else None
        if isinstance(verb, str) and verb.upper() in DB_VERBS:
            result["db.operation.name"] = verb.upper()
    event = source.get("asgi.event.type")
    if kind == "INTERNAL" and event in ("http.request", "http.disconnect", "http.response.start", "http.response.body", "http.response.trailers"):
        result["asgi.event.type"] = event
    if product == "apscheduler":
        for key, allowed in {
            "traceforge.job.execution": ("completed", "failed", "cancelled"),
            "traceforge.job.business_outcome": ("completed", "failed"),
            "error.type": ("TimeoutError", "ConnectionError", "ValueError", "RuntimeError", "CancelledError", "Exception"),
        }.items():
            if source.get(key) in allowed:
                result[key] = source[key]
        attempt = source.get("traceforge.job.attempt")
        if type(attempt) is int and 1 <= attempt <= 10000:
            result["traceforge.job.attempt"] = attempt
        result["traceforge.job.system"] = "apscheduler"
        task = source.get("traceforge.job.function")
        if isinstance(task, str) and len(task) <= 64 and re.fullmatch(r"[a-z]+(?:_[a-z]+)*", task) and not PRIVATE_NAME.search(task):
            result["traceforge.job.function"] = task
    if type(source.get("traceforge.http.preflight")) is bool:
        result["traceforge.http.preflight"] = source["traceforge.http.preflight"]
    if static_name(source.get("traceforge.operation.name")):
        result["traceforge.operation.name"] = source["traceforge.operation.name"]
    return result
