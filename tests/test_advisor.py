import asyncio
import json
import httpx
import advisor


def test_routing(monkeypatch):
    rules = ["python.division", "network.deadline", "private prompt"]
    requests = []
    async def respond(request):
        assert request.url.host == "api.groq.com"
        assert b"private prompt" not in request.content
        requests.append(request.url.host)
        answer = {"order":list(reversed(rules[:2]))} if len(requests) == 1 else {"order":["made-up"]}
        return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(answer)}}]})
    async def run():
        monkeypatch.setenv("TRACEFORGE_ADVISORS", json.dumps({"a":dict(provider="groq", enabled=True,
            key="X"*40, model="fixture")}))
        monkeypatch.setattr(advisor, "recent", advisor.OrderedDict())
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            assert not (await advisor.prioritize(client, "a", rules, False))["assisted"]
            assert not (await advisor.prioritize(client, "b", rules, True))["assisted"]
            assert not (await advisor.prioritize(client, "a", rules[:1], True))["assisted"]
            assert not requests
            assert (await advisor.prioritize(client, "a", rules, True))["order"] == rules[1::-1]
            assert not (await advisor.prioritize(client, "a", rules, True))["assisted"]
            assert len(requests) == 1
            advisor.recent.clear()
            result = await advisor.prioritize(client, "a", rules, True)
            assert result == dict(assisted=False, order=rules[:2])
    asyncio.run(run())
