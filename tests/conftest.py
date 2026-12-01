import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "apps/api")]
import setup_clickhouse as setup


@pytest.fixture
def disposable_clickhouse():
    if os.getenv("TRACEFORGE_TEST_CLICKHOUSE") != "1":
        pytest.skip("Disposable Docker test is opt-in")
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
        yield admin, url, password, reader, writer
    finally:
        subprocess.run(["docker", "stop", name], check=True, capture_output=True)


@pytest.fixture
def disposable_postgres():
    """A fresh account store for the HTTPS ingestion test."""
    import psycopg

    name = f"traceforge-account-test-{secrets.token_hex(6)}"
    password = secrets.token_hex(16)
    subprocess.run(
        ["docker", "run", "--rm", "-d", "--name", name, "-p", "127.0.0.1::5432",
         "-e", "POSTGRES_PASSWORD", "postgres:17.5-alpine"],
        env={**os.environ, "POSTGRES_PASSWORD": password}, check=True, capture_output=True,
    )
    try:
        host = subprocess.check_output(["docker", "port", name, "5432/tcp"], text=True).strip()
        url = f"postgresql://postgres:{password}@{host}/postgres"
        for _ in range(30):
            try:
                with psycopg.connect(url, connect_timeout=1):
                    break
            except psycopg.OperationalError:
                time.sleep(1)
        else:
            pytest.fail("Disposable PostgreSQL did not become ready")
        yield url
    finally:
        subprocess.run(["docker", "stop", name], check=True, capture_output=True)
