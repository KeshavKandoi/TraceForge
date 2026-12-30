"""Measure real generator outputs on small, controlled application fixtures with offline containers."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"apps/api"))
from repair import propose
from verify_candidate import evaluate_snapshots, apply_change

# These fixtures and their test programs are owned by this script. No supplied repository is run.
PYTHON = [
    ("import sqlite3\ndef open_db():\n    return sqlite3.connect('store.sqlite')\n", 3,
     "assert state.wait < 3.5", "assert state.success",
     """import sqlite3, time
from contextlib import closing
def observed(create):
    global wait,success
    with closing(sqlite3.connect("store.sqlite")) as owner:
        owner.execute("create table stock(id int)")
        owner.execute("begin immediate")
        with closing(create()) as guest:
            start=time.monotonic()
            try:
                guest.execute("insert into stock values(1)")
            except sqlite3.OperationalError:
                wait=time.monotonic()-start
            else:
                raise AssertionError("Writer lock was not respected")
            owner.rollback()
            guest.execute("insert into stock values(2)")
            guest.commit()
            success=owner.execute("select id from stock").fetchall()==[(2,)]
""", "state.observed(subject.open_db)"),
    ("import subprocess\ndef probe():\n    return subprocess.run(['worker'], check=True).returncode\n", 3,
     "assert state.observed.get('timeout') == 5", "assert result == 0 and state.observed['check']",
     """import subprocess
observed={}
def run(argv, **options):
    observed.update(options)
    return subprocess.CompletedProcess(argv, 0)
""", "subject.subprocess.run = state.run; result = subject.probe()"),
    ("def read():\n    fh = open('data.txt')\n    return fh.read()\n", 2,
     "assert state.file.closed", "assert value == 'abc'",
     "import builtins, io\nfile = io.StringIO('abc')\nopen = lambda path:file\n", "subject.open = state.open; value = subject.read()"),
    ("import sqlite3\ndef query():\n    db = sqlite3.connect(':memory:')\n    rows = db.execute('SELECT 42').fetchall()\n    return rows\n", 3,
     "assert state.closed", "assert value == [(42,)]",
     """import sqlite3
closed=False
connect=sqlite3.connect
class Connection(sqlite3.Connection):
    def close(self):
        global closed
        closed=True
        super().close()
sqlite3.connect=lambda path:connect(path, factory=Connection)
""", "value = subject.query()"),
    ("import requests\ndef query():\n    return requests.get('https://example.invalid')\n", 3,
     "assert state.seen.get('timeout') == 5", "assert value == 200",
     "import sys\nseen={}\ndef get(url, **opts):\n    seen.update(opts)\n    return 200\nsys.modules['requests']=sys.modules[__name__]\n",
     "value = subject.query()"),
    ("import httpx\nasync def call(url):\n    client = httpx.AsyncClient()\n    response = await client.get(url)\n    return response.status_code\n",3,
     "assert state.closed","assert value==200",
     """import sys
closed=False
class AsyncClient:
    async def __aenter__(self): return self
    async def __aexit__(self,*args):
        global closed
        closed=True
    async def get(self,url):
        from types import SimpleNamespace
        return SimpleNamespace(status_code=200)
sys.modules['httpx']=sys.modules[__name__]
""", "import asyncio; value=asyncio.run(subject.call('local'))"),
    ("from urllib3.util import Retry\nconfiguration = Retry(total=12)\n", 2,
     "assert value['total']==3 and value['backoff_factor']>0", "assert value['total']>0",
     "import sys\nsys.modules['urllib3.util']=sys.modules[__name__]\ndef Retry(**kwargs):return kwargs\n",
     "value=subject.configuration"),
    ("def parse(x):\n    try:\n        return int(x)\n    except:\n        return 0\n", 4,
     "import pytest; obj=type('Stop', (), {'__int__':lambda self:sys.exit(5)})();\n    with pytest.raises(SystemExit): subject.parse(obj)",
     "assert subject.parse('abc')==0 and subject.parse('2')==2", "import sys\n", "import sys"),
]
JAVASCRIPT = [
    ('async function go() {\n  return await fetch("https://example.invalid");\n}\n',
     'const fetch=async (url,options)=>options || {};', 'const result=await go();',
     'assert.ok(result.signal instanceof AbortSignal)', 'assert.ok(result)'),
    ('const policy = {\n  retries: 10,\n};\n', '', '', 'assert.equal(policy.retries,3)', 'assert.ok(policy.retries>0)'),
    ("async function read(p) {\n  const file = await fs.promises.open(p, 'r');\n  return await file.readFile('utf8');\n}\n",
     'let closed=false; const fs={promises:{open:async()=>({readFile:async()=>"ok",close:async()=>{closed=true;}})}};',
     'const result=await read("sample");', 'assert.ok(closed)', 'assert.equal(result,"ok")'),
]


def fixtures():
    for source, line, reproduction, regression, controls, invoke in PYTHON:
        candidate = propose(source, "subject.py", line, 1 if "store.sqlite" in source else 5)
        if not candidate:
            raise ValueError("Rejected controlled Python example at line "+str(line))
        start = "import state, subject\ndef test_behavior():\n    " + invoke + "\n    "
        files = {"subject.py":source.encode(), "state.py":controls.encode(), "data.txt":b"abc",
                 "tests/test_reproduction.py": (start+reproduction+"\n").encode(),
                 "tests/test_regression.py": (start+regression+"\n").encode()}
        yield "python", candidate, files
    for source, controls, invoke, reproduction, regression in JAVASCRIPT:
        js = next((ROOT/"scripts").glob("propose_f*.cjs"))
        script = "const transform=require(process.argv[1]);console.log(JSON.stringify(transform(process.argv[2], 'subject.js', 2, 1000)))"
        candidate = json.loads(subprocess.check_output(["node","-e",script,str(js),source], timeout=8))
        if not candidate:
            raise ValueError("Unsupported JS fixture")
        # A separate test module drives the public probe. Production modules never receive assertions.
        module = controls+"\n"+source+"exports.probe=async()=>{"+invoke+"return ()=>({result:" + (
            "result" if invoke else "null") + ",closed:" + ("closed" if "closed" in controls else "false") + (
            ",policy" if "policy" in source else "") + "});};\n"
        candidate["line"] += 1
        candidate["diff"] = candidate["diff"].replace("@@ -2,", "@@ -3,").replace(" +2,", " +3,")
        test = ('const assert=require("node:assert/strict");const test=require("node:test");'
                'test("fixture",async()=>{const {probe}=require("../subject.js");'
                'const {result,closed,policy}=(await probe())();')
        yield "javascript", candidate, {"subject.js":module.encode(), "tests/reproduction.cjs":(test+reproduction+"});").encode(),
                                        "tests/regression.cjs":(test+regression+"});").encode()}


if __name__ == "__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--python-image", required=True)
    cli.add_argument("--node-image", required=True)
    cli.add_argument("--approve", required=True, action="store_true")
    args=cli.parse_args()
    import hashlib
    for kind, candidate, files in fixtures():
        image = args.python_image if kind=="python" else args.node_image
        snapshots = apply_change(files, candidate)
        revision = hashlib.sha256(files[candidate["path"]]).hexdigest()
        result = evaluate_snapshots(revision, candidate, image, snapshots)
        result["source_sha256"] = result.pop("revision")
        result["source_kind"] = "controlled "+kind
        print(json.dumps(result), flush=True)
