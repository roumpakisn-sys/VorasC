from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the frontend lifecycle test")
class AppProgressTests(unittest.TestCase):
    def test_only_foreground_actions_show_progress_even_during_long_background_updates(self):
        harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const code = fs.readFileSync(process.argv[2], "utf8");

let state = "running";
let clock = 0;
let nextTimer = 0;
let activeObserver;
let observers = 0;
const timers = new Map();
const docEvents = {};
const hostEvents = {};
const app = {
  getAttribute: name => name === "data-test-script-state" ? state : "CONNECTED",
};
const doc = {
  head: {appendChild() {}},
  body: {appendChild(panel) { this.panel = panel; }},
  createElement: () => ({textContent: "", setAttribute() {}, append(...children) { this.children = children; }}),
  getElementById: () => null,
  querySelector: () => app,
  addEventListener(name, callback) { docEvents[name] = callback; },
};
const host = {
  document: doc,
  location: {origin: "https://example.test", pathname: "/Gantt_Dashboard", search: ""},
  performance: {now: () => clock},
  addEventListener(name, callback) { hostEvents[name] = callback; },
  setTimeout(callback, timeout) { timers.set(++nextTimer, {callback, at: clock + timeout}); return nextTimer; },
  clearTimeout(timer) { timers.delete(timer); },
  MutationObserver: class {
    constructor(callback) { this.callback = callback; observers++; }
    observe(target, options) {
      assert.equal(target, app);
      assert.equal(Boolean(options.subtree), false);
      activeObserver = this;
    }
    disconnect() { if (activeObserver === this) activeObserver = undefined; }
  },
};
const context = {window: host};
const setState = value => { state = value; activeObserver?.callback(); };
function advance(ms) {
  const end = clock + ms;
  for (;;) {
    const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
    if (!next || next[1].at > end) break;
    const [id, timer] = next;
    timers.delete(id);
    clock = timer.at;
    timer.callback();
  }
  clock = end;
}
function click(button, link) {
  docEvents.click({
    button: 0,
    target: {closest: selector => selector === "button" ? button : link},
  });
}

vm.runInNewContext(code, context);
const panel = doc.body.panel;
const text = () => panel.children[0].textContent;
assert.equal(panel.hidden, false);
assert.equal(text(), "Φόρτωση σελίδας…");
setState("notRunning");
advance(240);
assert.equal(panel.hidden, true);
assert.equal(activeObserver, undefined);

click({textContent: "💾 Αποθήκευση αλλαγών", getAttribute: () => null});
assert.equal(panel.hidden, false);
assert.equal(text(), "Αποθήκευση…");
setState("running");
advance(1200);
assert.equal(panel.hidden, false);
setState("notRunning");
advance(0);
assert.equal(panel.hidden, true);

click({textContent: "🔄 Άμεση Ανανέωση", getAttribute: () => null});
assert.equal(text(), "Ανανέωση προγράμματος…");
setState("running");
setState("notRunning");
advance(240);
assert.equal(panel.hidden, true);

click(null, {origin: host.location.origin, target: "", pathname: "/Management", search: ""});
assert.equal(text(), "Φόρτωση σελίδας…");
assert.equal(panel.hidden, false);
host.location.pathname = "/Management";
setState("running");
setState("notRunning");
advance(240);
assert.equal(panel.hidden, true);

const observersBeforeIdle = observers;
for (let run = 0; run < 3; run++) {
  setState("running");
  advance(1200);
  assert.equal(panel.hidden, true);
  setState("notRunning");
  advance(100);
}
assert.equal(observers, observersBeforeIdle);

click(null, {origin: host.location.origin, target: "", pathname: "/Management", search: ""});
assert.equal(panel.hidden, true);

hostEvents["staff-app-save"]();
assert.equal(text(), "Αποθήκευση…");
assert.equal(panel.hidden, false);
advance(5000);
assert.equal(panel.hidden, true);

const observersBeforeReinstall = observers;
vm.runInNewContext(code, context);
assert.equal(doc.body.panel, panel);
assert.equal(observers, observersBeforeReinstall);
assert.equal(activeObserver, undefined);
"""
        run = subprocess.run(
            [shutil.which("node"), "-", str(ROOT / "app_progress.js")],
            input=harness, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
