"""Static transformations only. Input is never imported."""
import ast
import difflib


def cleanup(tree, source, path, line):
    """Limit scope to a fresh local used only in a terminal read."""
    for function in tree.body:
        if not isinstance(function, ast.FunctionDef) or len(function.body) != 2:
            continue
        assignment, result = function.body
        if (not isinstance(assignment, ast.Assign) or assignment.lineno != line
                or assignment.end_lineno != line or len(assignment.targets) != 1
                or not isinstance(assignment.targets[0], ast.Name)
                or not isinstance(result, ast.Return) or result.lineno != line + 1
                or result.end_lineno != result.lineno):
            continue
        target = assignment.targets[0].id
        call = assignment.value
        if (not isinstance(call, ast.Call) or ast.unparse(call.func) != "open"
                or not 1 <= len(call.args) <= 2 or call.keywords
                or any(isinstance(arg, ast.Starred) for arg in call.args)
                or len(call.args) == 2 and ast.unparse(call.args[1]) not in {"'r'", "'rb'", "'rt'"}
                or not isinstance(result.value, ast.Call)
                or ast.unparse(result.value.func) != target + ".read"
                or result.value.args or result.value.keywords):
            continue
        if any(isinstance(node, ast.Name) and node.id == "open" and isinstance(node.ctx, ast.Store)
               or isinstance(node, ast.arg) and node.arg == "open"
               or isinstance(node, ast.alias) and (node.asname or node.name) in ("open", "*")
               or isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == "open"
               for node in ast.walk(tree)):
            return None
        lines = source.splitlines(True)
        left, right = lines[line-1:line+1]
        indent = left[:len(left)-len(left.lstrip())]
        if (not indent or not indent.isspace() or not right.startswith(indent)
                or "#" in left or ";" in left or ";" in right or "\r" in source
                or not left.lstrip().startswith(target)):
            return None
        updated = lines.copy()
        updated[line-1] = indent + "with " + ast.get_source_segment(source, call) + " as " + target + ":\n"
        updated[line] = "    " + right
        try:
            compile("".join(updated), path, "exec")
        except SyntaxError:
            return None
        return dict(original=left+right, proposed="".join(updated[line-1:line+1]), line=line, path=path,
                    diff="".join(difflib.unified_diff(lines, updated, "a/"+path, "b/"+path)),
                    status="static validation passed",
                    hypothesis="File cleanup depends on object lifetime after a terminal read.",
                    risk="A close failure may mask a read failure. Check built-in open binding.",
                    verification="Test both successful and failed reads and confirm immediate close.",
                    rollback="Reverse the reviewed diff on the same revision.")
    return None


def propose(source, path, line, seconds):
    tree = ast.parse(source)
    resource = cleanup(tree, source, path, line)
    if resource:
        return resource
    imports = [node for node in tree.body if isinstance(node, ast.Import)
               for alias in node.names if alias.name == "requests" and not alias.asname]
    if len(imports) != 1 or not 0 < seconds <= 300:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "requests" and not isinstance(node.ctx, ast.Load):
            return None
        if isinstance(node, ast.arg) and node.arg == "requests":
            return None
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and node.lineno == line]
    if len(calls) != 1:
        return None
    call = calls[0]
    if (ast.unparse(call.func) != "requests.get" or len(call.args) != 1 or call.keywords
            or isinstance(call.args[0], ast.Starred) or call.end_lineno != line):
        return None
    lines = source.splitlines(True)
    original = lines[line - 1]
    offset = call.end_col_offset - 1
    raw = original.encode()
    if raw[call.args[0].end_col_offset:offset].strip():
        return None
    proposed = (raw[:offset] + f", timeout={seconds}".encode() + raw[offset:]).decode()
    updated = lines.copy()
    updated[line - 1] = proposed
    compile("".join(updated), path, "exec")
    return dict(original=original, proposed=proposed, line=line, path=path,
                diff="".join(difflib.unified_diff(lines, updated, "a/"+path, "b/"+path)),
                status="static validation passed",
                hypothesis="Missing explicit Requests timeout may prolong a stalled dependency call.",
                risk="Slow reads or connections can now raise Timeout.",
                verification="Reproduce with a delayed endpoint, check timeout handling and run regression tests.",
                rollback="Reverse the reviewed diff on the same revision.")
