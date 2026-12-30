from scripts.verify_candidate import classify, snapshot, pack
import pytest


def test_status():
    good = {key: {"exit": 0} for key in ("syntax", "static_check", "reproduction", "regression")}
    failing = dict(good, reproduction={"exit": 1})
    assert classify(failing, good) == ("failure reproduced and resolved in fixture", "behaviorally_verified")
    assert classify(good, good) == ("tests passed without conclusive reproduction", "unconfirmed_reproduction")
    assert classify(failing, failing) == ("verification failed", "verification_failed")
    assert classify(failing, dict(good, regression={"exit": None})) == ("insufficient evidence", "insufficient_evidence")


def test_snapshot(monkeypatch):
    from scripts import verify_candidate

    def git(cwd, method, *args):
        if method == "ls-tree":
            return b"100644 blob abcd 4\tfile.py\0"
        return b"commit\n" if args[0] == "-t" else b"a=1\n"

    monkeypatch.setattr(verify_candidate, "git", git)
    patch = dict(path="file.py", line=1, original="a=1\n", proposed="a=2\n")
    before, after = snapshot("a" * 40, patch)
    assert before != after and b"a=2" in pack(after)
    with pytest.raises(ValueError):
        snapshot("a" * 40, dict(patch, original="a=0\n"))


def test_receipt_matches_reviewed_patch(monkeypatch):
    import hashlib
    import attestations
    from scripts.verify_candidate import issue_receipt

    monkeypatch.setenv("TRACEFORGE_VERIFIER_SECRET", "a" * 48)
    claims = dict(patch_diff="reviewed", verification_level="behaviorally_verified")
    result = dict(revision="a" * 40, image="sha256:" + "b" * 64,
                  diff_sha256=hashlib.sha256(b"reviewed").hexdigest(),
                  verification_level="behaviorally_verified")
    receipt = issue_receipt(result, "tenant", "incident", claims)
    assert attestations.check("tenant", "incident", dict(claims, receipt=receipt))
    assert not attestations.check("other", "incident", dict(claims, receipt=receipt))
    with pytest.raises(ValueError):
        issue_receipt(result, "tenant", "incident", dict(claims, patch_diff="changed"))
    with pytest.raises(ValueError):
        issue_receipt(dict(result, verification_level="verification_failed"), "tenant", "incident", claims)


def test_reviewed_javascript_diff_is_bound_to_bytes():
    from scripts.verify_candidate import apply_change

    files = {"a.js": b"let x = 1;\n"}
    candidate = dict(path="a.js", line=1, original="let x = 1;", proposed="let x = 2;",
                     diff="--- a/a.js\n+++ b/a.js\n@@ -1,1 +1,1 @@\n-let x = 1;\n+let x = 2;\n")
    assert apply_change(files, candidate)[1]["a.js"] == b"let x = 2;\n"
    with pytest.raises(ValueError):
        apply_change(files, dict(candidate, proposed="let x = 3;"))
