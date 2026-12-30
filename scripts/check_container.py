"""Build the reviewed Dockerfile and measure one local, storage-independent API path."""
from pathlib import Path
import subprocess
import secrets
import json
import time
import os
import urllib.request


def docker(*args, env=None):
    return subprocess.check_output(["docker", *args],text=True,env=env,timeout=120).strip()


def run():
    env = {k:v for k,v in os.environ.items() if not k.lower().endswith(("_proxy","_secret","_password","_key","_token","_url"))}
    image="tf-tinybird:check-"+secrets.token_hex(8)
    os.chdir(Path(__file__).resolve().parents[1])
    docker("build","-q","-f","apps/api/Dockerfile.tinybird","-t",image,".")
    overrides=dict(TRACEFORGE_TOKEN=secrets.token_hex(32), TRACEFORGE_INGESTION_KEY=secrets.token_hex(32),
                   TINYBIRD_READ_TOKEN=secrets.token_hex(32),TINYBIRD_WRITE_TOKEN=secrets.token_hex(32),
                   TELEMETRY_STORAGE_BACKEND="tinybird",TRACEFORGE_MULTI_USER="0",TRACEFORGE_LOW_MEMORY_MODE="1")
    env.update(overrides)
    keys=list(overrides)
    name="tf-offline-"+secrets.token_hex(6)
    docker("run","--pull=never","-d","--name",name,"--memory=512m","--cpus=.1","--cap-drop=ALL",
           "-p","127.0.0.1::8000",*[arg for key in keys for arg in ("-e",key)],image,env=env)
    try:
        def origin():
            port = docker("port", name, "8000/tcp").split(":")[-1]
            if not port.isdigit():
                raise ValueError("Missing local port")
            return "http://127.0.0.1:"+port
        base=origin()
        port=base.rsplit(":",1)[-1]
        local=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        start=time.monotonic()
        for _ in range(105):
            try:
                with local.open(base+"/health/live",timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                if _ % 10 == 0 and docker("inspect","-f","{{.State.Running}}",name) == "false":
                    raise RuntimeError("Container stopped before becoming ready")
                time.sleep(.25)
        else:
            import sys
            print("No local liveness response", file=sys.stderr)
            raise RuntimeError("No local health response")
        startup=time.monotonic()-start
        args=["k6","run","--quiet","--no-usage-report","scripts/acceptance_local.js"]
        env.update(LOCAL_PORT=port,LOCAL_SESSION=overrides["TRACEFORGE_TOKEN"],K6_NO_USAGE_REPORT="true",NO_PROXY="127.0.0.1")
        stats=json.loads(subprocess.check_output(args,env=env,text=True,timeout=40))
        if stats["checks"]["rate"] != 1:
            raise ValueError("Unexpected API responses")
        memory=int(docker("exec",name,"cat","/sys/fs/cgroup/memory.peak"))
        utilization=docker("stats","--no-stream","--format","{{.CPUPerc}}",name)
        try:
            local.open(base+"/api/v1/traces",timeout=2)
        except urllib.error.HTTPError as error:
            assert error.code==401
        else:
            raise ValueError("Missing authorization")
        docker("restart",name)
        base=origin()
        for _ in range(105):
            try:
                with local.open(base+"/health/live",timeout=2) as response:
                    if response.status==200:
                        break
            except OSError:
                if _ % 10 == 0 and docker("inspect","-f","{{.State.Running}}",name) == "false":
                    raise RuntimeError("Container stopped before becoming ready")
                time.sleep(.25)
        else:
            raise RuntimeError("Restart unavailable")
        print(json.dumps(dict(scope="local Docker knowledge route, mock credentials, 512 MiB and .1 CPU",
                              metrics=stats, startup_s=startup,restart=True, peak_bytes=memory, post_load_cpu=utilization),indent=2))
    except Exception:
        print(docker("inspect","--format","{{.State.ExitCode}} {{.State.OOMKilled}}",name))
        raise
    finally:
        docker("rm","-f",name)
        docker("image","rm",image)


if __name__=="__main__":
    run()
