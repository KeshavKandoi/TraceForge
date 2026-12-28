#!/usr/bin/env python3
"""Provision TraceForge's Lite schema over the ClickHouse HTTP interface."""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
import stat
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "infrastructure/clickhouse/migrations"
DATABASE = "traceforge"
LEDGER = "traceforge.schema_migrations"
TABLE = "traceforge.otel_traces_lite"
VIEW = "traceforge.otel_traces_lite_read"
SIGNALS = "traceforge.tf_signals"
SQL_TOKEN = re.compile(
    r"""\s+|--[^\n]*|\#[^\n]*|/\*.*?\*/|"""
    r"""'(?:\\.|''|[^'\\])*'|"(?:\\.|""|[^"\\])*"|`(?:\\.|``|[^`\\])*`|"""
    r"""\$\$.*?\$\$|;|[^\s;'"`]""",
    re.DOTALL,
)


class SetupError(Exception):
    pass


class RequestError(SetupError):
    def __init__(self, message, code):
        super().__init__(message)
        self.authentication_failed = code == "516"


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
                raise RequestError(f"{action} failed (HTTP {error.code}{detail})", code) from None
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


def password_action(admin, client, name, *, sync_passwords):
    exists = admin.execute(
        "SELECT count() FROM system.users WHERE name = {name:String}",
        f"Check whether {name} exists", param_name=name,
    ).strip()
    if exists == "0":
        return "CREATE"
    try:
        client.execute("SELECT 1", f"Authenticate {name}")
    except RequestError as error:
        if not error.authentication_failed:
            raise
        if not sync_passwords:
            raise SetupError(f"{name} credentials do not match .env. Use --sync-passwords to rotate them") from None
        return "ALTER"
    return None


def validate_runtime_password(key, password):
    classes = sum(bool(re.search(pattern, password)) for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^\w\s]"))
    if (password.startswith("replace-with-") or len(password) < 16 or classes < 3
            or any(character.isspace() for character in password)):
        raise SetupError(f"{key} needs at least 16 characters and three of lowercase, uppercase, digits and symbols, with no whitespace")


def provision_user(admin, client, name, password, grants, action):
    if action:
        digest = hashlib.sha256(password.encode()).hexdigest()
        admin.execute(f"{action} USER {name} IDENTIFIED WITH sha256_hash BY '{digest}'",
                      f"Set {name} password")
        client.execute("SELECT 1", f"Authenticate {name} after provisioning")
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
        (reader, "trace_reader", (f"SELECT ON {VIEW}", f"SELECT ON {TABLE}", f"SELECT ON {SIGNALS}"),
         (f"INSERT ON {TABLE}", f"SELECT ON {LEDGER}", "CREATE TABLE ON traceforge.*")),
        (writer, "trace_ingest", (f"INSERT ON {TABLE}", f"INSERT ON {SIGNALS}"),
         (f"SELECT ON {TABLE}", f"SELECT ON {VIEW}", f"INSERT ON {LEDGER}", "CREATE TABLE ON traceforge.*")),
    ):
        for grant, expected in [(grant, "1") for grant in permitted] + [(grant, "0") for grant in denied]:
            result = client.execute(f"CHECK GRANT {grant}", f"Verify {name} permissions")
            if result.strip() != expected:
                raise SetupError(f"Unexpected permissions for {name} ({grant})")


BACKEND_KEYS = (
    "TRACEFORGE_MODE", "TRACEFORGE_MULTI_USER", "TRACEFORGE_TOKEN", "TRACEFORGE_INGESTION_KEY",
    "DATABASE_URL", "CLICKHOUSE_URL", "CLICKHOUSE_DATABASE", "CLICKHOUSE_READER_USER",
    "CLICKHOUSE_READER_PASSWORD", "CLICKHOUSE_WRITER_USER", "CLICKHOUSE_WRITER_PASSWORD",
    "TRACEFORGE_SAMPLING_RATIO", "TRACEFORGE_INGESTION_DIAGNOSTICS",
)
FRONTEND_KEYS = ("TRACEFORGE_API_URL", "TRACEFORGE_INGESTION_ENDPOINT", "TRACEFORGE_MULTI_USER")
ADMIN_KEYS = ("CLICKHOUSE_ADMIN_USER", "CLICKHOUSE_ADMIN_PASSWORD")
PASSWORD_KEYS = ("CLICKHOUSE_READER_PASSWORD", "CLICKHOUSE_WRITER_PASSWORD")


def load_env(path):
    # Refuse symlinks and read only regular files. Restrict the actual file before reading.
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, encoding="utf-8-sig") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise SetupError("Root .env must be a regular file")
        os.fchmod(stream.fileno(), 0o600)
        lines = stream.readlines()
    values, locations, duplicates = {}, {}, {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)", line)
        if not match:
            raise SetupError(f"Invalid .env assignment on line {number}")
        key, raw = match.groups()
        if key in locations:
            duplicates.setdefault(key, [locations[key]]).append(number)
        locations[key] = number
        if raw.startswith('"'):
            try:
                value, end = json.JSONDecoder().raw_decode(raw)
            except ValueError:
                raise SetupError(f"Invalid double-quoted .env value on line {number}") from None
            tail = raw[end:].strip()
        elif raw.startswith("'"):
            value, separator, tail = raw[1:].partition("'")
            if not separator:
                raise SetupError(f"Unterminated .env quote on line {number}")
            tail = tail.strip()
        else:
            value = "" if raw.startswith("#") else re.split(r"\s+#", raw, maxsplit=1)[0].rstrip()
            tail = ""
        if (tail and not tail.startswith("#")) or any(ord(character) < 32 for character in value):
            raise SetupError(f"Invalid .env value on line {number}")
        values[key] = value
    if duplicates:
        details = ", ".join(f"{key} (lines {', '.join(map(str, numbers))})" for key, numbers in duplicates.items())
        raise SetupError(f"Duplicate .env variables: {details}")
    return values


def checked_url(value, name, schemes, *, credentials=False, query=False):
    try:
        url = urlsplit(value)
        port = url.port
        if (url.scheme in schemes and url.hostname and port != 0 and not url.fragment
                and (query or not url.query) and (credentials or url.username is None)
                and not any(character.isspace() for character in value)):
            return url
    except ValueError:
        pass
    raise SetupError(f"Invalid {name}")


def configuration(env):
    required = (
        *ADMIN_KEYS, "CLICKHOUSE_URL", *PASSWORD_KEYS, "TRACEFORGE_TOKEN",
        "TRACEFORGE_INGESTION_KEY", "TRACEFORGE_API_URL",
    )
    if env.get("TRACEFORGE_MULTI_USER", "0") == "1":
        required += ("DATABASE_URL",)
    credential_keys = {"CLICKHOUSE_ADMIN_PASSWORD", *PASSWORD_KEYS}
    missing = [
        key for key in required
        if not env.get(key) or (key not in credential_keys and env[key].startswith("replace-with-"))
    ]
    if missing:
        raise SetupError("Set these variables in root .env: " + ", ".join(missing))
    admin = env["CLICKHOUSE_ADMIN_USER"]
    if admin in {"trace_reader", "trace_ingest"} or ":" in admin or len({
        env["CLICKHOUSE_ADMIN_PASSWORD"], *(env[key] for key in PASSWORD_KEYS)
    }) != 3:
        raise SetupError("Use separate administrator, reader and writer credentials")
    token, key = env["TRACEFORGE_TOKEN"], env["TRACEFORGE_INGESTION_KEY"]
    if min(len(token), len(key)) < 32 or token == key or any(character.isspace() for character in token + key):
        raise SetupError("Use distinct 32-character or longer values for TRACEFORGE_TOKEN and TRACEFORGE_INGESTION_KEY")
    clickhouse = checked_url(env["CLICKHOUSE_URL"], "CLICKHOUSE_URL", {"http", "https"})
    if clickhouse.scheme == "http" and clickhouse.hostname not in {"localhost", "127.0.0.1", "clickhouse"}:
        raise SetupError("Use HTTPS for a remote CLICKHOUSE_URL")
    api_url = env["TRACEFORGE_API_URL"].rstrip("/")
    endpoint = env.get("TRACEFORGE_INGESTION_ENDPOINT") or f"{api_url}/v1/traces"
    api = checked_url(api_url, "TRACEFORGE_API_URL", {"https"})
    ingestion = checked_url(endpoint, "TRACEFORGE_INGESTION_ENDPOINT", {"https"})
    if api.path not in {"", "/"} or ingestion.path != "/v1/traces":
        raise SetupError("Set TRACEFORGE_API_URL to the backend origin and TRACEFORGE_INGESTION_ENDPOINT to its /v1/traces URL")
    if env.get("TRACEFORGE_MULTI_USER", "0") not in {"0", "1"}:
        raise SetupError("TRACEFORGE_MULTI_USER must be 0 or 1")
    if env.get("TRACEFORGE_MULTI_USER") == "1":
        database = checked_url(env["DATABASE_URL"], "DATABASE_URL", {"postgres", "postgresql"},
                               credentials=True, query=True)
        if database.path in {"", "/"}:
            raise SetupError("DATABASE_URL must include the PostgreSQL database name")
    defaults = {
        "CLICKHOUSE_DATABASE": DATABASE,
        "CLICKHOUSE_READER_USER": "trace_reader", "CLICKHOUSE_WRITER_USER": "trace_ingest",
    }
    for name, value in defaults.items():
        if env.get(name, value) != value:
            raise SetupError(f"Set {name}={value} for this deployment")
    if env.get("TRACEFORGE_MODE", "standard") not in {"standard", "lite"}:
        raise SetupError("TRACEFORGE_MODE must be standard or lite")
    if env.get("TRACEFORGE_SAMPLING_RATIO"):
        try:
            if not 0 <= float(env["TRACEFORGE_SAMPLING_RATIO"]) <= 1:
                raise ValueError
        except ValueError:
            raise SetupError("TRACEFORGE_SAMPLING_RATIO must be between 0 and 1") from None
    return {**env, **defaults, "TRACEFORGE_MULTI_USER": env.get("TRACEFORGE_MULTI_USER", "0"),
            "TRACEFORGE_MODE": "lite", "TRACEFORGE_API_URL": api_url,
            "TRACEFORGE_INGESTION_ENDPOINT": endpoint}


def write_render_env(root, config):
    for filename, keys in ((".env.render.backend", BACKEND_KEYS), (".env.render.frontend", FRONTEND_KEYS)):
        lines = [
            f"{key}={json.dumps(config[key], ensure_ascii=False)}\n" for key in keys
            if config.get(key) and (key != "DATABASE_URL" or config["TRACEFORGE_MULTI_USER"] == "1")
        ]
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.writelines(lines)
                stream.close()
                os.replace(temporary, root / filename)
            finally:
                temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync-passwords", action="store_true",
                        help="Rotate existing runtime passwords that differ from root .env")
    arguments = parser.parse_args()
    config = configuration(load_env(ROOT / ".env"))
    migrations = discover(MIGRATIONS)
    url = config["CLICKHOUSE_URL"]
    admin = ClickHouse(url, config["CLICKHOUSE_ADMIN_USER"], config["CLICKHOUSE_ADMIN_PASSWORD"])
    reader = ClickHouse(url, "trace_reader", config["CLICKHOUSE_READER_PASSWORD"])
    writer = ClickHouse(url, "trace_ingest", config["CLICKHOUSE_WRITER_PASSWORD"])
    admin.execute("SELECT 1", "Connect as administrator")
    runtime_users = (
        (reader, "trace_reader", "CLICKHOUSE_READER_PASSWORD", (f"SELECT ON {TABLE}", f"SELECT ON {VIEW}", f"SELECT ON {SIGNALS}")),
        (writer, "trace_ingest", "CLICKHOUSE_WRITER_PASSWORD", (f"INSERT ON {TABLE}", f"INSERT ON {SIGNALS}")),
    )
    actions = []
    for client, name, key, grants in runtime_users:
        action = password_action(admin, client, name, sync_passwords=arguments.sync_passwords)
        if action:
            validate_runtime_password(key, config[key])
        actions.append((client, name, config[key], grants, action))
    apply_migrations(admin, migrations)
    for client, name, password, grants, action in actions:
        provision_user(admin, client, name, password, grants, action)
    verify(admin, reader, writer)
    write_render_env(ROOT, config)
    print("ClickHouse verified. Generated .env.render.backend and .env.render.frontend.")


if __name__ == "__main__":
    try:
        main()
    except (SetupError, OSError, UnicodeError) as error:
        message = str(error) if isinstance(error, SetupError) else "Could not read or write setup files"
        print(f"ClickHouse setup: {message}", file=sys.stderr)
        sys.exit(1)
