// Parse Git blobs as data. Never load project modules or tsconfig plugins.
const ts = require("../apps/web/node_modules/typescript");
const { execFileSync } = require("node:child_process");

function propose(source, path, line, milliseconds) {
  if (!Number.isInteger(milliseconds) || milliseconds < 1 || milliseconds > 300000 ||
      !source.endsWith("\n") || source.includes("\r") || Buffer.byteLength(source) > 256000) return null;
  const tree = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true);
  if (tree.parseDiagnostics.length) return null;
  let shadowed = false;
  const calls = [];
  function visit(node) {
    if (ts.isIdentifier(node) && ["fetch", "AbortSignal"].includes(node.text) &&
        !(ts.isCallExpression(node.parent) && node.parent.expression === node && node.text === "fetch")) {
      shadowed = true;
    }
    if (ts.isCallExpression(node) && node.expression.getText(tree) === "fetch" &&
        tree.getLineAndCharacterOfPosition(node.getStart(tree)).line + 1 === line) calls.push(node);
    ts.forEachChild(node, visit);
  }
  visit(tree);
  if (shadowed || calls.length !== 1) return null;
  const call = calls[0];
  if (!ts.isAwaitExpression(call.parent) || call.arguments.length !== 1 || call.questionDotToken ||
      call.arguments.hasTrailingComma || !ts.isStringLiteral(call.arguments[0]) ||
      tree.getLineAndCharacterOfPosition(call.end).line !== line - 1 ||
      source.slice(call.arguments[0].end, call.end) !== ")") return null;
  const lines = source.split("\n");
  const original = lines[line-1];
  const position = tree.getLineAndCharacterOfPosition(call.end).character-1;
  const proposed = original.slice(0,position) + `, { signal: AbortSignal.timeout(${milliseconds}) }` + original.slice(position);
  lines[line-1] = proposed;
  if (ts.createSourceFile(path, lines.join("\n"), ts.ScriptTarget.Latest).parseDiagnostics.length) return null;
  return { path, line, original, proposed,
    diff: `--- a/${path}\n+++ b/${path}\n@@ -${line},1 +${line},1 @@\n-${original}\n+${proposed}\n`,
    status: "syntax checked", hypothesis: "No explicit deadline on awaited fetch.",
    risk: "Timeout may abort body consumption. Check runtime AbortSignal.timeout support and error handling.",
    verification: "Test a stalled dependency, delayed response body and successful response. Run project type checks.",
    rollback: "Reverse the reviewed change on the same revision." };
}

module.exports = propose;
if (require.main === module) {
  const [revision, path, line, ms] = process.argv.slice(2);
  if (!/^[a-f0-9]{40}$/.test(revision) || !/^[\w./-]+\.[cm]?[jt]s$/.test(path) ||
      path.startsWith("/") || path.split("/").includes("..")) throw Error("Expected full commit SHA and relative JS/TS path");
  const git = (...args) => execFileSync("git", ["--no-replace-objects", ...args], { timeout: 5000, maxBuffer: 256000, encoding: "utf8" });
  if (git("cat-file", "-t", revision).trim() !== "commit") throw Error("Expected commit");
  const blob = revision + ":" + path;
  if (Number(git("cat-file", "-s", blob)) > 256000) throw Error("File exceeds 256 KB");
  const candidate = propose(git("cat-file", "blob", blob), path, Number(line), Number(ms));
  console.log(JSON.stringify({revision, candidate, guidance:"Compare caller deadlines and dependency latency."}, null, 2));
}
