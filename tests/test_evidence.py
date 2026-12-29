import unittest
from apps.api.evidence import rank_v1 as rank


class Evidence(unittest.TestCase):
    def test_path(self):
        event = {"exception.type": "TimeoutError", "exception.stacktrace": 'File "/private/db.py", line 42\nsecret'}
        root = dict(service="api", span_id="a", failed=True, end_ns="12")
        db = dict(root, service="db", span_id="b", parent_id="a", end_ns="10",
                  event_attributes=[event, event])
        first, second = rank([root, db])
        self.assertEqual(first["path"], ["b", "a"])
        self.assertTrue(second["against"])
        self.assertNotIn("secret", str(first))
        self.assertEqual(next(iter(first["errors"].values()))["count"], 2)
        root["parent_id"] = "b"
        db["end_ns"] = "12"
        self.assertEqual(len(rank([root, db])[0]["path"]), 2)
        root["end_ns"] = "9"
        self.assertEqual(rank([root, db])[0]["path"], ["b"])

    def test_abstain(self):
        self.assertEqual(rank([dict(span_id="ok", failed=False)]), [])


class Repair(unittest.TestCase):
    def test_timeout(self):
        from scripts.propose_timeout import propose
        source = 'import requests\nrequests.get("é")\n'
        result = propose(source, "client.py", 2, 3)
        self.assertEqual(result["proposed"], 'requests.get("é", timeout=3)\n')
        self.assertIsNone(propose(source.replace('")', '", timeout=5)'), "client.py", 2, 3))
        self.assertIsNone(propose(source.replace('")', '",)'), "client.py", 2, 3))

    def test_file_lifetime(self):
        from scripts.propose_timeout import propose
        import io
        source = "def load(path):\n    stream = open(path)\n    return stream.read()\n"
        candidate = propose(source, "reader.py", 2, 3)
        assert candidate
        for failure in (True, False):
            for fixed in (False, True):
                class Stream(io.StringIO):
                    def read(self):
                        if failure:
                            raise OSError
                        return super().read()

                stream = Stream("ok")
                namespace = {"open": lambda path: stream}
                # Controlled fixture only. Never execute submitted repository code.
                exec(source.replace(candidate["original"], candidate["proposed"]) if fixed else source, namespace)
                if failure:
                    with self.assertRaises(OSError):
                        namespace["load"]("file")
                else:
                    self.assertEqual(namespace["load"]("file"), "ok")
                self.assertEqual(stream.closed, fixed)
                stream.close()
        self.assertIsNone(propose(source.replace("read()", "close()"), "reader.py", 2, 3))
        self.assertIsNone(propose(source.replace("open(path)", "open(path, 'w')"), "reader.py", 2, 3))


class Checks(unittest.TestCase):
    def test_require_observations(self):
        from apps.api.evidence import investigations
        errors = {"digest": {"kind": "TimeoutError", "frames": []}}
        self.assertEqual(investigations(errors, True, {}), [])
        self.assertEqual(investigations(errors, False, {"db.system": "sql"}), [])
        self.assertEqual(investigations(errors, True, {"db.system": "sql"})[0]["rule"], "database.wait")
        self.assertEqual(investigations(errors, True, {"http.method": "GET"})[0]["rule"], "network.deadline")
        self.assertEqual(investigations({}, True, {"http.response.status_code": "401"})[0]["rule"], "http.access")
        self.assertEqual(investigations({}, True, {"http.status_code": "429"})[0]["rule"], "http.throttle")

    def test_handled_exception_does_not_outrank_failure(self):
        span = dict(service="a", span_id="one", failed=False, end_ns="10",
                    event_attributes=[{"exception.type": "TimeoutError"}])
        self.assertEqual(rank([span]), [])
        root = dict(service="api", span_id="root", failed=True, end_ns="15")
        self.assertEqual(rank([root, span])[0]["span_id"], "root")

def test_graph_is_default_and_mixed_failure_is_ordered(monkeypatch):
    import evidence
    import intelligence
    monkeypatch.delenv("TRACEFORGE_RCA_ENGINE", raising=False)

    def failure(sid, parent, start, end, error):
        return dict(span_id=sid, parent_id=parent, service=sid, operation="fetch", failed=True,
                    start_ns=str(start), end_ns=str(end), event_attributes=[{"exception.type":error}])

    spans = [failure("caller", "", 1, 90, "PermissionError"),
             failure("first", "caller", 3, 14, "ConnectionError"),
             failure("last", "caller", 42, 80, "PermissionError")]
    graph = intelligence.analyze_graph(spans)["candidate_ranking"]
    assert [r["span_id"] for r in evidence.rank(spans)] == [r["span_id"] for r in graph]
    assert evidence.rank(spans, "enhanced")[0]["span_id"] == "last"
    # Input order must not determine which failure propagated.
    assert evidence.rank(spans[::-1], "enhanced")[0]["span_id"] == "last"
    assert evidence.rank(spans, "original") == evidence.rank(spans, "graph")
    assert evidence.rank(spans, "v1") == evidence.rank_v1(spans)
