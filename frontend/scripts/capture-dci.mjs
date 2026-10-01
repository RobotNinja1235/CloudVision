/**
 * Phase 20 screenshot review: the real DCI page, painted by real Chrome.
 *
 * **Fixture mode** (default) serves the working tree with Vite, opens it in
 * headless Chrome, and answers the page's `/api/*` requests *inside the
 * browser* from the synthetic data in `dci-fixtures.mjs` - no backend, no
 * source data, and no fixture near the production code path. `Date` is frozen
 * before the page's own scripts run. Each state is written to
 * `docs/phases/20/captures/`; the two reference states also get a stacked
 * comparison image - reference above, implementation below.
 *
 * The overview is captured a second time with the *browser* in Los Angeles and
 * the two are compared byte for byte: every instant on the page is written in
 * the application zone, so the browser's zone must change nothing.
 *
 * **Live mode** (`--live=http://localhost:5173 --out=<dir>`) drives an already
 * running frontend against its real API, with the real clock. Its captures
 * describe real monitoring data, so they go wherever `--out` says - never into
 * the repository.
 *
 * Usage
 *   node scripts/capture-dci.mjs [--only=DCI-01,DCI-02] [--verbose]
 *   node scripts/capture-dci.mjs --live=http://localhost:5173 --out=<dir>
 *
 * Exit codes: 0 captured, 1 the timezone-independence check failed, 2 could not run.
 */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  EMPTY,
  FIVE_SITES,
  FROZEN_NOW,
  OVERVIEW,
  SELECTED,
  SIX,
  STALE,
  detail,
  history,
} from "./dci-fixtures.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const FRONTEND = join(HERE, "..");
const PHASE = join(FRONTEND, "..", "docs", "phases", "20");
const OUT = join(PHASE, "captures");

const argv = process.argv.slice(2);
const VERBOSE = argv.includes("--verbose");
const ONLY = argv
  .find((a) => a.startsWith("--only="))
  ?.slice(7)
  .split(",");
const LIVE = argv.find((a) => a.startsWith("--live="))?.slice(7);
const LIVE_OUT = argv.find((a) => a.startsWith("--out="))?.slice(6);

const REFERENCE_OVERVIEW = "PHASE_20_REFERENCE_OVERVIEW.png";
const REFERENCE_PAIR = "PHASE_20_REFERENCE_PAIR_DETAIL.png";

/** Click a pair tile (or list row) by id, from inside the page. */
const openPair = (id) => `document.querySelector('[data-dci-pair="${id}"]')?.click()`;
const openFirst = (selector) => `document.querySelector('${selector}')?.click()`;

const STATES = [
  { id: "DCI-01", topology: OVERVIEW, reference: REFERENCE_OVERVIEW },
  { id: "DCI-02", topology: SIX, reference: REFERENCE_PAIR, action: openPair(SELECTED.id) },
  { id: "DCI-03-six-pairs", topology: SIX, viewport: [1344, 752] },
  { id: "DCI-04-no-pairs", topology: EMPTY, viewport: [1344, 752] },
  { id: "DCI-05-stale", topology: STALE, viewport: [1344, 752] },
  { id: "DCI-06-five-sites", topology: FIVE_SITES, viewport: [1344, 752] },
  {
    id: "DCI-07-list",
    topology: OVERVIEW,
    viewport: [1344, 752],
    action: `[...document.querySelectorAll('.dci-view-toggle__button')].find((b) => b.textContent.includes('רשימה'))?.click()`,
  },
  {
    id: "DCI-08-drawer-1280",
    topology: SIX,
    viewport: [1280, 800],
    action: openPair(SELECTED.id),
  },
  {
    id: "DCI-09-drawer-1000",
    topology: SIX,
    viewport: [1000, 900],
    action: openPair(SELECTED.id),
  },
  { id: "DCI-10-mobile", topology: OVERVIEW, viewport: [390, 844], fullPage: true },
  {
    id: "DCI-11-mobile-drawer",
    topology: SIX,
    viewport: [390, 844],
    action: openPair(SELECTED.id),
  },
  { id: "DCI-12-page", topology: OVERVIEW, viewport: [1344, 752], fullPage: true },
  {
    id: "DCI-01-LA",
    topology: OVERVIEW,
    reference: REFERENCE_OVERVIEW,
    browserZone: "America/Los_Angeles",
  },
];

const LIVE_STATES = [
  { id: "LIVE-01-overview", viewport: [1344, 752] },
  { id: "LIVE-02-pair", viewport: [1344, 752], action: openFirst(".dci-tile--partial, .dci-tile") },
  { id: "LIVE-03-page", viewport: [1344, 752], fullPage: true },
  {
    id: "LIVE-04-drawer-1000",
    viewport: [1000, 900],
    action: openFirst(".dci-tile--partial, .dci-tile"),
  },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const bail = (code, message) => {
  console.error(message);
  process.exit(code);
};
const started = [];

// --- server ------------------------------------------------------------------

async function reachable(url) {
  try {
    return (await fetch(url, { signal: AbortSignal.timeout(2000) })).ok;
  } catch {
    return false;
  }
}

async function startServer() {
  if (LIVE) {
    if (!(await reachable(LIVE))) bail(2, `nothing answers at ${LIVE}`);
    return LIVE;
  }
  const port = 5400 + Math.floor(Math.random() * 300);
  const vite = join(FRONTEND, "node_modules", "vite", "bin", "vite.js");
  if (!existsSync(vite)) bail(2, "vite is not installed - run `npm install` first");
  const child = spawn(process.execPath, [vite, "--port", String(port), "--strictPort"], {
    cwd: FRONTEND,
    stdio: VERBOSE ? "inherit" : "ignore",
  });
  started.push(child);
  const base = `http://localhost:${port}`;
  for (let i = 0; i < 60; i += 1) {
    if (await reachable(base)) return base;
    await sleep(500);
  }
  bail(2, `the dev server did not come up on ${base}`);
}

// --- browser -----------------------------------------------------------------

let ws;
let nextId = 1;
let sessionId;
const pending = new Map();
let respondWith = () => null;

const call = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });

async function openBrowser() {
  const binary = [
    process.env.CHROME_PATH,
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
  ]
    .filter(Boolean)
    .find((p) => existsSync(p));
  if (!binary) bail(2, "no Chrome found; set CHROME_PATH");
  const port = 9300 + Math.floor(Math.random() * 400);
  const chrome = spawn(
    binary,
    [
      "--headless=new",
      `--remote-debugging-port=${port}`,
      "--hide-scrollbars",
      "--force-device-scale-factor=1",
      "--no-first-run",
      "--no-default-browser-check",
      `--user-data-dir=${join(tmpdir(), `cv-dci-${Date.now()}`)}`,
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  started.push(chrome);
  let url = null;
  for (let i = 0; i < 60 && !url; i += 1) {
    try {
      url = (await (await fetch(`http://127.0.0.1:${port}/json/version`)).json())
        .webSocketDebuggerUrl;
    } catch {
      await sleep(500);
    }
  }
  if (!url) bail(2, "Chrome did not expose a debugging endpoint");
  ws = new WebSocket(url);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(JSON.stringify(message.error)));
      else resolve(message.result);
      return;
    }
    // A request the page abandoned - a navigation, a superseded query - is gone
    // by the time it is answered; that is not a capture failure.
    if (message.method === "Fetch.requestPaused") answer(message.params).catch(() => {});
  });
  const { targetId } = await call("Target.createTarget", { url: "about:blank" });
  ({ sessionId } = await call("Target.attachToTarget", { targetId, flatten: true }));
  await call("Page.enable");
  await call("Runtime.enable");
  if (LIVE) return;
  await call("Fetch.enable", {
    patterns: [{ urlPattern: "*localhost:8000/api/*", requestStage: "Request" }],
  });
  await call("Page.addScriptToEvaluateOnNewDocument", {
    source: `(() => {
      const fixed = ${FROZEN_NOW};
      const Real = Date;
      class Frozen extends Real {
        constructor(...args) { if (args.length === 0) { super(fixed); } else { super(...args); } }
        static now() { return fixed; }
      }
      Frozen.UTC = Real.UTC;
      Frozen.parse = Real.parse;
      globalThis.Date = Frozen;
    })();`,
  });
}

async function answer({ requestId, request }) {
  const url = new URL(request.url);
  const body = respondWith(url);
  await call("Fetch.fulfillRequest", {
    requestId,
    responseCode: body === null ? 404 : 200,
    responseHeaders: [
      { name: "Content-Type", value: "application/json" },
      { name: "Access-Control-Allow-Origin", value: "*" },
    ],
    body: Buffer.from(JSON.stringify(body ?? { detail: "Not found" })).toString("base64"),
  });
}

function responder(topology) {
  return (url) => {
    const path = url.pathname.replace(/^\/api/, "");
    if (path === "/ui-config") return { timezone: "Asia/Jerusalem", servicenow_base_url: null };
    if (path === "/dci/topology") return topology;
    const pair = /^\/dci\/pairs\/([^/]+)$/.exec(path);
    if (pair) {
      const summary = topology.pairs.find((item) => item.id === pair[1]);
      return summary ? detail(summary) : null;
    }
    if (path === "/dci/history") {
      return history(
        url.searchParams.get("from"),
        url.searchParams.get("to"),
        url.searchParams.get("pair"),
      );
    }
    // Everything else the shell asks for answers empty; the page under review
    // does not depend on it.
    return {};
  };
}

// --- capture -----------------------------------------------------------------

const evaluate = async (expression) =>
  (await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result
    ?.value;

function pngSize(bytes) {
  return [bytes.readUInt32BE(16), bytes.readUInt32BE(20)];
}

const SETTLED = `Boolean(document.querySelector('.dci-stage, .dci-list, .dci-topology .panel__state'))
  && !document.querySelector('.dci-topology__loading, .dci-drawer__loading, .dci-history__loading')`;

async function settle() {
  for (let i = 0; i < 40; i += 1) {
    await sleep(250);
    if (await evaluate(SETTLED)) return;
  }
}

async function capture(base, state) {
  if (state.reference) state.viewport = pngSize(readFileSync(join(PHASE, state.reference)));
  const [width, height] = state.viewport;
  if (!LIVE) respondWith = responder(state.topology);
  await call("Emulation.setTimezoneOverride", {
    timezoneId: state.browserZone ?? "Asia/Jerusalem",
  });
  await call("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: width < 600,
  });
  await call("Page.navigate", { url: `${base}/dci` });
  await settle();
  if (state.action) {
    await evaluate(state.action);
    await settle();
  }
  // Chart entrances are about half a second; the capture waits them out.
  await sleep(900);
  await call("Input.dispatchMouseEvent", { type: "mouseMoved", x: 0, y: 0, pointerType: "mouse" });
  if (state.fullPage) {
    // The viewport grows to the page rather than the capture reaching beyond
    // it: headless Chrome painted Hebrew glyphs in reverse order in the
    // off-screen part of a `captureBeyondViewport` shot.
    const height = await evaluate(`document.documentElement.scrollHeight`);
    await call("Emulation.setDeviceMetricsOverride", {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: width < 600,
    });
    await sleep(800);
  }
  const { data } = await call("Page.captureScreenshot", { format: "png" });
  return Buffer.from(data, "base64");
}

/** Reference above, implementation below, each at its own size. */
async function compose(referenceBytes, shotBytes) {
  const value = await evaluate(`new Promise((resolve) => {
    const load = (b64) => new Promise((ok) => { const i = new Image(); i.onload = () => ok(i); i.src = "data:image/png;base64," + b64; });
    Promise.all([load("${referenceBytes.toString("base64")}"), load("${shotBytes.toString("base64")}")]).then(([a, b]) => {
      const gap = 24, label = 28;
      const c = document.createElement("canvas");
      c.width = Math.max(a.naturalWidth, b.naturalWidth);
      c.height = label + a.naturalHeight + gap + label + b.naturalHeight;
      const x = c.getContext("2d");
      x.fillStyle = "#ffffff"; x.fillRect(0, 0, c.width, c.height);
      x.fillStyle = "#101b53"; x.font = "bold 18px Segoe UI";
      x.fillText("REFERENCE", 8, 20);
      x.drawImage(a, 0, label);
      x.fillText("IMPLEMENTATION", 8, label + a.naturalHeight + gap + 20);
      x.drawImage(b, 0, label + a.naturalHeight + gap + label);
      resolve(c.toDataURL("image/png").split(",")[1]);
    });
  })`);
  return Buffer.from(value, "base64");
}

async function main() {
  const out = LIVE ? LIVE_OUT : OUT;
  if (!out) bail(2, "live mode needs --out=<directory outside the repository>");
  mkdirSync(out, { recursive: true });
  const base = await startServer();
  await openBrowser();
  const hashes = {};
  const pool = LIVE ? LIVE_STATES : STATES;
  const states = ONLY ? pool.filter((s) => ONLY.includes(s.id)) : pool;
  for (const state of states) {
    const shot = await capture(base, state);
    writeFileSync(join(out, `${state.id}.png`), shot);
    hashes[state.id] = createHash("sha256").update(shot).digest("hex");
    console.log(
      `  ${state.id.padEnd(22)} ${state.viewport.join("x").padEnd(10)} ${hashes[state.id].slice(0, 16)}`,
    );
    if (!LIVE && state.reference && !state.browserZone) {
      const reference = readFileSync(join(PHASE, state.reference));
      writeFileSync(join(out, `${state.id}.compare.png`), await compose(reference, shot));
    }
  }
  if (hashes["DCI-01"] && hashes["DCI-01-LA"]) {
    const same = hashes["DCI-01"] === hashes["DCI-01-LA"];
    console.log(`\n  browser in Los Angeles renders the identical page: ${same ? "yes" : "NO"}`);
    return same ? 0 : 1;
  }
  return 0;
}

let code = 2;
try {
  code = await main();
} catch (error) {
  console.error(`capture failed: ${error?.message ?? error}`);
} finally {
  try {
    ws?.close();
  } catch {
    /* gone */
  }
  for (const child of started) child.kill();
}
process.exit(code);
