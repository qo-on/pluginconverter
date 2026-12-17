#!/usr/bin/env node
// Dev-only browser checks for the pluginconverter site. Zero npm dependencies (Node 24, global WebSocket/fetch).
// Usage: node tools/verify_site.js [--out DIR] [--site-dir DIR] [--chrome PATH] [--python PATH] [--no-screenshots] [--verbose]
"use strict";

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const argv = process.argv.slice(2);
const opts = {};
for (let i = 0; i < argv.length; i += 1) {
  const arg = argv[i];
  if (!arg.startsWith("--")) continue;
  const key = arg.slice(2);
  if (["verbose", "no-screenshots", "headed", "keep"].includes(key)) {
    opts[key] = true;
  } else {
    opts[key] = argv[i + 1];
    i += 1;
  }
}

const SITE_DIR = path.resolve(opts["site-dir"] || path.join(__dirname, "..", "site"));
const OUT_DIR = path.resolve(opts.out || path.join(os.tmpdir(), "pluginconverter-verify"));
const PYTHON = opts.python || (process.platform === "win32" ? "python" : "python3");
const CHROME = opts.chrome || defaultChrome();
const SHOTS = !opts["no-screenshots"];
const VERBOSE = Boolean(opts.verbose);

const checks = [];
const consoleErrors = [];
const notes = [];

function check(name, ok, detail) {
  checks.push({ name, ok: Boolean(ok), detail: detail === undefined ? "" : String(detail) });
  if (!ok || VERBOSE) console.log(`${ok ? "ok   " : "FAIL "}${name}${detail !== undefined ? "  " + detail : ""}`);
}

function defaultChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ].filter(Boolean);
  return candidates.find((candidate) => fs.existsSync(candidate)) || "chrome";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function waitForHttp(url, timeoutMs = 15000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const attempt = () => {
      http
        .get(url, (response) => {
          response.resume();
          if (response.statusCode === 200) resolve();
          else retry();
        })
        .on("error", retry);
    };
    const retry = () => {
      if (Date.now() - started > timeoutMs) reject(new Error(`timeout waiting for ${url}`));
      else setTimeout(attempt, 150);
    };
    attempt();
  });
}

class Cdp {
  constructor(url) {
    this.url = url;
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    this.socket = null;
  }

  async open() {
    await new Promise((resolve, reject) => {
      const socket = new WebSocket(this.url);
      this.socket = socket;
      socket.addEventListener("open", () => resolve());
      socket.addEventListener("error", (event) => reject(new Error(`CDP socket error: ${event.message || "unknown"}`)));
      socket.addEventListener("message", (event) => this.onMessage(JSON.parse(event.data)));
    });
  }

  onMessage(message) {
    if (message.id && this.pending.has(message.id)) {
      const { resolve, reject, timer } = this.pending.get(message.id);
      clearTimeout(timer);
      this.pending.delete(message.id);
      if (message.error) reject(new Error(`${message.error.message} (${message.error.code})`));
      else resolve(message.result);
      return;
    }
    const key = `${message.sessionId || ""}:${message.method}`;
    for (const handler of this.handlers.get(key) || []) handler(message.params);
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId++;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP timeout: ${method}`));
      }, 20000);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify(payload));
    });
  }

  waitFor(method, sessionId, timeoutMs = 20000) {
    return new Promise((resolve, reject) => {
      const key = `${sessionId || ""}:${method}`;
      const list = this.handlers.get(key) || [];
      const timer = setTimeout(() => {
        const remaining = (this.handlers.get(key) || []).filter((item) => item !== handler);
        this.handlers.set(key, remaining);
        reject(new Error(`CDP event timeout: ${method}`));
      }, timeoutMs);
      const handler = (params) => {
        clearTimeout(timer);
        const remaining = (this.handlers.get(key) || []).filter((item) => item !== handler);
        this.handlers.set(key, remaining);
        resolve(params);
      };
      list.push(handler);
      this.handlers.set(key, list);
    });
  }

  close() {
    try {
      this.socket.close();
    } catch (error) {
      // already closed
    }
  }
}

async function evaluate(cdp, sessionId, expression) {
  const result = await cdp.send(
    "Runtime.evaluate",
    { expression, awaitPromise: true, returnByValue: true },
    sessionId,
  );
  if (result.exceptionDetails) {
    throw new Error(`evaluate failed: ${result.exceptionDetails.text}`);
  }
  return result.result ? result.result.value : undefined;
}

async function openPage(cdp, base, url, viewport, reducedMotion) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const session = sessionId;
  await cdp.send("Page.enable", {}, session);
  await cdp.send("Runtime.enable", {}, session);
  await cdp.send("Log.enable", {}, session);
  cdp.waitFor("Runtime.exceptionThrown", session).catch(() => null);
  await cdp.send(
    "Page.addScriptToEvaluateOnNewDocument",
    {
      source: `
        window.__pcErrors = [];
        window.addEventListener("error", (event) => window.__pcErrors.push(String(event.message || event.description || "error")));
        window.addEventListener("unhandledrejection", (event) => window.__pcErrors.push("rejection: " + String(event.reason)));
      `,
    },
    session,
  );
  if (session) {
    // runtime console errors through Log/Runtime events
  }
  const listener = (params) => consoleErrors.push(String(params.exceptionDetails && params.exceptionDetails.text));
  cdp.handlers.set(`${session}:Runtime.exceptionThrown`, [listener]);
  const logListener = (params) => {
    if (params.entry && params.entry.level === "error") consoleErrors.push(String(params.entry.text));
  };
  const existingLog = cdp.handlers.get(`${session}:Log.entryAdded`) || [];
  existingLog.push(logListener);
  cdp.handlers.set(`${session}:Log.entryAdded`, existingLog);
  await cdp.send("Emulation.setDeviceMetricsOverride",
    { width: viewport.width, height: viewport.height, deviceScaleFactor: 1, mobile: viewport.width < 600 },
    session);
  await cdp.send("Emulation.setEmulatedMedia",
    { features: [{ name: "prefers-reduced-motion", value: reducedMotion ? "reduce" : "no-preference" }] },
    session);
  const loaded = cdp.waitFor("Page.loadEventFired", session);
  await cdp.send("Page.navigate", { url }, session);
  await loaded;
  await evaluate(cdp, session, "document.readyState === 'complete' ? true : new Promise(r => window.addEventListener('load', () => r(true)))");
  await evaluate(cdp, session, "document.fonts && document.fonts.ready ? document.fonts.ready.then(() => true) : true");
  return { session, targetId };
}

async function canvasHash(cdp, session) {
  return evaluate(cdp, session, `(() => {
    const canvas = document.querySelector("[data-matrix-canvas]");
    if (!canvas) return "missing";
    const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    let sum = 0, lit = 0, levels = new Set();
    for (let i = 3; i < data.length; i += 4) {
      if (data[i] > 0) { lit += 1; levels.add(data[i]); }
      sum = (sum * 31 + data[i]) >>> 0;
    }
    return JSON.stringify({ w: canvas.width, h: canvas.height, lit, levels: levels.size, hash: sum });
  })()`);
}

async function screenshot(cdp, session, name) {
  if (!SHOTS) return;
  const { data } = await cdp.send("Page.captureScreenshot", { format: "png" }, session);
  fs.writeFileSync(path.join(OUT_DIR, `${name}.png`), Buffer.from(data, "base64"));
}

async function main() {
  if (!fs.existsSync(SITE_DIR)) throw new Error(`site dir not found: ${SITE_DIR}`);
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const port = await freePort();
  const server = spawn(PYTHON, ["-m", "http.server", String(port), "--bind", "127.0.0.1", "--directory", SITE_DIR], {
    stdio: "ignore",
    windowsHide: true,
  });
  const base = `http://127.0.0.1:${port}/`;
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "pc-chrome-"));
  let chrome = null;
  let cdp = null;
  const report = { url: base, checks, consoleErrors, notes, screenshots: [] };
  try {
    await waitForHttp(base);
    const args = [
      "--headless=new",
      "--disable-gpu",
      "--no-first-run",
      "--no-default-browser-check",
      "--hide-scrollbars",
      "--disable-extensions",
      "--remote-debugging-port=0",
      `--user-data-dir=${profile}`,
      "about:blank",
    ];
    chrome = spawn(CHROME, args, { stdio: "ignore", windowsHide: true });
    const portFile = path.join(profile, "DevToolsActivePort");
    const started = Date.now();
    while (!fs.existsSync(portFile) || fs.readFileSync(portFile, "utf8").split("\n").length < 2) {
      if (Date.now() - started > 20000) throw new Error("Chrome did not expose DevToolsActivePort");
      await sleep(150);
    }
    const [debugPort, wsPath] = fs.readFileSync(portFile, "utf8").trim().split("\n");
    cdp = new Cdp(`ws://127.0.0.1:${debugPort}${wsPath}`);
    await cdp.open();

    for (const language of ["en", "ru"]) {
      const url = language === "ru" ? `${base}ru/` : base;
      const page = await openPage(cdp, base, url, { width: 1440, height: 900 }, false);
      const { session } = page;
      await sleep(1800);
      const title = await evaluate(cdp, session, "document.title");
      check(`${language}: title is pluginconverter`, title === "pluginconverter", title);
      const h1 = await evaluate(cdp, session, "document.querySelector('h1#hero-title')?.textContent.trim()");
      check(`${language}: headline is real text plugin-converter`, h1 === "plugin-converter", h1);
      const h1HasCanvas = await evaluate(cdp, session, "Boolean(document.querySelector('h1#hero-title canvas'))");
      check(`${language}: headline is not a canvas image`, h1HasCanvas === false, String(h1HasCanvas));
      const state = JSON.parse(await canvasHash(cdp, session));
      check(`${language}: background matrix drawn`, state.lit > 50, JSON.stringify(state));
      check(`${language}: matrix uses four brightness levels`, state.levels === 4, `levels=${state.levels}`);
      check(`${language}: matrix grid is low-res and smooth`, state.w >= 100 && state.h >= 20, `${state.w}x${state.h}`);
      await sleep(700);
      const state2 = JSON.parse(await canvasHash(cdp, session));
      check(`${language}: matrix animates`, state2.hash !== state.hash, `${state.hash} -> ${state2.hash}`);
      const buttons = JSON.parse(await evaluate(cdp, session, `JSON.stringify({
        themeHidden: document.querySelector('[data-theme-toggle]').hidden,
        themePressed: document.querySelector('[data-theme-toggle]').getAttribute('aria-pressed'),
        themeLabel: document.querySelector('[data-theme-toggle]').textContent.trim(),
        matrixHidden: document.querySelector('[data-matrix-toggle]').hidden,
        matrixPressed: document.querySelector('[data-matrix-toggle]').getAttribute('aria-pressed'),
        matrixLabel: document.querySelector('[data-matrix-toggle]').textContent.trim(),
        theme: document.documentElement.dataset.theme,
      })`));
      const expectedLabels = language === "ru"
        ? ["Тёмная тема", "Движение матрицы"]
        : ["Dark theme", "Matrix motion"];
      check(`${language}: constant button labels`, buttons.themeLabel === expectedLabels[0] && buttons.matrixLabel === expectedLabels[1], JSON.stringify([buttons.themeLabel, buttons.matrixLabel]));
      check(`${language}: controls are visible`, !buttons.themeHidden && !buttons.matrixHidden);
      check(`${language}: theme-toggle pressed matches theme`, buttons.themePressed === String(buttons.theme === "dark"), buttons.themePressed);
      check(`${language}: motion pressed while running`, buttons.matrixPressed === "true", buttons.matrixPressed);

      // Pause the wordmark.
      await evaluate(cdp, session, "document.querySelector('[data-matrix-toggle]').click()");
      await sleep(200);
      const paused = JSON.parse(await canvasHash(cdp, session));
      const pressedAfterPause = await evaluate(cdp, session, "document.querySelector('[data-matrix-toggle]').getAttribute('aria-pressed')");
      await sleep(500);
      const paused2 = JSON.parse(await canvasHash(cdp, session));
      check(`${language}: motion toggle pauses`, paused.hash === paused2.hash && pressedAfterPause === "false", `${paused.hash} ${paused2.hash} pressed=${pressedAfterPause}`);
      await evaluate(cdp, session, "document.querySelector('[data-matrix-toggle]').click()");

      // Theme toggle + persistence.
      const before = await evaluate(cdp, session, "document.documentElement.dataset.theme");
      await evaluate(cdp, session, "document.querySelector('[data-theme-toggle]').click()");
      await sleep(150);
      const after = JSON.parse(await evaluate(cdp, session, `JSON.stringify({
        theme: document.documentElement.dataset.theme,
        stored: localStorage.getItem("pluginconverter-theme"),
        color: document.querySelector('meta[name="theme-color"]').content,
        pressed: document.querySelector('[data-theme-toggle]').getAttribute('aria-pressed'),
        paper: getComputedStyle(document.documentElement).getPropertyValue('--paper').trim(),
      })`));
      check(`${language}: theme toggle flips theme`, after.theme !== before && after.stored === after.theme, JSON.stringify(after));
      check(`${language}: theme-color meta follows`, after.color === (after.theme === "dark" ? "#14130F" : "#F2EFE6"), after.color);
      check(`${language}: theme pressed state follows`, after.pressed === String(after.theme === "dark"), after.pressed);
      await screenshot(cdp, session, `${language}-dark`);
      await cdp.send("Page.reload", {}, session);
      await sleep(1200);
      const persisted = await evaluate(cdp, session, "document.documentElement.dataset.theme");
      check(`${language}: theme persists across reload`, persisted === after.theme, persisted);
      await screenshot(cdp, session, `${language}-light2`);
      // Restore default theme for the remaining checks.
      if (persisted === "dark") await evaluate(cdp, session, "document.querySelector('[data-theme-toggle]').click()");
      const overflowErrors = [];
      for (const width of [390, 360, 320]) {
        await cdp.send("Emulation.setDeviceMetricsOverride", { width, height: 800, deviceScaleFactor: 1, mobile: true }, session);
        await sleep(350);
        const layout = JSON.parse(await evaluate(cdp, session, `JSON.stringify({
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
          wordWidth: Math.round(document.querySelector('[data-wordmark]').getBoundingClientRect().width),
          canvas: (() => { const c = document.querySelector('[data-wordmark-canvas]'); return c ? c.width + "x" + c.height : "none"; })(),
          menuVisible: getComputedStyle(document.querySelector('details.menu')).display !== "none",
        })`));
        if (layout.scrollWidth > layout.innerWidth + 1) overflowErrors.push({ width, ...layout });
        if (width === 360) await screenshot(cdp, session, `${language}-360`);
        if (width === 360) {
          check(`${language}: mobile menu visible at 360px`, layout.menuVisible, JSON.stringify(layout));
          check(`${language}: canvas is rebuilt for mobile`, layout.canvas !== "none", layout.canvas);
        }
      }
      check(`${language}: no horizontal overflow at 390/360/320`, overflowErrors.length === 0, JSON.stringify(overflowErrors));
      await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }, session);
      await sleep(400);
      const errors = await evaluate(cdp, session, "Array.isArray(window.__pcErrors) ? window.__pcErrors : []");
      check(`${language}: no page errors`, Array.isArray(errors) && errors.length === 0, JSON.stringify(errors));
      await screenshot(cdp, session, `${language}-1440`);
      const bad = await evaluate(cdp, session, "Array.from(document.images).filter(i => !i.complete || i.naturalWidth === 0).map(i => i.src)");
      check(`${language}: product screenshot loaded`, Array.isArray(bad) && bad.length === 0, JSON.stringify(bad));
      await cdp.send("Target.closeTarget", { targetId: page.targetId });

      // Reduced motion page.
      const reduced = await openPage(cdp, base, url, { width: 1440, height: 900 }, true);
      await sleep(1500);
      const reducedState = JSON.parse(await evaluate(cdp, reduced.session, `JSON.stringify({
        motionHidden: getComputedStyle(document.querySelector('[data-matrix-toggle]')).display === "none" || document.querySelector('[data-matrix-toggle]').hidden,
        themeHidden: getComputedStyle(document.querySelector('[data-theme-toggle]')).display === "none" || document.querySelector('[data-theme-toggle]').hidden,
      })`));
      const reducedA = JSON.parse(await canvasHash(cdp, reduced.session));
      await sleep(600);
      const reducedB = JSON.parse(await canvasHash(cdp, reduced.session));
      check(`${language}: reduced motion hides the motion toggle only`, reducedState.motionHidden && !reducedState.themeHidden, JSON.stringify(reducedState));
      check(`${language}: reduced motion draws a static matrix`, reducedA.hash === reducedB.hash && reducedA.lit > 50, JSON.stringify(reducedA));
      await screenshot(cdp, reduced.session, `${language}-reduced`);
      await cdp.send("Target.closeTarget", { targetId: reduced.targetId });
    }

    // Skip link focus on the English page.
    const keyboard = await openPage(cdp, base, base, { width: 1440, height: 900 }, false);
    await sleep(800);
    await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }, keyboard.session);
    await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }, keyboard.session);
    const focus = JSON.parse(await evaluate(cdp, keyboard.session, `JSON.stringify({
      tag: document.activeElement.tagName,
      cls: document.activeElement.className,
      outline: getComputedStyle(document.activeElement).outlineStyle,
      width: getComputedStyle(document.activeElement).outlineWidth,
    })`));
    check("keyboard: first Tab reaches the skip link", focus.cls === "skip-link", JSON.stringify(focus));
    check("keyboard: skip link focus ring is visible", focus.outline !== "none" && parseFloat(focus.width) >= 2, JSON.stringify(focus));
    await cdp.send("Target.closeTarget", { targetId: keyboard.targetId });

    check("no browser console errors", consoleErrors.length === 0, JSON.stringify(consoleErrors.slice(0, 5)));
  } catch (error) {
    notes.push(`error: ${error.stack || error}`);
    check("verification run completed", false, String(error.message || error));
  } finally {
    if (cdp) {
      try {
        await cdp.send("Browser.close");
      } catch (error) {
        // ignore
      }
      cdp.close();
    }
    if (chrome) chrome.kill();
    server.kill();
    if (!opts.keep) {
      try {
        fs.rmSync(profile, { recursive: true, force: true });
      } catch (error) {
        // ignore
      }
    }
  }
  if (SHOTS) {
    try {
      report.screenshots = fs.readdirSync(OUT_DIR).filter((name) => name.endsWith(".png")).sort();
    } catch (error) {
      report.screenshots = [];
    }
  }
  const ok = checks.every((item) => item.ok);
  report.ok = ok;
  report.summary = { total: checks.length, failed: checks.filter((item) => !item.ok).length };
  fs.writeFileSync(path.join(OUT_DIR, "summary.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report.summary));
  console.log(`screenshots: ${OUT_DIR}`);
  process.exit(ok ? 0 : 1);
}

main().catch((error) => {
  console.error(error.stack || error);
  process.exit(2);
});
