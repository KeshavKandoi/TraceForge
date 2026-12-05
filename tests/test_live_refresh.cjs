const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");
const ts = require("../apps/web/node_modules/typescript");

const code = ts.transpileModule(readFileSync(require.resolve("../apps/web/app/workspace/live-refresh.ts"), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;

function fixture() {
  const timers = new Map();
  let handler;
  let next = 0;
  const document = {
    hidden: false,
    addEventListener: (_, listener) => { handler = listener; },
    removeEventListener: () => { handler = undefined; },
  };
  const exports = {};
  runInNewContext(code, {
    AbortController, document, exports,
    setTimeout: (callback, delay) => { timers.set(++next, { callback, delay }); return next; },
    clearTimeout: key => timers.delete(key),
  });
  return { ...exports, timers, document, visibility: () => handler?.() };
}

const settle = () => new Promise(resolve => setImmediate(resolve));

test("polling schedules only after the current request settles and aborts on hide", async () => {
  const { liveRefresh, timers, document, visibility } = fixture();
  const calls = [];
  const stop = liveRefresh(5000, signal => new Promise(resolve => {
    calls.push(signal);
    signal.addEventListener("abort", resolve, { once: true });
  }));
  assert.equal(calls.length, 1);
  assert.equal(timers.size, 0);
  document.hidden = true;
  visibility();
  await settle();
  assert.ok(calls[0].aborted);
  assert.equal(timers.size, 0);
  document.hidden = false;
  visibility();
  const queued = [...timers.values()][0];
  assert.equal(queued.delay, 0);
  queued.callback();
  assert.equal(calls.length, 2);
  stop();
  await settle();
  assert.ok(calls[1].aborted);
  assert.equal(timers.size, 0);
});

test("rate limiting honors Retry-After and expired sessions stop polling", async () => {
  const { liveRefresh, RefreshError, timers, visibility } = fixture();
  let calls = 0;
  const stop = liveRefresh(5000, async () => {
    calls++;
    throw new RefreshError(new Response(null, {
      status: calls === 1 ? 429 : 401,
      headers: { "Retry-After": "30" },
    }), "Request failed");
  });
  await settle();
  const queued = [...timers.values()][0];
  assert.ok(queued.delay >= 29000);
  queued.callback();
  await settle();
  visibility();
  assert.equal(timers.size, 0);
  assert.equal(calls, 2);
  stop();
});

test("a one-shot request resumes if the page becomes visible before cancellation settles", async () => {
  const { liveRefresh, timers, document, visibility } = fixture();
  const calls = [];
  const stop = liveRefresh(0, signal => new Promise(resolve => {
    calls.push(signal);
    signal.addEventListener("abort", resolve, { once: true });
  }));
  document.hidden = true;
  visibility();
  document.hidden = false;
  visibility();
  await settle();
  assert.ok(calls[0].aborted);
  assert.equal(calls.length, 2);
  assert.equal(timers.size, 0);
  stop();
  await settle();
  assert.ok(calls[1].aborted);
});
