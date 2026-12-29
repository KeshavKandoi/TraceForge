"""Tests for Python AST/control-flow automatic repair generation and rejections."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
from repair import propose


def test_http_client_timeouts():
    for src in (
        'import requests\nrequests.post("https://example.invalid")\n',
        'import httpx\nhttpx.get("https://example.invalid")\n',
        'import urllib.request\nurllib.request.urlopen("https://example.invalid")\n',
    ):
        res = propose(src, "client.py", 2, 5)
        assert res is not None and "timeout=5" in res["proposed"]
        assert res["evidence_rule"] == "http.missing_timeout"
        assert res["syntax_valid"] is True
        # Already configured -> reject
        assert propose(src.replace(res["original"], res["proposed"]), "client.py", 2, 5) is None


def test_database_connection_release_and_escape_rejection():
    src = (
        "import psycopg\n"
        "def query_user(dsn):\n"
        "    conn = psycopg.connect(dsn)\n"
        "    cur = conn.execute('SELECT 1')\n"
        "    return cur.fetchall()\n"
    )
    res = propose(src, "db.py", 3, 5)
    assert res is not None
    assert res["pattern"] == "python.db_connection_release"
    assert "with psycopg.connect(dsn) as conn:" in res["proposed"]
    # Reject if connection handle escapes function
    escaping = (
        "import psycopg\n"
        "def open_conn(dsn):\n"
        "    conn = psycopg.connect(dsn)\n"
        "    return conn\n"
    )
    assert propose(escaping, "db.py", 3, 5) is None


def test_async_client_cleanup_and_escape_rejection():
    src = (
        "import httpx\n"
        "async def fetch_data(url):\n"
        "    client = httpx.AsyncClient()\n"
        "    resp = await client.get(url)\n"
        "    return resp.status_code\n"
    )
    res = propose(src, "async_client.py", 3, 5)
    assert res is not None
    assert res["pattern"] == "python.async_client_cleanup"
    assert "async with httpx.AsyncClient() as client:" in res["proposed"]
    # Reject if client escapes
    escaping = (
        "import httpx\n"
        "async def make_client():\n"
        "    client = httpx.AsyncClient()\n"
        "    return client\n"
    )
    assert propose(escaping, "async_client.py", 3, 5) is None


def test_retry_config_cap_and_bare_except():
    retry_src = "from urllib3.util import Retry\npolicy = Retry(total=12)\n"
    res = propose(retry_src, "http_retry.py", 2, 5)
    assert res is not None
    assert res["pattern"] == "python.bounded_retry"
    assert "total=3" in res["proposed"] and "backoff_factor=0.5" in res["proposed"]
    # Already bounded -> reject
    assert propose("from urllib3.util import Retry\npolicy = Retry(total=3, backoff_factor=0.5)\n", "http_retry.py", 2, 5) is None

    bare_src = "def parse():\n    try:\n        return 1\n    except:\n        return 0\n"
    bare_res = propose(bare_src, "parser.py", 4, 5)
    assert bare_res is not None
    assert bare_res["pattern"] == "python.bare_except_fix"
    assert "except Exception:" in bare_res["proposed"]
    # Shadowed Exception -> reject
    assert propose("def parse(Exception):\n    try:\n        return 1\n    except:\n        return 0\n", "parser.py", 4, 5) is None


def test_sqlite_close_on_success_and_error(monkeypatch):
    import sqlite3
    import pytest
    source = "import sqlite3\ndef check(sql):\n    db = sqlite3.connect(':memory:')\n    result = db.execute(sql).fetchone()\n    return result\n"
    change = propose(source, "client.py", 3, 2)
    assert change and "finally:" in change["proposed"]
    fixed = source.replace(change["original"], change["proposed"])
    handles = []
    connect = sqlite3.connect

    def record(*args):
        handles.append(connect(*args))
        return handles[-1]

    monkeypatch.setattr(sqlite3, "connect", record)
    scope = {}
    exec(fixed, scope)  # This test owns this constant in-memory fixture.
    assert scope["check"]("SELECT 1") == (1,)
    with pytest.raises(sqlite3.OperationalError):
        scope["check"]("SELECT * FROM missing")
    for conn in handles:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")
