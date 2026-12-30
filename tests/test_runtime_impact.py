import subprocess
from pathlib import Path
import json
from impact import describe, changes
from repair import propose


def test_same_frame_priority_and_dependency_delta():
    patch = "@@ -5,1 +8,2 @@ scope\n-x\n+y\n+z"
    assert changes("a.py",patch,"a.py",8)["review_priority"] == 6
    assert changes("b.py",patch,"a.py",8)["review_priority"] == 0
    assert changes("path/package.json",patch)["review_priority"] == 1
    assert changes("a.py",patch,"a.py",10)["review_priority"] == 2


def test_parser_does_not_load_untrusted_modules():
    controls = [
        ("a.py","def report():\n    if True:\n        return query()\n"),
        ("a.js","function report() {\n  if (true) {\n    return query();\n  }\n}\n"),
        ("a.ts","function report(): number {\n  if (true) {\n    return query();\n  }\n}\n"),
    ]
    for name,source in controls:
        if name.endswith(".py"):
            result=describe(source,3)
        else:
            tool=next(Path("scripts").glob("propose_f*.cjs"))
            result=json.loads(subprocess.check_output(["node",str(tool),"--flow",name,"3"],
                                                       input=source,text=True,timeout=6))
        assert result["function"]=="report" and result["exits"]==1
        assert result["branches"] and result["calls"]==["query"]


def test_bounded_command_safety():
    def generate(expr):
        return propose("import subprocess\ndef run():\n    return "+expr+"\n","task.py",3,2)
    assert "timeout=2" in generate("subprocess.run(['test'])")["diff"]
    for unsupported in ("subprocess.run(args)", "subprocess.run(['test'], **opts)",
                        "subprocess.run(['test'], shell=True)", "subprocess.run(['test'], timeout=9)"):
        assert generate(unsupported) is None
