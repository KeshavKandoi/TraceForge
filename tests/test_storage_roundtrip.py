"""Local integration. Start only disposable containers, never read project secrets or mounted data."""
from pathlib import Path
import os
import secrets
import subprocess
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app
from test_tinybird import spans
from test_signals import packet

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.getenv("TF_TEST_STORAGE_ROUNDTRIP") != "1", reason="Disposable Docker stack only")


def docker(*args, env=None):
    return subprocess.check_output(["docker", *args], text=True, timeout=35, env=env,
                                   stderr=subprocess.DEVNULL).strip()


def port(name, private):
    addr = docker("port", name, str(private)+"/tcp").splitlines()[0]
    assert addr.startswith("127.0.0.1:")
    return "http://" + addr


def test_disposable_stack(monkeypatch):
    import setup_clickhouse
    import yaml
    compose = yaml.safe_load((ROOT/"docker-compose.yml").read_text())["services"]
    name = "tf-isolated-" + secrets.token_hex(5)
    key = secrets.token_hex(26)
    token = secrets.token_hex(27)
    env = dict(os.environ, CLICKHOUSE_USER="trace_writer", CLICKHOUSE_DB="traceforge",
               CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT="1", TRACE_RETENTION="168h",
               CLICKHOUSE_PASSWORD=secrets.token_hex(24), CLICKHOUSE_READER_PASSWORD=secrets.token_hex(25),
               CLICKHOUSE_WRITER_PASSWORD=secrets.token_hex(25))
    handles = []
    docker("network","create",name)
    try:
        def start(service, alias, target, variables, *args):
            image = docker("image", "inspect", compose[service]["image"], "--format", "{{.Id}}")
            opts = ["--publish", f"127.0.0.1::{target}"]
            for var in variables:
                opts.extend(["-e", var])
            container = docker("run","-d","--rm","--pull=never","--name",name+"-"+alias,
                               "--network",name,"--network-alias",alias,*opts,*args[:args.index("--")],
                               image,*args[args.index("--")+1:],env=env)
            handles.append(container)
            return port(container,target)
        db = start("clickhouse","clickhouse",8123,["CLICKHOUSE_USER","CLICKHOUSE_DB","CLICKHOUSE_PASSWORD","CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT","CLICKHOUSE_READER_PASSWORD","CLICKHOUSE_WRITER_PASSWORD"],
                   "-v",str(ROOT/"infrastructure/clickhouse/reader.sh")+":/docker-entrypoint-initdb.d/reader.sh:ro",
                   "-v",str(ROOT/"infrastructure/clickhouse/migrations/002_signals.sql")+":/etc/traceforge/002_signals.sql:ro","--")
        admin = setup_clickhouse.ClickHouse(db,env["CLICKHOUSE_USER"],env["CLICKHOUSE_PASSWORD"])
        for _ in range(40):
            try:
                admin.execute("SELECT count() FROM traceforge.tf_signals","Signals ready")
                break
            except setup_clickhouse.SetupError:
                time.sleep(1)
        else:
            pytest.fail("Disposable server did not initialize signal storage")
        setup_clickhouse.apply_migrations(admin, setup_clickhouse.discover(setup_clickhouse.MIGRATIONS))
        admin.execute("GRANT INSERT ON traceforge.otel_traces_lite TO trace_ingest", "Fixture trace writer")
        collector = start("collector","collector",4318,["CLICKHOUSE_PASSWORD","TRACE_RETENTION"],
                        "-v",str(ROOT/"infrastructure/collector/collector.yaml")+":/etc/otelcol/collector.yaml:ro",
                        "--","--config=/etc/otelcol/collector.yaml")
        for _ in range(40):
            try:
                admin.execute("SELECT count() FROM traceforge.otel_traces","Collector schema")
                break
            except setup_clickhouse.SetupError:
                time.sleep(1)
        else:
            pytest.fail("Collector did not provision standard traces")
        for k in ("CLICKHOUSE_READER_PASSWORD","CLICKHOUSE_WRITER_PASSWORD"):
            monkeypatch.setenv(k,env[k])
        for k,v in dict(TRACEFORGE_MULTI_USER="0", TRACEFORGE_TOKEN=token,TRACEFORGE_INGESTION_KEY=key,
                        TELEMETRY_STORAGE_BACKEND="clickhouse",CLICKHOUSE_URL=db,
                        TRACEFORGE_COLLECTOR_URL=collector,CLICKHOUSE_DATABASE="traceforge",
                        CLICKHOUSE_READER_USER="trace_reader",CLICKHOUSE_WRITER_USER="trace_ingest").items():
            monkeypatch.setenv(k,v)
        headers={"authorization":"Bearer "+key,"content-type":"application/x-protobuf"}
        for mode in ("standard","lite"):
            monkeypatch.setenv("TRACEFORGE_MODE",mode)
            with TestClient(app) as client:
                client.headers["authorization"]="Bearer "+token
                for name_,body in [("traces",spans()),("logs",packet("logs")),("metrics",packet("metrics"))]:
                    response=client.post("/v1/"+name_,headers=headers,content=body)
                    assert response.status_code==200, (mode,name_,response.status_code)
                for _ in range(40):
                    response=client.get("/api/v1/traces/"+"61"*16)
                    if response.status_code==200:
                        break
                    time.sleep(.25)
                assert response.status_code==200, (mode,response.status_code)
                assert client.get("/api/v1/signals").json()["items"]
                assert client.get("/api/v1/overview").status_code==200
                assert client.get("/api/v1/services/graph").status_code==200
                if mode=="lite" and os.getenv("TF_MIX_SECONDS"):
                    import json
                    from scripts.load_mix import traffic
                    seconds=int(os.environ["TF_MIX_SECONDS"])
                    assert 15<=seconds<=180
                    result=traffic(client,headers,"Disposable Docker ClickHouse Lite, local ASGI, measured API RSS excludes DB",seconds)
                    (ROOT/"docs/validation/clickhouse-sustained.json").write_text(json.dumps(result,indent=2)+"\n")
                    assert all(label.endswith("_200") for label in result["statuses"])
    finally:
        for handle in reversed(handles):
            subprocess.run(["docker","rm","-f",handle],capture_output=True,timeout=10)
        docker("network","rm",name)
