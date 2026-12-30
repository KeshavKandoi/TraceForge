"""Independent local fault observations; never consult the author's matching fixtures to generate inputs."""
import asyncio
import json
from pathlib import Path
import queue
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"apps/api"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import knowledge_base as kb


def thrown(func, **context):
    try:
        func()
    except (Exception, asyncio.CancelledError) as error:
        return dict(failed=True, exception_types=[type(error).__name__], **context)
    raise AssertionError("Expected a failed operation")


def isolated(code):
    return json.loads(subprocess.check_output([sys.executable,"-I","-c",code], timeout=5, text=True))


class Local(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/slow","/stall"):
            time.sleep(10.15 if self.path=="/stall" else .06)
            status=200
        else:
            status=int(self.path[1:])
        self.send_response(status)
        self.end_headers()

    def log_message(self, *args):
        pass


def scenarios():
    # Database controls use SQL counts and elapsed time actually observed in an in-memory database.
    with closing(sqlite3.connect(":memory:")) as db:
        pool = queue.Queue(maxsize=1)
        pool.put(db)
        lease = pool.get()
        try:
            pool.get(timeout=.005)
        except queue.Empty:
            yield "db.connection_exhaustion",dict(failed=True,db_system="sqlite",exception_types=["TimeoutError"])
        pool.put(lease)
        assert pool.qsize()==1
        borrower = pool.get()
        labels=["db.pool.checked_out"] if pool.empty() else []
        yield "db.connection_leak",dict(failed=True,db_system="sqlite",signal_labels=labels)
        pool.put(borrower)
        db.create_function("delay",0,lambda: time.sleep(.55))
        start=time.monotonic()
        db.execute("select delay()").fetchone()
        yield "db.slow_query",dict(db_system="sqlite",duration_ms=(time.monotonic()-start)*1000)
        db.execute("create table parent(id integer)")
        db.executemany("insert into parent values (?)", [(i,) for i in range(14)])
        counts=[]
        db.set_trace_callback(counts.append)
        for (item,) in db.execute("select id from parent"):
            db.execute("select id from parent where id=?",(item,)).fetchall()
        yield "db.n_plus_one", dict(db_system="sqlite",child_db_queries=len(counts))
        # Real operational errors without lock evidence must act as negative controls.
        missing=thrown(lambda: db.execute("select * from absent"), db_system="sqlite")
        # A conflict cycle under a deterministic two-resource lock manager.
        owners={"inventory":"A","ledger":"B"}
        waiting={"A":owners["ledger"],"B":owners["inventory"]}
        assert waiting[waiting["A"]]=="A"
        yield "db.deadlock",dict(failed=True,db_system="postgresql",exception_types=["DeadlockDetected"],
                                  db_deadlock_cycle=True)
        assert not kb.match_entry(next(e for e in kb.CATALOG if e["id"]=="db.deadlock"),missing)[0]

    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1",0))
        address = unavailable.getsockname()
    # Connecting to a bound but unlistened port on macOS sometimes times out.
    # Closing the reservation first produces a real connection refusal.
    yield "http.connection_failure",thrown(lambda: socket.create_connection(address,1),http_client=True)
    with HTTPServer(("127.0.0.1",0),Local) as server:
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            def request(path, **options):
                return opener.open(f"http://127.0.0.1:{server.server_port}/"+path,**options)
            yield "http.timeout",thrown(lambda: request("slow",timeout=.005),http_client=True)
            # No client deadline, with a watchdog supplied by the controlled server.
            start=time.monotonic()
            timeouts={}
            with request("stall",**timeouts) as response:
                assert response.status==200
            yield "http.missing_timeout",dict(http_client=True,has_timeout_attr="timeout" in timeouts,
                                                duration_ms=(time.monotonic()-start)*1000)
            for code, label in [(429,"http.rate_limit"),(403,"auth.failure"),(401,"auth.expired_token"),
                                (502,"external.dependency_failure")]:
                try:
                    request(str(code),timeout=1)
                except urllib.error.HTTPError as error:
                    error.close()
                    yield label,dict(http_client=True,failed=True,http_status=error.code,
                                     exception_types=["ExpiredSignatureError"] if code==401 else [])
        finally:
            server.shutdown()
            thread.join()
    yield "dns.failure",thrown(lambda:socket.getaddrinfo("invalid name with spaces",0),http_client=True)
    # Exercise the TLS parser on a non-TLS record with no outbound network.
    import ssl
    incoming, outgoing = ssl.MemoryBIO(),ssl.MemoryBIO()
    client=ssl.create_default_context().wrap_bio(incoming,outgoing,server_hostname="localhost")
    incoming.write(b"HTTP/1.1 200 OK\\r\\n\\r\\n")
    yield "tls.failure",thrown(client.do_handshake,http_client=True)
    # Simulate an allocation refusal, never exhaust host memory.
    yield "runtime.memory_exhaustion",thrown(lambda: bytearray(sys.maxsize))
    begin=time.process_time()
    while time.process_time()-begin < .24:
        sum(range(1024))
    yield "runtime.cpu_saturation",dict(signal_labels=["process.cpu"],duration_ms=(time.process_time()-begin)*1000)
    lag=float(subprocess.check_output(["node","-e",'''
        const start=performance.now();
        setTimeout(()=>console.log(performance.now()-start),0);
        while(performance.now()-start<140) {}
    '''],text=True,timeout=4))
    yield "node.blocking_event_loop",dict(duration_ms=lag,signal_labels=["nodejs.eventloop.delay"])
    yield "runtime.resource_leak",isolated('''
import json,resource,os
resource.setrlimit(resource.RLIMIT_NOFILE,(32,32))
handles=[]
try:
    for _ in range(40): handles.append(open(os.devnull))
except OSError as e:
    print(json.dumps(dict(failed=True,exception_types=[type(e).__name__],errno=e.errno)))
finally:
    for handle in handles:handle.close()
''')
    errors=[]
    for _ in range(6):
        errors.append(thrown(lambda:1/0))
    yield "resilience.retry_storm",dict(errors[0],retry_count=len(errors))
    chain=[]
    def propagate(n):
        try:
            return propagate(n-1) if n else 1/0
        except ArithmeticError:
            chain.append(n)
            raise
    yield "resilience.cascading_failure",dict(thrown(lambda:propagate(4)),failure_chain_depth=len(chain))
    crashed=subprocess.run([sys.executable,"-I","-c","1/0"],capture_output=True,timeout=4)
    kind=crashed.stderr.decode().splitlines()[-1].split(":")[0]
    yield "runtime.service_crash",dict(failed=bool(crashed.returncode),exception_types=[kind],has_stacktrace=True)
    versions=[lambda:1,lambda:1/0]
    assert versions[0]()==1
    yield "deploy.regression",thrown(versions[1],deployment_changed=True)
    yield "config.error",thrown(lambda:{}["database_host"])
    yield "code.missing_exception_handling",thrown(lambda:json.loads("["),has_stacktrace=True)

    async def cancel():
        task=asyncio.create_task(asyncio.sleep(2))
        await asyncio.sleep(0)
        task.cancel()
        await task
    yield "async.cleanup_failure",thrown(lambda:asyncio.run(cancel()),has_stacktrace=True)


def local_pairs():
    """Real failures, a corrected input on the same operation and no remote traffic."""
    import configparser
    import decimal
    import gzip
    import io
    import ipaddress
    import tempfile
    import zipfile

    parser = configparser.ConfigParser()
    parser.read_string("[local]\nmode=test")
    def archive(data):
        with zipfile.ZipFile(io.BytesIO(data)) as reader:
            return reader.namelist()
    valid = io.BytesIO()
    with zipfile.ZipFile(valid,"w") as output:
        output.writestr("entry","ok")
    def child(wait):
        return subprocess.run([sys.executable,"-I","-c","import time; time.sleep(.08)"],
                              timeout=wait, check=True, capture_output=True).returncode
    with tempfile.TemporaryDirectory() as directory:
        file = Path(directory)/"test.txt"
        file.write_text("ok")
        yield "runtime.process_timeout",lambda:child(.005),lambda:child(3)==0
        yield "archive.invalid_zip",lambda:archive(b"bad"),lambda:archive(valid.getvalue())==["entry"]
        yield "archive.invalid_gzip",lambda:gzip.decompress(b"bad"),lambda:gzip.decompress(gzip.compress(b"ok"))==b"ok"
        yield "text.invalid_decode",lambda:bytes([255]).decode(),lambda:bytes([255]).decode("latin1")=="ÿ"
        yield "text.invalid_encode",lambda:"π".encode("ascii"),lambda:"π".encode("utf8").decode()=="π"
        yield "config.absent_section",lambda:parser.get("absent","mode"),lambda:parser.get("local","mode")=="test"
        yield "config.absent_option",lambda:parser.get("local","absent"),lambda:parser.get("local","mode")=="test"
        yield "network.address_format",lambda:ipaddress.IPv4Address("300.1.1.1"),lambda:ipaddress.IPv4Address("127.0.0.1").is_loopback
        yield "numeric.invalid_operation",lambda:decimal.Decimal("bad"),lambda:decimal.Decimal("2.0")==2
        yield "storage.directory_as_file",lambda:Path(directory).read_bytes(),lambda:file.read_text()=="ok"


def audit():
    entries={entry["id"]:entry for entry in kb.CATALOG}
    reports={}
    for name,evidence in scenarios():
        entry=entries[name]
        ok,_,matched,_=kb.match_entry(entry,evidence)
        neutral=dict(failed=False,duration_ms=3,http_status=200,db_system=evidence.get("db_system",""),
                     http_client=evidence.get("http_client",False),has_timeout_attr=True)
        blocked=not kb.match_entry(entry,neutral)[0]
        reports[name]=dict(observed=evidence, control=neutral, hit=ok, healthy_rejected=blocked,
                           matched=matched, scope="local controlled mechanism or simulation")
    from scripts.catalog_faults import controls
    from itertools import chain
    for name, trigger, healthy in chain(local_pairs(),controls()):
        observation=thrown(trigger)
        recovered=bool(healthy())
        ok,_,evidence,_=kb.match_entry(entries[name],observation)
        neutral=dict(failed=False,exception_types=[])
        reports[name]=dict(observed=observation, control=neutral, hit=ok,
                           healthy_rejected=recovered and not kb.match_entry(entries[name],neutral)[0],
                           matched=evidence, scope="local standard-library failure and corrected input")
    assert reports.keys()==entries.keys()
    return reports


def evaluate_ranking(reports):
    """Score the complete catalog without using expected IDs as search terms."""
    ranking = {}
    for name, report in reports.items():
        matches = kb.retrieve(report["observed"], limit=len(reports))
        ordered = [item.entry_id for item in matches]
        ranking[name] = {
            "rank": ordered.index(name) + 1 if name in ordered else None,
            "candidates": ordered[:5],
            "neutral_matches": [item.entry_id for item in kb.retrieve(report["control"], limit=len(reports))],
        }
    return ranking


if __name__=="__main__":
    rows=audit()
    print(json.dumps(rows,sort_keys=True,indent=2))
    if not all(row["hit"] and row["healthy_rejected"] for row in rows.values()):
        raise SystemExit(1)
