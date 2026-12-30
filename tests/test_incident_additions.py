import asyncio
from types import SimpleNamespace
from contextlib import asynccontextmanager
import intelligence_api as api
import learning
import repository


def test_compare_scoped_hunks(monkeypatch):
    async def fixture(client, repo, key, endpoint):
        assert repo=="org/demo" and endpoint.endswith("a"*40+"..."+"b"*40)
        return {"files":[{"filename":"setup.py","patch":""},{"filename":"runtime.py",
                    "patch":"@@ -7,2 +9,1 @@ method\n-old\n+new"}]}
    monkeypatch.setattr(repository,"read",fixture)
    monkeypatch.setattr(repository,"binding",lambda tenant,**kw: ("org/demo","stub"))
    data=asyncio.run(repository.compare_commits(None,"team","a"*40,"b"*40,frame="runtime.py",line=9))
    assert data["files"][0]["review_priority"] == 6


def test_monitored_overview_is_tenant_bound(monkeypatch):
    seen = set()
    async def run():
        async def query(request,sql,**params):
            assert params["workspace"] == request.state.workspace
            seen.add(params["workspace"])
            return []
        @asynccontextmanager
        async def db():
            class Conn:
                async def execute(self,*args):
                    return self
                async def fetchall(self):
                    return []
                async def fetchone(self):
                    return None
            yield Conn()
        async def no_storage(*args):
            return []
        monkeypatch.setattr(api.accounts,"database",db)
        monkeypatch.setattr(api,"persist",no_storage)
        monkeypatch.setenv("TRACEFORGE_MONITOR_WORKSPACES","red,red,blue")
        router = api.create_router(lambda:None,query)
        app=SimpleNamespace(state=SimpleNamespace(multi_user=True))
        worker=asyncio.create_task(router.monitor_workspaces(app))
        for _ in range(60):
            if len(seen)==2:
                break
            await asyncio.sleep(.025)
        worker.cancel()
        await asyncio.gather(worker,return_exceptions=True)
        assert seen == {"red","blue"}
    asyncio.run(run())


def test_feedback_reranking_excludes_stale_text():
    rows=[dict(solution_id=str(i), status="operator_verified", recovery="operator observation",
               cause=cause, action="rollback", updated_ms=10000000000000)
          for i,cause in enumerate(("redis timeout","database exhaustion"))]
    rows.append(dict(rows[1],status="stale",solution_id="z"))
    matches, _ = learning.rerank_solutions(rows,dict(cause="database exhaustion"))
    assert [r["solution_id"] for r in matches]==["1","0"]
    assert matches[0]["bm25"]>0 and matches[0]["fusion"]>0
