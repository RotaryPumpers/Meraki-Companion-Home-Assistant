"""Exercise dashboard requests with the iOS 15 timeout API absent."""

import shutil
import subprocess
from pathlib import Path


def test_ios15_requests_and_deadline_cleanup():
    source = (Path(__file__).parents[2] / "meraki_companion/rootfs/app/www/app.js").read_text()
    helpers = source[source.index("async function request(") : source.index("async function upload(")]
    script = (
        "const assert = require('node:assert/strict');\n"
        + helpers
        + r"""
(async () => {
  AbortSignal.timeout = undefined;
  const realSet = setTimeout, realClear = clearTimeout;
  let pending = new Set();
  global.setTimeout = (fn, ms) => { const t = realSet(fn, ms); pending.add(t); return t; };
  global.clearTimeout = t => { pending.delete(t); realClear(t); };
  global.fetch = async (url, options) => {
    assert.equal(url, './state'); assert.equal(options.cache, 'no-store');
    assert.ok(options.signal instanceof AbortSignal);
    return {ok: true, json: async () => ({online: true})};
  };
  assert.deepEqual(await read('state'), {online: true}); assert.equal(pending.size, 0);
  global.fetch = async (url, options) => {
    assert.equal(url, './connect'); assert.equal(options.method, 'POST');
    assert.equal(options.headers['X-Meraki-Action'], 'connect');
    return {ok: true, json: async () => ({connected: true})};
  };
  assert.deepEqual(await send('connect', {}), {connected: true}); assert.equal(pending.size, 0);
  global.fetch = async () => { throw Error('network failed'); };
  await assert.rejects(read('state'), /network failed/); assert.equal(pending.size, 0);
  global.fetch = async () => ({ok: false, json: async () => ({error: 'Not ready'})});
  await assert.rejects(send('connect', {}), /Not ready/); assert.equal(pending.size, 0);
  // A stalled response body must also remain covered by the deadline.
  global.fetch = async (url, options) => ({ok: true, json: () => new Promise((resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(Error('aborted')));
  })});
  await assert.rejects(request('state', {}, 5, r => r.json()), /aborted/);
  assert.equal(pending.size, 0);
  console.log('passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    )
    result = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "passed"
