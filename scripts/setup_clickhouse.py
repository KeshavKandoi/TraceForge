#!/usr/bin/env python3
"""Provision TraceForge's Lite schema over the ClickHouse HTTP interface."""
import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MIGRATIONS = Path(__file__).resolve().parents[1] / "infrastructure/clickhouse/migrations"
DATABASE = "traceforge"
LEDGER = "traceforge.schema_migrations"
TABLE = "traceforge.otel_traces_lite"
VIEW = "traceforge.otel_traces_lite_read"
SQL_TOKEN = re.compile(
    r"""\s+|--[^\n]*|\#[^\n]*|/\*.*?\*/|"""
    r"""'(?:\\.|''|[^'\\])*'|"(?:\\.|""|[^"\\])*"|`(?:\\.|``|[^`\\])*`|"""
    r"""\$\$.*?\$\$|;|[^\s;'"`]""",
    re.DOTALL,
)


class SetupError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ClickHouse:
    def __init__(self, url, username, password):
        self.url = url
        credentials = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        self.authorization = f"Basic {credentials}"
        self.opener = build_opener(NoRedirect())

    def execute(self, sql, action, **parameters):
        query = urlencode({**parameters, "wait_end_of_query": 1})
        request = Request(
            f"{self.url}?{query}", data=sql.encode("utf-8"),
            headers={"Authorization": self.authorization, "Content-Type": "text/plain; charset=utf-8"},
        )
        try:
            with self.opener.open(request, timeout=60) as response:
                return response.read().decode("utf-8")
        except HTTPError as error:
            # Server error bodies can echo SQL, query parameters or credentials.
            with error:
                code = error.headers.get("X-ClickHouse-Exception-Code", "")
                detail = f", ClickHouse code {code}" if re.fullmatch(r"[0-9]+", code) else ""
                raise SetupError(f"{action} failed (HTTP {error.code}{detail})") from None
        except (URLError, TimeoutError, OSError, UnicodeError):
            raise SetupError(f"{action} failed (connection or response error)") from None


def split_sql(sql):
    """Split migration statements while preserving quoted text and comments."""
    statements = []
    tokens = []
    has_sql = False
    pos = 0
    while pos < len(sql):
        match = SQL_TOKEN.match(sql, pos)
        if not match or (sql.startswith(("/*", "$$"), pos) and len(match[0]) == 1):
            raise SetupError("Unterminated SQL string or comment")
        token = match[0]
        pos = match.end()
        if token == ";":
            if has_sql:
                statements.append("".join(tokens).strip())
            tokens.clear()
            has_sql = False
        else:
            tokens.append(token)
            if not (token.isspace() or token.startswith(("--", "#", "/*"))):
                has_sql = True
    if has_sql:
        statements.append("".join(tokens).strip())
    return statements


def discover(directory):
    migrations = {}
    for path in sorted(directory.glob("*.sql")):
        match = re.fullmatch(r"([0-9]{1,9})_[a-z0-9_]+\.sql", path.name)
        if not match:
            raise SetupError(f"Invalid migration filename {path.name}")
        version = int(match[1])
        if version in migrations:
            raise SetupError(f"Duplicate migration version {version}")
        content = path.read_bytes()
        statements = split_sql(content.decode("utf-8"))
        if not statements:
            raise SetupError(f"Empty migration {path.name}")
        migrations[version] = (path.name, hashlib.sha256(content).hexdigest(), statements)
    if not migrations:
        raise SetupError("No ClickHouse migrations found")
    return dict(sorted(migrations.items()))


def check_history(migrations, rows):
    applied = {}
    for row in rows:
        version = int(row["version"])
        entry = (row["filename"], row["checksum"])
        if version not in migrations or entry != migrations[version][:2]:
            raise SetupError(f"Applied migration {version} differs from the migration files")
        applied[version] = entry
    if any(version not in applied and version < max(applied, default=-1) for version in migrations):
        raise SetupError("A pending migration precedes an applied migration")
    return applied


def apply_migrations(admin, migrations):
    admin.execute(f"CREATE DATABASE IF NOT EXISTS {DATABASE}", "Create database")
    admin.execute(
        f"CREATE TABLE IF NOT EXISTS {LEDGER} ("
        "version UInt32, filename String, checksum String, "
        "applied_at DateTime DEFAULT now()) ENGINE = MergeTree ORDER BY version",
        "Create migration ledger",
    )
    history = admin.execute(f"SELECT DISTINCT version, filename, checksum FROM {LEDGER} FORMAT JSONEachRow",
                            "Read migration ledger")
    applied = check_history(migrations, [json.loads(line) for line in history.splitlines()])
    for version, (filename, checksum, statements) in migrations.items():
        if version in applied:
            continue
        for index, sql in enumerate(statements, 1):
            admin.execute(sql, f"Apply {filename} statement {index}", database=DATABASE)
        admin.execute(
            f"INSERT INTO {LEDGER} (version, filename, checksum) "
            "VALUES ({version:UInt32}, {filename:String}, {checksum:String})",
            f"Record {filename}", param_version=version, param_filename=filename, param_checksum=checksum,
        )
        print(f"Applied {filename}")


def provision_user(admin, name, password, grants):
    digest = hashlib.sha256(password.encode()).hexdigest()
    admin.execute(
        f"CREATE USER IF NOT EXISTS {name} IDENTIFIED WITH sha256_hash BY '{digest}'",
        f"Create {name}",
    )
    for privilege in grants:
        admin.execute(f"GRANT {privilege} TO {name}", f"Grant permissions to {name}")


def verify(admin, reader, writer):
    objects = admin.execute(
        "SELECT name, engine FROM system.tables WHERE database = 'traceforge' "
        "AND name IN ('otel_traces_lite', 'otel_traces_lite_read', 'schema_migrations') FORMAT JSONEachRow",
        "Verify schema",
    )
    engines = {row["name"]: row["engine"] for row in map(json.loads, objects.splitlines())}
    if engines.get("otel_traces_lite_read") != "View" or any(
        not engines.get(name, "").endswith("MergeTree") for name in ("otel_traces_lite", "schema_migrations")
    ):
        raise SetupError("Required tables or view are missing or have unexpected engines")
    reader.execute(f"SELECT * FROM {VIEW} LIMIT 0", "Verify reader access and view schema")
    for client, name, permitted, denied in (
        (reader, "trace_reader", (f"SELECT ON {VIEW}", f"SELECT ON {TABLE}"),
         (f"INSERT ON {TABLE}", f"SELECT ON {LEDGER}", "CREATE TABLE ON traceforge.*")),
        (writer, "trace_ingest", (f"INSERT ON {TABLE}",),
         (f"SELECT ON {TABLE}", f"SELECT ON {VIEW}", f"INSERT ON {LEDGER}", "CREATE TABLE ON traceforge.*")),
    ):
        for grant, expected in [(grant, "1") for grant in permitted] + [(grant, "0") for grant in denied]:
            result = client.execute(f"CHECK GRANT {grant}", f"Verify {name} permissions")
            if result.strip() != expected:
                raise SetupError(f"Unexpected permissions for {name} ({grant})")


def configuration(env):
    names = ("CLICKHOUSE_URL", "CLICKHOUSE_ADMIN_USER", "CLICKHOUSE_ADMIN_PASSWORD",
             "CLICKHOUSE_READER_PASSWORD", "CLICKHOUSE_WRITER_PASSWORD")
    missing = [name for name in names if not env.get(name) or env[name].startswith("replace-with-")]
    if missing:
        raise SetupError("Set " + ", ".join(missing))
    url, admin, admin_password, reader_password, writer_password = (env[name] for name in names)
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise SetupError("Invalid CLICKHOUSE_URL") from None
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or port == 0
            or any(character.isspace() for character in url)):
        raise SetupError("Use a ClickHouse HTTP(S) URL without embedded credentials or options")
    if admin in {"trace_reader", "trace_ingest"} or len({admin_password, reader_password, writer_password}) != 3:
        raise SetupError("Use separate administrator, reader and writer credentials")
    return url, admin, admin_password, reader_password, writer_password


def main():
    url, username, admin_password, reader_password, writer_password = configuration(os.environ)
    migrations = discover(MIGRATIONS)
    admin = ClickHouse(url, username, admin_password)
    admin.execute("SELECT 1", "Connect as administrator")
    apply_migrations(admin, migrations)
    provision_user(admin, "trace_reader", reader_password, (f"SELECT ON {TABLE}", f"SELECT ON {VIEW}"))
    provision_user(admin, "trace_ingest", writer_password, (f"INSERT ON {TABLE}",))
    verify(admin, ClickHouse(url, "trace_reader", reader_password), ClickHouse(url, "trace_ingest", writer_password))
    print("ClickHouse database, migrations and runtime permissions verified")


if __name__ == "__main__":
    try:
        main()
    except (SetupError, OSError, UnicodeError) as error:
        message = str(error) if isinstance(error, SetupError) else "Could not read ClickHouse migration files"
        print(f"ClickHouse setup: {message}", file=sys.stderr)
        sys.exit(1)
