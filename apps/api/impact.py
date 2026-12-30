"""Read-only, frame-scoped review. Never import analyzed source or disclose literals."""
import ast
import re


def describe(source, line):
    tree = ast.parse(source)
    scope = tree
    branch = []
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    decisions = (ast.If, ast.For, ast.While, ast.AsyncFor, ast.Try, ast.With, ast.AsyncWith, ast.Match)
    for node in ast.walk(tree):
        if isinstance(node, functions+decisions) and node.lineno <= line <= node.end_lineno:
            if isinstance(node, functions):
                scope = node
                branch.clear()
            else:
                branch.append(type(node).__name__)
    calls = set()
    exits = 0
    pending = [scope]
    while pending:
        node = pending.pop()
        if node is not scope and isinstance(node, functions+(ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, (ast.Return,ast.Raise,ast.Break,ast.Continue)):
            exits += 1
        if isinstance(node,ast.Call) and node.lineno==line:
            func = node.func
            if isinstance(func,ast.Name):
                calls.add(func.id)
            elif isinstance(func,ast.Attribute):
                calls.add(func.attr)
        pending.extend(ast.iter_child_nodes(node))
    return dict(function=getattr(scope, "name","module")[:96], branches=branch[-10:],
                calls=sorted(calls)[:12], exits=exits, start=getattr(scope,"lineno",1),
                end=getattr(scope,"end_lineno",None) or len(source.splitlines()))


def changes(path, patch, frame_path=None, frame_line=None):
    """Score observed overlap only. The comparison API can truncate hunks."""
    reasons = []
    points = 0
    intervals = []
    for head, number, count, title in re.findall(r"(?m)^(@@ -\d+(?:,\d+)? )\+(\d+)(?:,(\d+))? @@([^\n]*)",patch):
        first = int(number)
        length = int(count or "1")
        if length and len(intervals)<32:
            intervals.append((first,first+length-1))
    if path == frame_path:
        points += 2
        reasons.append("Recorded frame file")
        if frame_line and any(lo<=frame_line<=hi for lo,hi in intervals):
            points+=4
            reasons.append("Recorded line in reviewed hunk including context")
    if path.rsplit("/",1)[-1] in {"requirements.txt","pyproject.toml","poetry.lock","uv.lock","package.json",
                                  "package-lock.json","yarn.lock","pnpm-lock.yaml"}:
        points += 1
        reasons.append("Dependency manifest or lock changed")
    return dict(review_priority=points, reasons=reasons, head_ranges=intervals)
