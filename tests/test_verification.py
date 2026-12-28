from scripts.verify_candidate import classify, snapshot, pack
import pytest


def test_status():
    good = {key: {"exit":0} for key in ("syntax", "reproduction", "regression")}
    failing = dict(good, reproduction={"exit":1})
    assert classify(failing, good).startswith("failure reproduced")
    assert classify(good, good).startswith("tests passed without")
    assert classify(failing, failing) == "verification failed"
    assert classify(failing, dict(good, regression={"exit":None})) == "insufficient evidence"


def test_snapshot(monkeypatch):
    from scripts import verify_candidate
    def git(method, *args):
        if method == "ls-tree":
            return b"100644 blob abcd 4\tfile.py\0"
        return b"commit\n" if args[0] == "-t" else b"a=1\n"
    monkeypatch.setattr(verify_candidate, "git", git)
    patch = dict(path="file.py", line=1, original="a=1\n", proposed="a=2\n")
    before, after = snapshot("a"*40, patch)
    assert before != after and b"a=2" in pack(after)
    with pytest.raises(ValueError):
        snapshot("a"*40, dict(patch, original="a=0\n"))
