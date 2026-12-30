"""Static AST/control-flow transformations only. Untrusted input is never imported or executed."""
import ast
import difflib
import re

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "request"}
MAX_TIMEOUT_SECONDS = 300
MAX_RETRIES_CAP = 3


def _syntax_ok(lines: list[str], path: str) -> bool:
    try:
        compile("".join(lines), path, "exec")
        return True
    except SyntaxError:
        return False


def _is_name_shadowed(tree: ast.AST, target: str, *, allow_import: bool = False) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == target and not isinstance(node.ctx, ast.Load):
            return True
        if isinstance(node, ast.arg) and node.arg == target:
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == target:
            return True
        if not allow_import and isinstance(node, ast.alias) and (node.asname or node.name) in (target, "*"):
            return True
    return False


def _has_imported_module(tree: ast.AST, module: str) -> bool:
    return any(
        isinstance(node, ast.Import)
        and any(alias.name == module and not alias.asname for alias in node.names)
        for node in tree.body
    )


def _variable_escapes(func: ast.FunctionDef | ast.AsyncFunctionDef, var_name: str, assign_line: int) -> bool:
    """Reject cleanup transforms if the local handle is returned, yielded, or stored outside."""
    for node in ast.walk(func):
        if getattr(node, "lineno", 0) <= assign_line:
            continue
        if isinstance(node, (ast.Return, ast.Yield, ast.YieldFrom)) and node.value is not None:
            if any(isinstance(sub, ast.Name) and sub.id == var_name for sub in ast.walk(node.value)):
                return True
        if isinstance(node, ast.Assign):
            if any(isinstance(sub, ast.Name) and sub.id == var_name for sub in ast.walk(node.value)):
                for tgt in node.targets:
                    if not isinstance(tgt, ast.Name):
                        return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node is not func:
            if any(isinstance(sub, ast.Name) and sub.id == var_name for sub in ast.walk(node)):
                return True
    return False


def _result(lines: list[str], updated: list[str], path: str, line: int, span_len: int,
            *, pattern: str, evidence_rule: str, hypothesis: str, risk: str, verification: str) -> dict:
    # Multiline rewrites are assembled from source segments. Normalize physical
    # lines before creating the unified diff so the verifier can replay it exactly.
    return {
        "pattern": pattern,
        "evidence_rule": evidence_rule,
        "original": "".join(lines[line - 1:line - 1 + span_len]),
        "proposed": "".join(updated[line - 1:line - 1 + span_len]),
        "line": line,
        "path": path,
        "diff": "".join(difflib.unified_diff(lines, "".join(updated).splitlines(True), "a/" + path, "b/" + path)),
        "status": "static validation passed",
        "syntax_valid": True,
        "hypothesis": hypothesis,
        "risk": risk,
        "verification": verification,
        "rollback": "Reverse the reviewed diff on the same revision.",
    }


def cleanup(tree: ast.AST, source: str, path: str, line: int) -> dict | None:
    """Wrap a fresh local open() used only in a terminal read with a `with` statement."""
    if "\r" in source or _is_name_shadowed(tree, "open"):
        return None
    for function in ast.walk(tree):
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
                or (len(call.args) == 2 and ast.unparse(call.args[1]) not in {"'r'", "'rb'", "'rt'"})
                or not isinstance(result.value, ast.Call)
                or ast.unparse(result.value.func) != target + ".read"
                or result.value.args or result.value.keywords):
            continue
        lines = source.splitlines(True)
        left, right = lines[line - 1:line + 1]
        indent = left[:len(left) - len(left.lstrip())]
        if (not indent or not indent.isspace() or not right.startswith(indent)
                or "#" in left or ";" in left or ";" in right
                or not left.lstrip().startswith(target)):
            continue
        updated = lines.copy()
        updated[line - 1] = indent + "with " + ast.get_source_segment(source, call) + " as " + target + ":\n"
        updated[line] = "    " + right
        if not _syntax_ok(updated, path):
            return None
        return _result(
            lines, updated, path, line, 2,
            pattern="python.file_context_manager",
            evidence_rule="runtime.resource_leak",
            hypothesis="File cleanup depends on object lifetime after a terminal read.",
            risk="A close failure may mask a read failure. Check built-in open binding.",
            verification="Test both successful and failed reads and confirm immediate close.",
        )
    return None


def db_connection_release(tree: ast.AST, source: str, path: str, line: int) -> dict | None:
    """Wrap local psycopg.connect / sqlite3.connect call with try/finally close or context manager."""
    if "\r" in source:
        return None
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for idx, stmt in enumerate(func.body):
            if (not isinstance(stmt, ast.Assign) or stmt.lineno != line or stmt.end_lineno != line
                    or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name)):
                continue
            target = stmt.targets[0].id
            call = stmt.value
            if not isinstance(call, ast.Call):
                continue
            func_name = ast.unparse(call.func)
            if func_name not in {"psycopg.connect", "sqlite3.connect"}:
                continue
            mod = func_name.split(".", 1)[0]
            if not _has_imported_module(tree, mod) or _is_name_shadowed(tree, mod, allow_import=True):
                continue
            if _variable_escapes(func, target, line):
                continue
            tail = func.body[idx + 1:]
            if not tail:
                continue
            # Ensure tail isn't already explicitly closing the handle in a finally block.
            if any(isinstance(node, ast.Try) and node.finalbody for node in tail):
                continue
            lines = source.splitlines(True)
            assign_line = lines[line - 1]
            indent = assign_line[:len(assign_line) - len(assign_line.lstrip())]
            if not indent or not indent.isspace() or "#" in assign_line or ";" in assign_line:
                continue
            last_line = max(getattr(s, "end_lineno", s.lineno) for s in tail)
            block = lines[line:last_line]
            if not block or any(not ln.startswith(indent) and ln.strip() for ln in block):
                continue
            updated = lines.copy()
            sqlite = mod == "sqlite3"
            if sqlite:
                # sqlite3.Connection.__exit__ handles transactions, not resource lifetime.
                updated[line - 1] = assign_line + f"{indent}try:\n"
            else:
                updated[line - 1] = f"{indent}with {ast.get_source_segment(source, call)} as {target}:\n"
            for offset in range(line, last_line):
                updated[offset] = ("    " + lines[offset]) if lines[offset].strip() else lines[offset]
            if sqlite:
                updated[last_line-1] = updated[last_line-1].rstrip("\n") + f"\n{indent}finally:\n{indent}    {target}.close()\n"
            if not _syntax_ok(updated, path):
                return None
            return _result(
                lines, updated, path, line, last_line - line + 1,
                pattern="python.db_connection_release",
                evidence_rule="db.connection_leak",
                hypothesis="Database connection is opened without deterministic context-managed release.",
                risk=("Closing discards any open transaction; keep explicit commit or rollback."
                      if sqlite else "Context exit commits or rolls back and closes the connection; verify transaction boundaries."),
                verification="Simulate an exception mid-query and verify borrowed connections return to baseline.",
            )
    return None


def async_cleanup(tree: ast.AST, source: str, path: str, line: int) -> dict | None:
    """Wrap local httpx.AsyncClient() / aiohttp.ClientSession() inside async def with `async with`."""
    if "\r" in source:
        return None
    for func in ast.walk(tree):
        if not isinstance(func, ast.AsyncFunctionDef):
            continue
        for idx, stmt in enumerate(func.body):
            if (not isinstance(stmt, ast.Assign) or stmt.lineno != line or stmt.end_lineno != line
                    or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name)):
                continue
            target = stmt.targets[0].id
            call = stmt.value
            if not isinstance(call, ast.Call):
                continue
            func_name = ast.unparse(call.func)
            if func_name not in {"httpx.AsyncClient", "aiohttp.ClientSession"}:
                continue
            mod = func_name.split(".", 1)[0]
            if not _has_imported_module(tree, mod) or _is_name_shadowed(tree, mod, allow_import=True):
                continue
            if _variable_escapes(func, target, line):
                continue
            tail = func.body[idx + 1:]
            if not tail or any(isinstance(node, ast.Try) and node.finalbody for node in tail):
                continue
            lines = source.splitlines(True)
            assign_line = lines[line - 1]
            indent = assign_line[:len(assign_line) - len(assign_line.lstrip())]
            if not indent or not indent.isspace() or "#" in assign_line or ";" in assign_line:
                continue
            last_line = max(getattr(s, "end_lineno", s.lineno) for s in tail)
            block = lines[line:last_line]
            if not block or any(not ln.startswith(indent) and ln.strip() for ln in block):
                continue
            updated = lines.copy()
            updated[line - 1] = f"{indent}async with {ast.get_source_segment(source, call)} as {target}:\n"
            for offset in range(line, last_line):
                updated[offset] = ("    " + lines[offset]) if lines[offset].strip() else lines[offset]
            if not _syntax_ok(updated, path):
                return None
            return _result(
                lines, updated, path, line, last_line - line + 1,
                pattern="python.async_client_cleanup",
                evidence_rule="async.cleanup_failure",
                hypothesis="Asynchronous HTTP client session is instantiated without `async with` cleanup.",
                risk="Session closes when exiting the function block; do not keep references beyond scope.",
                verification="Run normal and cancelled async invocations and verify zero unclosed session warnings.",
            )
    return None


def network_timeout(tree: ast.AST, source: str, path: str, line: int, seconds: int) -> dict | None:
    """Add explicit timeout to single-line requests.*, httpx.*, or urllib.request.urlopen calls."""
    if not 0 < seconds <= MAX_TIMEOUT_SECONDS or "\r" in source:
        return None
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and node.lineno == line]
    if len(calls) != 1:
        return None
    call = calls[0]
    if call.end_lineno != line or any(isinstance(a, ast.Starred) for a in call.args):
        return None
    if any(kw.arg == "timeout" or kw.arg is None for kw in call.keywords):
        return None
    func_name = ast.unparse(call.func)
    supported = (
        {f"requests.{m}" for m in HTTP_METHODS}
        | {f"httpx.{m}" for m in HTTP_METHODS}
        | {"urllib.request.urlopen"}
    )
    if func_name not in supported:
        return None
    root_mod = func_name.split(".", 1)[0]
    if root_mod == "urllib":
        has_import = any(
            isinstance(n, ast.Import) and any(a.name == "urllib.request" and not a.asname for a in n.names)
            for n in tree.body
        )
        if not has_import or _is_name_shadowed(tree, "urllib", allow_import=True):
            return None
    else:
        if not _has_imported_module(tree, root_mod) or _is_name_shadowed(tree, root_mod, allow_import=True):
            return None
    if not call.args and not call.keywords:
        return None
    lines = source.splitlines(True)
    original = lines[line - 1]
    offset = call.end_col_offset - 1
    raw = original.encode()
    last_node = call.keywords[-1] if call.keywords else call.args[-1]
    if raw[last_node.end_col_offset:offset].strip():
        return None
    proposed = (raw[:offset] + f", timeout={seconds}".encode() + raw[offset:]).decode()
    updated = lines.copy()
    updated[line - 1] = proposed
    if not _syntax_ok(updated, path):
        return None
    return _result(
        lines, updated, path, line, 1,
        pattern="python.requests_timeout",
        evidence_rule="http.missing_timeout",
        hypothesis=f"Missing explicit {func_name} timeout may prolong a stalled dependency call.",
        risk="Slow reads or connections can now raise TimeoutError / Timeout.",
        verification="Reproduce with a delayed endpoint, check timeout handling and run regression tests.",
    )


def retry_config_fix(tree: ast.AST, source: str, path: str, line: int) -> dict | None:
    """Cap excessive Retry(total=N) > 5 down to 3 and add backoff_factor=0.5 if absent."""
    if "\r" in source:
        return None
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and node.lineno == line]
    if len(calls) != 1:
        return None
    call = calls[0]
    if call.end_lineno != line:
        return None
    func_name = ast.unparse(call.func)
    if func_name not in {"Retry", "urllib3.util.Retry", "urllib3.Retry"}:
        return None
    total_kw = next((kw for kw in call.keywords if kw.arg == "total"), None)
    if total_kw is None or not isinstance(total_kw.value, ast.Constant) or not isinstance(total_kw.value.value, int):
        return None
    if total_kw.value.value <= MAX_RETRIES_CAP:
        return None
    lines = source.splitlines(True)
    original = lines[line - 1]
    has_backoff = any(kw.arg == "backoff_factor" for kw in call.keywords)
    raw = original.encode()
    start_b = total_kw.value.col_offset
    end_b = total_kw.value.end_col_offset
    if has_backoff:
        proposed = (raw[:start_b] + str(MAX_RETRIES_CAP).encode() + raw[end_b:]).decode()
    else:
        end_call = call.end_col_offset - 1
        if raw[call.keywords[-1].end_col_offset:end_call].strip():
            return None
        tail_kw = f", backoff_factor=0.5".encode()
        if end_b <= end_call:
            proposed = (raw[:start_b] + str(MAX_RETRIES_CAP).encode() + raw[end_b:end_call] + tail_kw + raw[end_call:]).decode()
        else:
            return None
    updated = lines.copy()
    updated[line - 1] = proposed
    if not _syntax_ok(updated, path):
        return None
    return _result(
        lines, updated, path, line, 1,
        pattern="python.bounded_retry",
        evidence_rule="resilience.retry_storm",
        hypothesis="Excessive retry count without bounded backoff amplifies downstream failures.",
        risk="Failing downstream calls will give up after 3 retries instead of hammering the target.",
        verification="Simulate downstream 503 responses and verify attempt count <= 4 and exponential backoff.",
    )


def bare_except_fix(tree: ast.AST, source: str, path: str, line: int) -> dict | None:
    """Replace unsafe bare `except:` with `except Exception:`."""
    if "\r" in source or _is_name_shadowed(tree, "Exception"):
        return None
    handlers = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler) and node.lineno == line and node.type is None
    ]
    if len(handlers) != 1:
        return None
    lines = source.splitlines(True)
    original = lines[line - 1]
    stripped = original.lstrip()
    indent = original[:len(original) - len(stripped)]
    if not stripped.startswith("except:"):
        return None
    proposed = indent + "except Exception:" + stripped[len("except:"):]
    updated = lines.copy()
    updated[line - 1] = proposed
    if not _syntax_ok(updated, path):
        return None
    return _result(
        lines, updated, path, line, 1,
        pattern="python.bare_except_fix",
        evidence_rule="code.missing_exception_handling",
        hypothesis="Bare `except:` intercepts BaseException signals such as KeyboardInterrupt and CancelledError.",
        risk="SystemExit, KeyboardInterrupt, and asyncio.CancelledError will now propagate properly.",
        verification="Test cancellation and application exceptions separately to confirm clean propagation.",
    )


def bounded_subprocess(tree, source, path, line, seconds):
    """Restrict blocking subprocess.run to literal argv and no shell or expansion."""
    if not 1 <= seconds <= MAX_TIMEOUT_SECONDS or "\r" in source:
        return None
    if not _has_imported_module(tree,"subprocess") or _is_name_shadowed(tree,"subprocess", allow_import=True):
        return None
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and node.lineno == line]
    if len(calls) != 1:
        return None
    call = calls[0]
    if any(isinstance(item, (ast.Lambda, ast.comprehension)) for item in ast.walk(tree)):
        return None
    if (ast.unparse(call.func) != "subprocess.run" or call.end_lineno != line or len(call.args)!=1
            or not isinstance(call.args[0], (ast.List, ast.Tuple)) or not call.args[0].elts
            or not all(isinstance(arg,ast.Constant) and isinstance(arg.value,str) for arg in call.args[0].elts)
            or any(keyword.arg not in {"check","text","capture_output"} for keyword in call.keywords)):
        return None
    lines = source.splitlines(True)
    raw = lines[line-1].encode()
    stop = call.end_col_offset-1
    if raw[(call.keywords or call.args)[-1].end_col_offset:stop].strip():
        return None
    updated = lines.copy()
    updated[line-1]=(raw[:stop]+f", timeout={seconds}".encode()+raw[stop:]).decode()
    if not _syntax_ok(updated,path):
        return None
    return _result(lines,updated,path,line,1,pattern="python.process_timeout",
        evidence_rule="runtime.process_timeout",hypothesis="A blocking child process can hold a request worker indefinitely.",
        risk="The command may be interrupted. Inspect subprocess.TimeoutExpired and descendant cleanup.",
        verification="Use a slow child and a fast child. Confirm completion and clean process exit.")


def bounded_runtime(tree, source, path, line, seconds):
    """Only direct, unaliased imports and literal finite configuration changes."""
    if type(seconds) is not int or not 1 <= seconds <= MAX_TIMEOUT_SECONDS or "\r" in source:
        return None
    targets = [n for n in ast.walk(tree) if isinstance(n,ast.Call) and n.lineno==line]
    if len(targets)!=1 or targets[0].end_lineno!=line:
        return None
    call=targets[0]
    if not isinstance(call.func,ast.Attribute) or not isinstance(call.func.value,ast.Name):
        return None
    module=call.func.value.id
    if not _has_imported_module(tree,module) or _is_name_shadowed(tree,module,allow_import=True):
        return None
    if len(call.args)!=1 or call.keywords or not isinstance(call.args[0],ast.Constant):
        return None
    value=call.args[0].value
    if module=="sqlite3" and call.func.attr=="connect" and isinstance(value,str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.(?:db|sqlite)",value) or seconds>=5:
            return None
        pattern="python.sqlite_busy_timeout"
        evidence="db.connection_exhaustion"
        hypothesis="Explicit lock wait bounds can protect the worker during write contention."
        risk="Writes can fail earlier. Verify rollback, idempotency and retry deadlines."
        suffix=f", timeout={seconds}"
    else:
        return None
    lines=source.splitlines(True)
    text=lines[line-1].encode()
    index=call.end_col_offset-1
    if text[call.args[0].end_col_offset:index].strip():
        return None
    updated=lines.copy()
    updated[line-1]=(text[:index]+suffix.encode()+text[index:]).decode()
    if not _syntax_ok(updated,path):
        return None
    return _result(lines,updated,path,line,1,pattern=pattern,evidence_rule=evidence,
                   hypothesis=hypothesis,risk=risk,verification="Hold a write transaction, verify a bounded wait, release and check durable recovery.")


def propose(source: str, path: str, line: int, seconds: int) -> dict | None:
    tree = ast.parse(source)
    for transform in (
        lambda: cleanup(tree, source, path, line),
        lambda: db_connection_release(tree, source, path, line),
        lambda: async_cleanup(tree, source, path, line),
        lambda: bounded_runtime(tree, source, path, line, seconds),
        lambda: bounded_subprocess(tree, source, path, line, seconds),
        lambda: network_timeout(tree, source, path, line, seconds),
        lambda: retry_config_fix(tree, source, path, line),
        lambda: bare_except_fix(tree, source, path, line),
    ):
        result = transform()
        if result is not None:
            return result
    return None
