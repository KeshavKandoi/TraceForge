import json
import os
import secrets
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import setup_clickhouse as setup


def test_sql_splits_only_statement_delimiters():
    assert setup.split_sql("/* ; */ SELECT 'a;''b', `col;name`; -- ;\nSELECT $$x;y$$; # end") == [
        "/* ; */ SELECT 'a;''b', `col;name`", "-- ;\nSELECT $$x;y$$",
    ]
    with pytest.raises(setup.SetupError, match="Unterminated"):
        setup.split_sql("SELECT 'abc")


def test_discovery_sorts_numeric_versions_and_rejects_duplicates(tmp_path):
    for name in ("10_second.sql", "02_first.sql"):
        (tmp_path / name).write_text("SELECT 1;")
    assert list(setup.discover(tmp_path)) == [2, 10]
    (tmp_path / "002_duplicate.sql").write_text("SELECT 1;")
    with pytest.raises(setup.SetupError, match="Duplicate"):
        setup.discover(tmp_path)


def test_history_rejects_changed_and_out_of_order_migrations():
    migrations = {1: ("001_first.sql", "one", []), 2: ("002_second.sql", "two", [])}
    with pytest.raises(setup.SetupError, match="differs"):
        setup.check_history(migrations, [{"version": 1, "filename": "001_first.sql", "checksum": "changed"}])
    with pytest.raises(setup.SetupError, match="precedes"):
        setup.check_history(migrations, [{"version": 2, "filename": "002_second.sql", "checksum": "two"}])


def test_configuration_rejects_embedded_credentials():
    env = dict(CLICKHOUSE_URL="https://user:secret@clickhouse.example:8443",
               CLICKHOUSE_ADMIN_USER="admin", CLICKHOUSE_ADMIN_PASSWORD="admin-secret",
               CLICKHOUSE_READER_PASSWORD="reader-secret", CLICKHOUSE_WRITER_PASSWORD="writer-secret")
    with pytest.raises(setup.SetupError, match="without embedded credentials") as error:
        setup.configuration(env)
    assert "secret" not in str(error.value)


def test_http_errors_omit_server_body_and_password(monkeypatch):
    client = setup.ClickHouse("https://clickhouse.example:8443", "admin", "admin-secret")

    def fail(request, timeout):
        assert "admin-secret" not in request.full_url
        raise HTTPError(request.full_url, 403, "Forbidden",
                        {"X-ClickHouse-Exception-Code": "497"}, BytesIO(b"admin-secret"))

    monkeypatch.setattr(client.opener, "open", fail)
    with pytest.raises(setup.SetupError, match=r"HTTP 403, ClickHouse code 497") as error:
        client.execute("SELECT 1", "Connect")
    assert "admin-secret" not in str(error.value)
    assert error.value.__suppress_context__


@pytest.mark.skipif(os.getenv("TRACEFORGE_TEST_CLICKHOUSE") != "1", reason="Disposable Docker test is opt-in")
def test_setup_on_empty_clickhouse_and_repeat():
    image = "clickhouse/clickhouse-server:25.3.6.56"
    name = f"traceforge-setup-test-{secrets.token_hex(6)}"
    password, reader, writer = (secrets.token_hex(24) for _ in range(3))
    docker_env = {**os.environ, "CLICKHOUSE_PASSWORD": password}
    subprocess.run(
        ["docker", "run", "--rm", "-d", "--name", name, "-p", "127.0.0.1::8123",
         "-e", "CLICKHOUSE_USER=provisioner", "-e", "CLICKHOUSE_PASSWORD",
         "-e", "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1", image],
        env=docker_env, check=True, capture_output=True,
    )
    try:
        host = subprocess.check_output(["docker", "port", name, "8123/tcp"], text=True).strip()
        url = f"http://{host}"
        admin = setup.ClickHouse(url, "provisioner", password)
        for _ in range(40):
            try:
                assert admin.execute("SELECT 1", "Connect").strip() == "1"
                break
            except setup.SetupError:
                time.sleep(1)
        else:
            pytest.fail("Disposable ClickHouse did not become ready")
        assert admin.execute("EXISTS DATABASE traceforge", "Check empty server").strip() == "0"
        env = {**os.environ, "CLICKHOUSE_URL": url, "CLICKHOUSE_ADMIN_USER": "provisioner",
               "CLICKHOUSE_ADMIN_PASSWORD": password, "CLICKHOUSE_READER_PASSWORD": reader,
               "CLICKHOUSE_WRITER_PASSWORD": writer}
        command = [sys.executable, str(Path(setup.__file__))]
        first = subprocess.run(command, env=env, capture_output=True, text=True)
        assert first.returncode == 0, first.stderr
        assert "Applied 001_lite_traces.sql" in first.stdout
        setup.ClickHouse(url, "trace_ingest", writer).execute(
            f"INSERT INTO {setup.TABLE} (Timestamp, TraceId, SpanId) VALUES (now64(9), 'test', 'span')",
            "Insert test span",
        )
        second = subprocess.run(command, env=env, capture_output=True, text=True)
        assert second.returncode == 0, second.stderr
        assert "Applied " not in second.stdout
        ledger = admin.execute(f"SELECT version, count() AS entries FROM {setup.LEDGER} "
                               "GROUP BY version FORMAT JSONEachRow", "Check migration ledger")
        assert {row["version"]: int(row["entries"]) for row in map(json.loads, ledger.splitlines())} == {
            version: 1 for version in setup.discover(setup.MIGRATIONS)
        }
        assert setup.ClickHouse(url, "trace_reader", reader).execute(
            f"SELECT TraceId FROM {setup.VIEW}", "Read retained test span"
        ).strip() == "test"
    finally:
        subprocess.run(["docker", "stop", name], check=True, capture_output=True)
