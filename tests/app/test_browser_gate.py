"""An unsupported browser never loads or starts dashboard code."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from meraki_bridge.web import PAGES

WWW = Path(__file__).parents[2] / "meraki_companion/rootfs/app/www"


@pytest.mark.parametrize(
    "missing",
    [
        "at",
        "findLast",
        "structuredClone",
        "AbortController",
        "fetch",
        "ResizeObserver",
        "dialog",
        "syntax",
        None,
    ],
)
def test_browser_gate_before_dashboard(missing):
    script = r"""
const vm = require('node:vm'), assert = require('node:assert/strict');
const source = SOURCE, missing = MISSING;
const root = {hidden: true}, notice = {hidden: true, textContent: ''}, scripts = [];
const window = {structuredClone() {}, AbortController() {}, fetch() {}, ResizeObserver() {}};
const document = {
  getElementById: id => id === 'app-root' ? root : notice,
  createElement: name => name === 'dialog' ? {showModal: missing === 'dialog' ? undefined : function() {}} : {},
  head: {appendChild: script => scripts.push(script)}
};
const context = vm.createContext({window, document});
if (missing === 'at' || missing === 'findLast') vm.runInContext('Array.prototype.' + missing + ' = undefined', context);
else if (missing === 'syntax') vm.runInContext('Function = function() { throw new SyntaxError() }', context);
else if (missing) window[missing] = undefined;
// Deliberately do not supply AbortSignal.timeout: supported iOS 15 needs no such API.
vm.runInContext(source, context);
if (missing) {
  assert.equal(root.hidden, true); assert.equal(notice.hidden, false);
  assert.equal(notice.textContent, 'This browser is too old for Meraki Companion. Update to iOS 15.4 or newer.');
  assert.equal(scripts.length, 0);
} else {
  assert.equal(notice.hidden, true); assert.equal(scripts.length, 1);
  assert.equal(scripts[0].src, './record-values.js'); assert.equal(root.hidden, true);
  scripts[0].onload();
  assert.equal(root.hidden, false); assert.equal(scripts.length, 2); assert.equal(scripts[1].src, './app.js');
  scripts[1].onerror(); assert.equal(root.hidden, true); assert.equal(notice.hidden, false);
  assert.equal(notice.textContent, 'Could not load Meraki Companion. Reload this page.');
}
""".replace("SOURCE", json.dumps((WWW / "browser.js").read_text())).replace("MISSING", json.dumps(missing))
    result = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_gate_is_served_and_dashboard_has_no_unguarded_scripts():
    html = (WWW / "index.html").read_text()
    assert PAGES["browser.js"] == "text/javascript"
    assert '<main id="app-root" hidden>' in html
    assert '<script src="./browser.js"></script>' in html
    assert '<script src="./app.js">' not in html
    assert '<script src="./record-values.js">' not in html
