// Parse Git blobs as data. Never load project modules or tsconfig plugins.
const ts = require("../apps/web/node_modules/typescript");
const { execFileSync } = require("node:child_process");

function makeDiff(path, line, origBlock, propBlock) {
  const origLines = origBlock.split("\n");
  const propLines = propBlock.split("\n");
  return (
    `--- a/${path}\n+++ b/${path}\n@@ -${line},${origLines.length} +${line},${propLines.length} @@\n` +
    origLines.map(l => `-${l}`).join("\n") + "\n" +
    propLines.map(l => `+${l}`).join("\n") + "\n"
  );
}

function proposeFetchTimeout(tree, source, path, line, milliseconds) {
  let shadowed = false;
  const calls = [];
  function visit(node) {
    if (ts.isIdentifier(node) && ["fetch", "AbortSignal"].includes(node.text) &&
        !(ts.isCallExpression(node.parent) && node.parent.expression === node && node.text === "fetch")) {
      // Allow property name `signal` or `timeout` but disallow shadowing `fetch` / `AbortSignal`
      if (!(ts.isPropertyAssignment(node.parent) && node.parent.name === node)) {
        shadowed = true;
      }
    }
    if (ts.isCallExpression(node) && node.expression.getText(tree) === "fetch" &&
        tree.getLineAndCharacterOfPosition(node.getStart(tree)).line + 1 === line) calls.push(node);
    ts.forEachChild(node, visit);
  }
  visit(tree);
  if (shadowed || calls.length !== 1) return null;
  const call = calls[0];
  if (!ts.isAwaitExpression(call.parent) || call.questionDotToken ||
      call.arguments.hasTrailingComma ||
      tree.getLineAndCharacterOfPosition(call.end).line !== line - 1) return null;
  const lines = source.split("\n");
  const original = lines[line - 1];
  let proposed;
  if (call.arguments.length === 1 && ts.isStringLiteral(call.arguments[0]) &&
      source.slice(call.arguments[0].end, call.end) === ")") {
    const position = tree.getLineAndCharacterOfPosition(call.end).character - 1;
    proposed = original.slice(0, position) + `, { signal: AbortSignal.timeout(${milliseconds}) }` + original.slice(position);
  } else if (call.arguments.length === 2 && ts.isObjectLiteralExpression(call.arguments[1])) {
    const opts = call.arguments[1];
    const hasSignal = opts.properties.some(
      p => (ts.isPropertyAssignment(p) || ts.isShorthandAssignment(p)) && p.name?.getText(tree) === "signal"
    );
    if (hasSignal || opts.properties.some(p => ts.isSpreadAssignment(p))) return null;
    const insertCol = tree.getLineAndCharacterOfPosition(opts.end).character - 1;
    const prefix = opts.properties.length > 0 ? ", " : "";
    proposed = original.slice(0, insertCol) + `${prefix}signal: AbortSignal.timeout(${milliseconds})` + original.slice(insertCol);
  } else {
    return null;
  }
  lines[line - 1] = proposed;
  if (ts.createSourceFile(path, lines.join("\n"), ts.ScriptTarget.Latest).parseDiagnostics.length) return null;
  return {
    pattern: "js.fetch_timeout",
    evidence_rule: "http.missing_timeout",
    path,
    line,
    original,
    proposed,
    diff: makeDiff(path, line, original, proposed),
    status: "syntax checked",
    syntax_valid: true,
    hypothesis: "No explicit deadline on awaited fetch.",
    risk: "Timeout may abort body consumption. Check runtime AbortSignal.timeout support and error handling.",
    verification: "Test a stalled dependency, delayed response body and successful response. Run project type checks.",
    rollback: "Reverse the reviewed change on the same revision.",
  };
}

function proposeRetryCap(tree, source, path, line) {
  const props = [];
  function visit(node) {
    if (ts.isPropertyAssignment(node) && node.name.getText(tree) === "retries" &&
        ts.isNumericLiteral(node.initializer) &&
        tree.getLineAndCharacterOfPosition(node.getStart(tree)).line + 1 === line) {
      props.push(node);
    }
    ts.forEachChild(node, visit);
  }
  visit(tree);
  if (props.length !== 1) return null;
  const prop = props[0];
  const val = Number(prop.initializer.text);
  if (!Number.isInteger(val) || val <= 3) return null;
  const lines = source.split("\n");
  const original = lines[line - 1];
  const startCol = tree.getLineAndCharacterOfPosition(prop.initializer.getStart(tree)).character;
  const endCol = tree.getLineAndCharacterOfPosition(prop.initializer.end).character;
  const proposed = original.slice(0, startCol) + "3" + original.slice(endCol);
  lines[line - 1] = proposed;
  if (ts.createSourceFile(path, lines.join("\n"), ts.ScriptTarget.Latest).parseDiagnostics.length) return null;
  return {
    pattern: "js.bounded_retry",
    evidence_rule: "resilience.retry_storm",
    path,
    line,
    original,
    proposed,
    diff: makeDiff(path, line, original, proposed),
    status: "syntax checked",
    syntax_valid: true,
    hypothesis: "Excessive retry count amplifies downstream failures.",
    risk: "Requests will fail faster after 3 retries instead of continuing.",
    verification: "Simulate upstream 503 responses and verify bounded retry attempts.",
    rollback: "Reverse the reviewed change on the same revision.",
  };
}

function proposeFsCleanup(tree, source, path, line) {
  // Match simple `const handle = await fs.promises.open(...); return await handle.readFile(...);` inside async function
  let match = null;
  function visit(node) {
    if (ts.isBlock(node) && node.statements.length === 2 &&
        (ts.isFunctionDeclaration(node.parent) || ts.isArrowFunction(node.parent) || ts.isFunctionExpression(node.parent))) {
      const [first, second] = node.statements;
      if (ts.isVariableStatement(first) && first.declarationList.declarations.length === 1 &&
          tree.getLineAndCharacterOfPosition(first.getStart(tree)).line + 1 === line &&
          ts.isReturnStatement(second) && second.expression) {
        const decl = first.declarationList.declarations[0];
        if (ts.isIdentifier(decl.name) && decl.initializer && ts.isAwaitExpression(decl.initializer) &&
            ts.isCallExpression(decl.initializer.expression) &&
            /^(?:fs\.promises|fsp)\.open$/.test(decl.initializer.expression.expression.getText(tree))) {
          const varName = decl.name.text;
          const retText = second.expression.getText(tree);
          if (retText.startsWith(`await ${varName}.readFile(`)) {
            match = { first, second, varName };
          }
        }
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(tree);
  if (!match) return null;
  const lines = source.split("\n");
  const l1 = lines[line - 1];
  const l2 = lines[line];
  if (!l1 || !l2 || l1.includes(";") === false) {
    // Allow both with or without trailing semicolon, just require 2 lines
  }
  const indent = l1.slice(0, l1.length - l1.trimStart().length);
  if (!indent || !l2.startsWith(indent) || l1.includes("//") || l2.includes("//")) return null;
  // Convert `const h = await fs.promises.open(...)` -> `const h = ...; try { return await h.readFile(...); } finally { await h.close(); }`
  const origBlock = `${l1}\n${l2}`;
  const propBlock = `${l1}\n${indent}try {\n  ${l2}\n${indent}} finally {\n${indent}  await ${match.varName}.close();\n${indent}}`;
  const updated = [...lines];
  updated.splice(line - 1, 2, propBlock);
  if (ts.createSourceFile(path, updated.join("\n"), ts.ScriptTarget.Latest).parseDiagnostics.length) return null;
  return {
    pattern: "js.async_resource_cleanup",
    evidence_rule: "async.cleanup_failure",
    path,
    line,
    original: origBlock,
    proposed: propBlock,
    diff: makeDiff(path, line, origBlock, propBlock),
    status: "syntax checked",
    syntax_valid: true,
    hypothesis: "Opened FileHandle is not closed on read failure or early exit.",
    risk: "Async close() runs in finally block; check error masking if close fails.",
    verification: "Test both successful and failing reads and verify handle closure.",
    rollback: "Reverse the reviewed change on the same revision.",
  };
}

function propose(source, path, line, milliseconds) {
  if (!Number.isInteger(milliseconds) || milliseconds < 1 || milliseconds > 300000 ||
      !source.endsWith("\n") || source.includes("\r") || Buffer.byteLength(source) > 256000) return null;
  const tree = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true);
  if (tree.parseDiagnostics.length) return null;
  return (
    proposeFsCleanup(tree, source, path, line) ||
    proposeFetchTimeout(tree, source, path, line, milliseconds) ||
    proposeRetryCap(tree, source, path, line)
  );
}

module.exports = propose;
if (require.main === module) {
  const [revision, path, line, ms] = process.argv.slice(2);
  if (revision === "--stdin" || revision === "--flow") {
    const chunks = [];
    process.stdin.on("data", c => chunks.push(c));
    process.stdin.on("end", () => {
      const input = Buffer.concat(chunks).toString("utf8");
      if (revision === "--flow") {
        const tree = ts.createSourceFile(path,input,ts.ScriptTarget.Latest,true);
        if (tree.parseDiagnostics.length) throw Error("Invalid module");
        const at = n => tree.getLineAndCharacterOfPosition(n).line + 1;
        const target = Number(line);
        let scope = tree;
        const branches = [];
        function locate(n) {
          if (at(n.getStart(tree)) > target || at(n.end) < target) return;
          if (ts.isFunctionLike(n)) {
            scope=n;
            branches.length=0;
          }
          if (ts.isIfStatement(n)||ts.isTryStatement(n)||ts.isForStatement(n)||
              ts.isWhileStatement(n)||ts.isSwitchStatement(n)||ts.isConditionalExpression(n)) {
            branches.push(ts.SyntaxKind[n.kind]);
          }
          ts.forEachChild(n, locate);
        }
        locate(tree);
        let exits=0;
        const calls=new Set();
        function visit(n) {
          if (n!==scope && ts.isFunctionLike(n)) return;
          if (ts.isReturnStatement(n)||ts.isThrowStatement(n)||ts.isBreakStatement(n)) exits++;
          if (ts.isCallExpression(n) && at(n.getStart(tree))===target) {
            const callee=n.expression;
            if (ts.isIdentifier(callee)) calls.add(callee.text);
            if (ts.isPropertyAccessExpression(callee)) calls.add(callee.name.text);
          }
          ts.forEachChild(n,visit);
        }
        visit(scope);
        const id=scope.name || scope.parent?.name;
        console.log(JSON.stringify({function:id && ts.isIdentifier(id)?id.text.slice(0,96):"anonymous",
            start:at(scope.getStart(tree)),end:at(scope.end),branches:branches.slice(-10),
            calls:[...calls].slice(0,12), exits}));
        return;
      }
      const candidate = propose(input, path, Number(line), Number(ms));
      console.log(JSON.stringify(candidate));
    });
    return;
  }
  if (!/^[a-f0-9]{40}$/.test(revision) || !/^[\w./-]+\.[cm]?[jt]sx?$/.test(path) ||
      path.startsWith("/") || path.split("/").includes("..")) throw Error("Expected full commit SHA and relative JS/TS path");
  const git = (...args) => execFileSync("git", ["--no-replace-objects", ...args], { timeout: 5000, maxBuffer: 256000, encoding: "utf8" });
  if (git("cat-file", "-t", revision).trim() !== "commit") throw Error("Expected commit");
  const blob = revision + ":" + path;
  if (Number(git("cat-file", "-s", blob)) > 256000) throw Error("File exceeds 256 KB");
  const candidate = propose(git("cat-file", "blob", blob), path, Number(line), Number(ms));
  console.log(JSON.stringify({revision, candidate, guidance:"Compare caller deadlines and dependency latency."}, null, 2));
}
