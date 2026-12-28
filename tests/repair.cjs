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
