/* Keep this gate in old JavaScript syntax: it runs before the dashboard parses. */
(function () {
  'use strict';
  var root = document.getElementById('app-root');
  var notice = document.getElementById('browser-message');
  function message(text) {
    root.hidden = true;
    notice.textContent = text;
    notice.hidden = false;
  }
  var supported = false;
  try {
    // Probe syntax without putting it in this file's own parse path.
    new Function('var x = {}; x.a ??= 1; x.a ||= 2; return x?.a;');
    supported = typeof Array.prototype.at === 'function' &&
      typeof Array.prototype.findLast === 'function' &&
      typeof window.structuredClone === 'function' &&
      typeof window.AbortController === 'function' &&
      typeof window.fetch === 'function' &&
      typeof window.ResizeObserver === 'function' &&
      typeof document.createElement('dialog').showModal === 'function';
  } catch (error) { supported = false; }
  if (!supported) {
    message('This browser is too old for Meraki Companion. Update to iOS 15.4 or newer.');
    return;
  }
  function load(path, done) {
    var script = document.createElement('script');
    script.src = './' + path;
    script.onload = done;
    script.onerror = function () { message('Could not load Meraki Companion. Reload this page.'); };
    document.head.appendChild(script);
  }
  load('record-values.js', function () {
    root.hidden = false;
    load('app.js', function () {});
  });
}());
