const test = require("node:test");
const assert = require("node:assert/strict");
const propose = require("../scripts/propose_fetch.cjs");

test("only propose a deadline for unconfigured awaited fetch", () => {
  for (const file of ["worker.ts", "worker.js"]) {
    const source = 'async function read() {\n  return await fetch("https://example.invalid");\n}\n';
    const result = propose(source, file, 2, 200);
    assert.match(result.diff, /AbortSignal.timeout\(200\)/);
    assert.equal(propose(source.replace(result.original, result.proposed), file, 2, 200), null);
    assert.equal(propose(source.replace("read()", "read(fetch)"), file, 2, 200), null);
    assert.equal(propose(source.replace("await ", ""), file, 2, 200), null);
    assert.equal(propose(source, file, 2, -1), null);
  }
});

test("propose options-merge fetch timeout, bounded retry, and async file cleanup", () => {
  const withOpts = 'async function post() {\n  return await fetch("https://example.invalid", { method: "POST" });\n}\n';
  const r1 = propose(withOpts, "api.ts", 2, 1500);
  assert.match(r1.proposed, /signal: AbortSignal\.timeout\(1500\)/);
  assert.equal(propose(withOpts.replace(r1.original, r1.proposed), "api.ts", 2, 1500), null);

  const retrySrc = "const cfg = {\n  retries: 10,\n};\n";
  const r2 = propose(retrySrc, "retry.ts", 2, 1500);
  assert.equal(r2.pattern, "js.bounded_retry");
  assert.match(r2.proposed, /retries: 3/);
  assert.equal(propose("const cfg = {\n  retries: 2,\n};\n", "retry.ts", 2, 1500), null);

  const fsSrc = "async function load(p) {\n  const fh = await fs.promises.open(p, 'r');\n  return await fh.readFile('utf8');\n}\n";
  const r3 = propose(fsSrc, "reader.js", 2, 1500);
  assert.equal(r3.pattern, "js.async_resource_cleanup");
  assert.match(r3.proposed, /finally/);
  assert.match(r3.proposed, /await fh\.close\(\)/);
});
