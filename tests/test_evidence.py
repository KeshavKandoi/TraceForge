import unittest
from apps.api.evidence import rank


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
