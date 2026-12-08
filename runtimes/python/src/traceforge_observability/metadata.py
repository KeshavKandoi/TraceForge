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
    (r"/(?:user|graphql|installation/repositories)", None),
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


def safe_attributes(source, kind, product):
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
    elif kind == "SERVER" and any(source.get(key) == "/" for key in ("url.path", "http.target")):
        result["traceforge.http.path_template"] = "/"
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
            if result.get("server.address") == "api.github.com" and isinstance(path, str) and len(path) <= 8192:
                template = github_path(path.split("?", 1)[0].split("#", 1)[0])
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
    if product == "apscheduler":
        result["traceforge.job.system"] = "apscheduler"
        task = source.get("traceforge.job.function")
        if isinstance(task, str) and len(task) <= 64 and re.fullmatch(r"[a-z]+(?:_[a-z]+)*", task) and not PRIVATE_NAME.search(task):
            result["traceforge.job.function"] = task
    if source.get("traceforge.http.preflight") is True:
        result["traceforge.http.preflight"] = True
    return result
