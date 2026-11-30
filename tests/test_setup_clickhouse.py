import hashlib
import json
import os
import secrets
import shutil
import stat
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


def deployment_env(**overrides):
    return {
        "CLICKHOUSE_URL": "https://clickhouse.example:8443",
        "CLICKHOUSE_ADMIN_USER": "admin",
        "CLICKHOUSE_ADMIN_PASSWORD": "TestAdminSecret123!",
        "CLICKHOUSE_READER_PASSWORD": "TestReaderSecret123!",
        "CLICKHOUSE_WRITER_PASSWORD": "TestWriterSecret123!",
        "TRACEFORGE_TOKEN": "token-" + "a" * 32,
        "TRACEFORGE_INGESTION_KEY": "key-" + "b" * 32,
        "TRACEFORGE_API_URL": "https://backend.example/",
        "TRACEFORGE_INGESTION_ENDPOINT": "https://backend.example/v1/traces",
        "TRACEFORGE_MULTI_USER": "1",
        "DATABASE_URL": "postgresql://account:secret@postgres.example/traceforge?sslmode=require",
        **overrides,
    }


def save_env(path, values):
    path.write_text("".join(f"{key}={json.dumps(value)}\n" for key, value in values.items()))


def test_configuration_rejects_embedded_credentials():
    with pytest.raises(setup.SetupError, match="Invalid CLICKHOUSE_URL") as error:
        setup.configuration(deployment_env(CLICKHOUSE_URL="https://user:secret@clickhouse.example:8443"))
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(("changes", "message"), [
    ({"CLICKHOUSE_ADMIN_USER": ""}, "CLICKHOUSE_ADMIN_USER"),
    ({"DATABASE_URL": ""}, "DATABASE_URL"),
    ({"TRACEFORGE_MODE": "invalid"}, "TRACEFORGE_MODE"),
    ({"TRACEFORGE_INGESTION_ENDPOINT": "https://example.com/health"}, "/v1/traces"),
    ({"TRACEFORGE_SAMPLING_RATIO": "nan"}, "TRACEFORGE_SAMPLING_RATIO"),
])
def test_bad_configuration(changes, message):
    with pytest.raises(setup.SetupError, match=message):
        setup.configuration(deployment_env(**changes))


def test_short_existing_passwords_pass_static_configuration():
    config = setup.configuration(deployment_env(CLICKHOUSE_ADMIN_PASSWORD="short",
                                                   CLICKHOUSE_WRITER_PASSWORD="legacy"))
    assert config["CLICKHOUSE_ADMIN_PASSWORD"] == "short"
    with pytest.raises(setup.SetupError, match="CLICKHOUSE_WRITER_PASSWORD"):
        setup.validate_runtime_password("CLICKHOUSE_WRITER_PASSWORD", config["CLICKHOUSE_WRITER_PASSWORD"])


def test_render_lite_is_independent_of_local_standard_mode():
    config = setup.configuration(deployment_env(TRACEFORGE_MODE="standard", TRACEFORGE_INGESTION_ENDPOINT=""))
    assert config["TRACEFORGE_MODE"] == "lite"
    assert config["TRACEFORGE_INGESTION_ENDPOINT"] == "https://backend.example/v1/traces"


def test_load_env_reports_duplicate_names_without_values(tmp_path):
    path = tmp_path / ".env"
    path.write_text("NAME=some-secret\n# skipped\nexport NAME='another-secret'\n")
    with pytest.raises(setup.SetupError, match=r"NAME \(lines 1, 3\)") as error:
        setup.load_env(path)
    assert "secret" not in str(error.value)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_render_output_allowlists_and_private_permissions(tmp_path):
    value = 'Aa1!###=x"\\some\'value'
    path = tmp_path / ".env"
    save_env(path, deployment_env(CLICKHOUSE_WRITER_PASSWORD=value,
                                  TRACEFORGE_LOCAL_PREVIEW_TOKEN="local-only", PORT="1234"))
    config = setup.configuration(setup.load_env(path))
    setup.write_render_env(tmp_path, config)
    backend = tmp_path / ".env.render.backend"
    frontend = tmp_path / ".env.render.frontend"
    assert stat.S_IMODE(backend.stat().st_mode) == stat.S_IMODE(frontend.stat().st_mode) == 0o600
    backend_values = setup.load_env(backend)
    assert set(backend_values) == set(setup.BACKEND_KEYS) - {"TRACEFORGE_SAMPLING_RATIO"}
    assert backend_values["CLICKHOUSE_WRITER_PASSWORD"] == value
    assert set(setup.load_env(frontend)) == set(setup.FRONTEND_KEYS)
    for exported in (backend, frontend):
        assert config["CLICKHOUSE_ADMIN_PASSWORD"] not in exported.read_text()
        assert "local-only" not in exported.read_text()
    assert "secret" not in frontend.read_text()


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
def test_setup_on_empty_clickhouse_and_repeat(tmp_path):
    image = "clickhouse/clickhouse-server:25.3.6.56"
    name = f"traceforge-setup-test-{secrets.token_hex(6)}"
    password = secrets.token_hex(3)
    reader, writer = ("Aa1!" + secrets.token_hex(24) for _ in range(2))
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
        script = tmp_path / "scripts" / "setup_clickhouse.py"
        script.parent.mkdir()
        shutil.copyfile(setup.__file__, script)
        shutil.copytree(setup.MIGRATIONS, tmp_path / setup.MIGRATIONS.relative_to(setup.ROOT))
        values = deployment_env(CLICKHOUSE_URL=url, CLICKHOUSE_ADMIN_USER="provisioner",
                                CLICKHOUSE_ADMIN_PASSWORD=password,
                                CLICKHOUSE_READER_PASSWORD=reader, CLICKHOUSE_WRITER_PASSWORD=writer)
        save_env(tmp_path / ".env", values)
        command = [sys.executable, str(script)]

        def run_setup(*options):
            return subprocess.run([*command, *options], capture_output=True, text=True, cwd=tmp_path.parent)

        save_env(tmp_path / ".env", {**values, "CLICKHOUSE_ADMIN_PASSWORD": "incorrect"})
        denied = run_setup("--sync-passwords")
        assert denied.returncode == 1
        assert "Connect as administrator failed" in denied.stderr
        assert "incorrect" not in denied.stderr

        save_env(tmp_path / ".env", {**values, "CLICKHOUSE_WRITER_PASSWORD": "weak"})
        weak = run_setup("--sync-passwords")
        assert weak.returncode == 1
        assert "CLICKHOUSE_WRITER_PASSWORD needs" in weak.stderr
        assert admin.execute("EXISTS DATABASE traceforge", "Check empty server").strip() == "0"
        assert not (tmp_path / ".env.render.backend").exists()

        save_env(tmp_path / ".env", values)
        first = run_setup("--sync-passwords")
        assert first.returncode == 0, first.stderr
        assert "Applied 001_lite_traces.sql" in first.stdout
        setup.ClickHouse(url, "trace_ingest", writer).execute(
            f"INSERT INTO {setup.TABLE} (Timestamp, TraceId, SpanId) VALUES (now64(9), 'test', 'span')",
            "Insert test span",
        )
        backend = tmp_path / ".env.render.backend"
        original_output = backend.read_bytes()
        save_env(tmp_path / ".env", {**values, "CLICKHOUSE_WRITER_PASSWORD": "weak"})
        weak_rotation = run_setup("--sync-passwords")
        assert weak_rotation.returncode == 1
        assert "CLICKHOUSE_WRITER_PASSWORD needs" in weak_rotation.stderr
        assert backend.read_bytes() == original_output

        legacy = "legacy"
        digest = hashlib.sha256(legacy.encode()).hexdigest()
        admin.execute(f"ALTER USER trace_ingest IDENTIFIED WITH sha256_hash BY '{digest}'", "Set legacy fixture")
        save_env(tmp_path / ".env", {**values, "CLICKHOUSE_WRITER_PASSWORD": legacy})
        legacy_run = run_setup("--sync-passwords")
        assert legacy_run.returncode == 0, legacy_run.stderr
        assert setup.load_env(backend)["CLICKHOUSE_WRITER_PASSWORD"] == legacy
        original_output = backend.read_bytes()
        new_reader, new_writer = ("Aa2!" + secrets.token_hex(24) for _ in range(2))
        save_env(tmp_path / ".env", {**values, "CLICKHOUSE_READER_PASSWORD": new_reader,
                                    "CLICKHOUSE_WRITER_PASSWORD": new_writer})
        refused = run_setup()
        assert refused.returncode == 1
        assert "--sync-passwords" in refused.stderr
        assert backend.read_bytes() == original_output
        second = run_setup("--sync-passwords")
        assert second.returncode == 0, second.stderr
        assert "Applied " not in second.stdout
        assert setup.load_env(backend)["CLICKHOUSE_WRITER_PASSWORD"] == new_writer
        assert run_setup("--sync-passwords").returncode == 0
        for user, old_password in (("trace_reader", reader), ("trace_ingest", legacy)):
            with pytest.raises(setup.RequestError) as error:
                setup.ClickHouse(url, user, old_password).execute("SELECT 1", "Old password")
            assert error.value.authentication_failed
        ledger = admin.execute(f"SELECT version, count() AS entries FROM {setup.LEDGER} "
                               "GROUP BY version FORMAT JSONEachRow", "Check migration ledger")
        assert {row["version"]: int(row["entries"]) for row in map(json.loads, ledger.splitlines())} == {
            version: 1 for version in setup.discover(setup.MIGRATIONS)
        }
        assert setup.ClickHouse(url, "trace_reader", new_reader).execute(
            f"SELECT TraceId FROM {setup.VIEW}", "Read retained test span"
        ).strip() == "test"
    finally:
        subprocess.run(["docker", "stop", name], check=True, capture_output=True)
