"use strict";
// Run the real desktop launcher and heartbeat without Electron, a daemon, or any model API.
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const root = path.join(__dirname, "..", "desktop");
const source = fs.readFileSync(path.join(root, "main.js"), "utf8");
const OLD = "http://127.0.0.1:8123/?token=test-only-old";
const NEW = "http://127.0.0.1:8124/?token=test-only-new";
const settle = () => new Promise((resolve) => setImmediate(resolve));
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function harness(first, platform = "darwin", env = {}) {
  const h = { outputs: [first], starts: [], loads: [], notices: [], events: [], pings: 0,
    health: { busy: true }, recovery: {}, saved: {}, flush: async () => true };
  const renderer = vm.createContext({
    document: { body: { inert: false }, documentElement: { lang: "en" } }, notice: (text) => h.notices.push(text),
    keepDraft() { h.events.push("keep"); },
    saveDrafts() { h.events.push("save"); h.recovery = { "freehand.drafts": { s1: "unsent draft" } }; },
    window: { freehandStorage: { async flush() {
      h.events.push("flush");
      const result = await h.flush();
      h.events.push("flushed");
      return result;
    } } },
  });
  class FakeWindow extends EventEmitter {
    constructor() {
      super();
      h.window = this;
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = () => {};
      this.webContents.getURL = () => this.url;
      this.webContents.executeJavaScript = async (script) => vm.runInContext(script, renderer);
    }
    async loadURL(url) {
      h.events.push("load");
      h.loads.push(url);
      const page = new URL(url);
      page.search = "";
      this.url = page.href;
      this.webContents.emit("did-finish-load");
    }
    show() { this.visible = true; }
    hide() { this.visible = this.focused = false; }
    isMinimized() { return this.minimized; }
    restore() { this.minimized = false; }
    focus() { this.focused = true; }
    isFullScreen() { return false; }
    getNormalBounds() { return {}; }
    isDestroyed() { return false; }
  }
  class FakeTray extends EventEmitter {
    constructor() {
      super();
      if (h.noTray) throw new Error("No notification area");
      h.tray = this;
    }
    setToolTip(text) { this.tooltip = text; }
    setContextMenu(menu) { this.menu = menu; }
    destroy() { this.destroyed = true; }
  }
  h.closeWindow = () => {
    let prevented = false;
    h.window.emit("close", { preventDefault() { prevented = true; } });
    if (!prevented) h.close();
    return prevented;
  };
  h.app = Object.assign(new EventEmitter(), {
    isPackaged: true, getPath: () => "/unused", requestSingleInstanceLock: () => true,
    getLocale: () => "ja-JP", whenReady: () => new Promise(() => {}), // launch explicitly
    setAppUserModelId(id) { h.appId = id; }, setPath(key, value) { h[key] = value; },
    quit() {
      let prevented = false;
      this.emit("before-quit", { preventDefault() { prevented = true; } });
      if (!prevented && !h.closeWindow()) h.exited = true;
    },
  });
  const context = vm.createContext({
    __dirname: root, URL, AbortSignal, process: { env: { FREEHAND_BIN: "/fake/freehand", ...env }, platform },
    setTimeout() { return 1; }, clearTimeout() {},
    setInterval(fn, ms) { h.interval = ms; h.tick = fn; },
    async fetch(url, options) {
      const route = new URL(url).pathname;
      if (route === "/api/ping") {
        h.pings++;
        if (h.pingGate) await h.pingGate.promise;
        if (h.health instanceof Error) throw h.health;
        return { ok: !h.unavailable, json: async () => h.health };
      }
      if (route === "/api/shutdown") {
        const body = JSON.parse(options.body);
        h.events.push(body.stop_active ? "stop" : "shutdown");
        const busy = h.health.busy && !body.stop_active;
        return { ok: !busy, status: busy ? 409 : 200, json: async () => ({}) };
      }
      assert.equal(route, "/api/workbench/state");
      h.events.push("replay");
      h.saved = JSON.parse(options.body).changes;
      return { ok: true, json: async () => ({}) };
    },
    require(name) {
      if (name === "electron") return {
        app: h.app, Tray: FakeTray, Menu: { buildFromTemplate: items => items },
        nativeImage: { createFromPath: () => ({ isEmpty: () => false, resize: () => ({}) }) },
        dialog: { async showMessageBox(options) { h.dialog = options; return { response: h.answer }; } },
        BrowserWindow: FakeWindow, ipcMain: { on() {}, handle() {} },
      };
      if (name === "node:fs") return { readFileSync(file) {
        assert.equal(file, path.posix.join("/unused", "state.json"));
        return JSON.stringify({ session: "#session/s1" });
      } };
      if (name === "node:os") return { homedir: () => "/home" };
      if (name === "node:path") return path.posix;      // the paths below are POSIX ones wherever the test runs
      if (name === "./package.json") return { freehandDevelopment: true };
      if (name === "./notice") return { createNotices: () => ({ close() {} }) };
      if (name === "./recovery") return {
        read: () => h.recovery, ack: () => { h.recovery = {}; },
      };
      if (name === "node:child_process") return { spawn(bin, args, options) {
        assert.equal(bin, "/fake/freehand");
        assert.deepEqual(Array.from(args), ["web", "--background"]);
        assert.equal(options.cwd, "/home");
        h.idle = options.env.FREEHAND_WEB_IDLE_S;
        assert.ok(h.outputs.length, "unexpected attempt to start a service");
        const answer = h.outputs.shift();
        h.starts.push(answer);
        h.events.push("start");
        const child = new EventEmitter();
        child.stdout = new EventEmitter();
        child.stderr = new EventEmitter();
        queueMicrotask(() => {
          if (answer instanceof Error) {
            child.stderr.emit("data", answer.message);
            child.emit("close", 1);
          } else {
            child.stdout.emit("data", JSON.stringify(answer) + "\n");
            child.emit("close", 0);
          }
        });
        return child;
      } };
      throw new Error(`Unexpected dependency: ${name}`);
    },
  });
  vm.runInContext(source, context, { timeout: 1000 });
  h.frame = (capturePage, executeJavaScript = () => false) => {
    context.setTimeout = setImmediate;
    return context.smokeFrame({ capturePage, executeJavaScript });
  };
  h.launch = () => context.launchWithRecovery();
  h.restart = () => context.restartService(false);
  h.state = () => vm.runInContext("({address, allowedOrigin, serviceStale, restarting})", context);
  h.inert = () => renderer.document.body.inert;
  h.close = () => h.window.emit("closed");
  return h;
}

async function check() {
  {
    const h = harness({ url: NEW, reused: false }, "win32");
    await h.launch();
    assert.equal(h.tray.tooltip, "Freehand JP");
    assert.equal(h.tray.menu[2].label, "終了");
    for (const open of [() => h.tray.emit("click"), h.tray.menu[0].click, () => h.app.emit("second-instance")]) {
      assert.ok(h.closeWindow());
      assert.equal(h.window.visible, false);
      await h.tick();
      h.window.minimized = true;
      open();
      assert.ok(h.window.visible && h.window.focused && !h.window.minimized);
    }
    assert.equal(h.pings, 3);
    assert.equal(h.loads.length, 1);
    h.closeWindow();
    h.health.busy = false;
    h.tray.menu[2].click();
    await settle();
    assert.deepEqual(h.events.slice(-5), ["keep", "save", "flush", "flushed", "shutdown"]);
    assert.ok(h.exited && h.tray.destroyed);
    await h.tick();
    assert.equal(h.pings, 3);
  }
  {
    const h = harness({ url: NEW, reused: false }, "win32");
    await h.launch();
    h.answer = 0;
    h.app.quit();
    await settle();
    assert.equal(h.dialog.defaultId, 0);
    assert.ok(!h.exited && !h.tray.destroyed && !h.events.includes("stop"));
    h.answer = 1;
    h.app.quit();
    await settle();
    assert.ok(h.exited);
    assert.deepEqual(h.events.slice(-2), ["shutdown", "stop"]);
  }
  {
    const h = harness({ url: NEW, reused: true }, "win32");
    await h.launch();
    h.app.quit();
    await settle();
    assert.ok(h.exited && !h.events.includes("shutdown"), "leave a separately started server running");
  }
  for (const platform of ["darwin", "linux", "win32"]) {
    const h = harness({ url: NEW }, platform);
    h.noTray = platform === "win32";
    await h.launch();
    assert.ok(!h.tray && !h.closeWindow(), "no hidden window without a tray");
  }
  {
    const h = harness({ url: NEW }, "win32");
    await h.launch();
    assert.equal(h.appId, require("../desktop/package.json").build.appId);
    assert.equal(path.basename(h.userData), "Freehand JP");
    assert.equal(h.idle, "8");
    assert.equal(h.interval, 2000);
    await h.tick();
    h.close();
    await h.tick();
    assert.equal(h.pings, 1, "the last window releases the service without forcing a busy server to stop");
  }
  {
    const h = harness({ url: OLD, stale: true }, "win32");
    await h.launch();
    h.outputs.push({ url: NEW });
    h.health = { busy: false };
    h.pingGate = deferred();
    const pending = h.tick();
    h.close();
    h.pingGate.resolve();
    await pending;
    assert.equal(h.starts.length, 1, "a delayed heartbeat must not restart a service after close");
  }
  {
    const h = harness({ url: NEW }, "win32", { FREEHAND_WEB_IDLE_S: "180" });
    await h.launch();
    assert.equal(h.idle, "180");
    assert.equal(h.interval, 45_000);
  }
  {
    const h = harness();
    const blank = { resize: () => ({ toBitmap: () => Buffer.from([15, 15, 17, 255, 15, 15, 17, 255]) }) };
    const page = { resize: () => ({ toBitmap: () => Buffer.from([15, 15, 17, 255, 230, 230, 232, 255]) }) };
    let captures = 0, checks = 0, paints = 0;
    const loading = script => {
      if (script.includes("requestAnimationFrame")) { paints++; return; }
      assert.match(script, /splash/);
      assert.match(script, /iconsAsking/);
      return ++checks === 1;
    };
    assert.equal(await h.frame(() => ++captures === 1 ? blank : page, loading), page);
    assert.equal(checks, 3);
    assert.equal(captures, 2);
    assert.equal(paints, 2);
    await assert.rejects(h.frame(() => blank), /blank/);

    // Nonblank text alone used to let an installation with only initials pass.
    const screen = { getElementById: () => null,
      querySelector: selector => selector.includes(".initial") ? {} : null };
    const render = script => vm.runInNewContext(script, { document: screen, iconsAsking: false });
    await assert.rejects(h.frame(() => page, render), /service icons/);
  }
  for (const stale of [false, undefined]) {
    const h = harness({ url: NEW, stale });
    await h.launch();
    assert.equal(h.idle, undefined);
    assert.equal(h.interval, 60_000);
    h.health = { busy: false };
    await h.tick();
    assert.equal(h.starts.length, 1, "a current service is not restarted; older CLIs may omit stale");
    assert.equal(h.notices.length, 0);
  }

  {
    const h = harness({ url: OLD, stale: true });
    await h.launch();
    assert.match(h.notices.at(-1), /when running tasks finish/);
    await h.tick();
    await h.tick();
    h.health = {};
    await h.tick();
    assert.equal(h.starts.length, 1, "busy or unknown status must not trigger a restart");
    assert.equal(h.inert(), false);
    h.health = { busy: false };
    h.outputs.push({ url: NEW, stale: false });
    const flushing = deferred();
    h.flush = () => flushing.promise;
    const switching = h.tick();
    await settle();
    assert.equal(h.inert(), true);
    assert.equal(h.starts.length, 1, "draft flush must finish before the service is replaced");
    const concurrent = h.restart();
    await h.tick();
    assert.equal(h.events.filter((event) => event === "save").length, 1, "restart attempts are serialized");
    flushing.resolve(true);
    await Promise.all([switching, concurrent]);
    assert.equal(h.state().address, NEW);
    assert.equal(h.state().allowedOrigin, "http://127.0.0.1:8124");
    assert.equal(h.state().serviceStale, false);
    assert.equal(h.inert(), false);
    assert.deepEqual(h.loads, [OLD + "#session/s1", NEW + "#session/s1"]);
    assert.deepEqual(h.events, ["start", "load", "keep", "save", "flush", "flushed", "start", "replay", "load"]);
    assert.deepEqual(h.saved, { "freehand.drafts": { s1: "unsent draft" } });
    await h.tick();
    assert.equal(h.starts.length, 2, "successful replacement clears the pending update");
  }

  {
    const h = harness({ url: OLD, stale: true });
    await h.launch();
    h.health = { busy: false };
    h.outputs.push({ url: OLD, stale: true });
    await h.tick();
    assert.equal(h.state().serviceStale, true);
    assert.equal(h.inert(), false);
    assert.equal(h.loads.length, 1, "a task starting after the heartbeat keeps its page and stream");
    assert.match(h.notices.at(-1), /when running tasks finish/);
    h.health = { busy: true };
    await h.tick();
    assert.equal(h.starts.length, 2);
    h.health = { busy: false };
    h.outputs.push({ url: NEW, stale: false });
    await h.tick();
    assert.equal(h.state().address, NEW, "deferred replacement is retried when it becomes idle again");
  }

  {
    const h = harness({ url: OLD, stale: true });
    await h.launch();
    h.health = { busy: false };
    h.outputs.push(new Error("Startup failed"));
    await h.tick();
    assert.equal(h.state().serviceStale, true);
    assert.equal(h.state().restarting, null);
    assert.equal(h.inert(), false);
    assert.equal(h.loads.length, 1);
    h.outputs.push({ url: NEW, stale: false });
    await h.tick();
    assert.equal(h.state().address, NEW, "startup failure does not lose the pending replacement");
  }

  for (const unavailable of [false, true]) {
    const h = harness({ url: OLD, stale: false });
    await h.launch();
    h.health = unavailable ? {} : new Error("Service unavailable");
    h.unavailable = unavailable;
    await h.tick();
    assert.equal(h.starts.length, 1, "one missed heartbeat is tolerated");
    h.outputs.push({ url: NEW, stale: false });
    await h.tick();
    assert.equal(h.state().address, NEW, "two missed heartbeats still recover a lost service");
  }

  {
    const h = harness({ url: OLD, stale: true });
    await h.launch();
    h.pingGate = deferred();
    const checking = h.tick();
    await h.tick();
    assert.equal(h.pings, 1, "slow heartbeats must not overlap");
    h.pingGate.resolve();
    await checking;
    h.close();
    await h.tick();
    assert.equal(h.pings, 1, "closing the window leaves running tasks alone");
  }
}
check().then(() => console.log("ok")).catch((error) => { console.error(error); process.exitCode = 1; });
