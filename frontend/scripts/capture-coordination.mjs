/**
 * Phase 18 screenshot review: the real page, painted by real Chrome.
 *
 * Serves the working tree with Vite, opens it in headless Chrome, and answers
 * the page's API requests *inside the browser* from the synthetic fixtures in
 * `coordination-fixtures.mjs` - so no backend, no company data, and no fixture
 * anywhere near the production code path. `Date` is frozen at 3 September 2026
 * 12:00 in Israel before the page's own scripts run.
 *
 * Each state is captured at the reference's own viewport and written to
 * `docs/phases/18/captures/`, together with a stacked comparison image -
 * reference above, implementation below - for the side-by-side review.
 *
 * One state is captured twice, once with the *browser* in Los Angeles, and the
 * two captures are compared byte for byte: every date on this page is formatted
 * in the application zone, so the browser's zone must change nothing.
 *
 * Usage
 *   node scripts/capture-coordination.mjs [--only=VIS-01,VIS-05] [--verbose]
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
  CLOUD_MIGRATION,
  FROZEN_NOW,
  RELATED,
  SEPTEMBER,
  TEN_AT_ONCE,
  recordResponse,
  windowResponse,
} from "./coordination-fixtures.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const FRONTEND = join(HERE, "..");
const PHASE = join(FRONTEND, "..", "docs", "phases", "18");
const OUT = join(PHASE, "captures");

const argv = process.argv.slice(2);
const VERBOSE = argv.includes("--verbose");
const ONLY = argv
  .find((a) => a.startsWith("--only="))
  ?.slice(7)
  .split(",");

/**
 * Live mode: `--live-api=http://localhost:8001/api --out=<dir>` drives the page
 * against a running CloudVision API instead of the fixtures, with the real
 * clock. Its captures hold real records, so they go wherever `--out` says -
 * never into the repository.
 */
const LIVE_API = argv.find((a) => a.startsWith("--live-api="))?.slice(11);
const LIVE_OUT = argv.find((a) => a.startsWith("--out="))?.slice(6);
const LIVE_PORT = 5390;

/** An expression evaluated in the page before each capture, for diagnosing layout. */
const PROBE = argv.find((a) => a.startsWith("--probe="))?.slice(8);

const MODAL = `/coordination?activity=${CLOUD_MIGRATION.sys_id}`;

const STATES = [
  { id: "VIS-01", path: "/coordination", viewport: [1942, 809], reference: "only_next_week.png" },
  {
    id: "VIS-02",
    path: "/coordination?time=presets&from=1&to=3",
    viewport: [2048, 682],
    reference: "nextWeek_next2Weeks_next3Weeks.png",
  },
  {
    id: "VIS-03",
    path: "/coordination?time=calendar&view=day&date=2026-09-08",
    viewport: [1944, 809],
    reference: "all_day.png",
  },
  {
    id: "VIS-04",
    path: "/coordination?time=calendar&view=month&date=2026-09-08",
    viewport: [1944, 809],
    reference: "all_month.png",
  },
  { id: "VIS-05", path: MODAL, viewport: [1344, 752], reference: "open_record.png" },
  { id: "VIS-06", path: "/coordination?time=presets&from=0&to=1", viewport: [1944, 809] },
  { id: "VIS-07", path: "/coordination?time=presets&from=1&to=2", viewport: [1944, 809] },
  {
    id: "VIS-08",
    path: "/coordination?time=calendar&view=week&date=2026-09-08",
    viewport: [1944, 809],
  },
  {
    id: "VIS-09",
    path: "/coordination?time=calendar&view=day&date=2026-09-08",
    viewport: [1944, 809],
    data: TEN_AT_ONCE,
  },
  {
    id: "VIS-10",
    path: "/coordination?time=calendar&view=month&date=2026-09-08",
    viewport: [1944, 809],
    fullPage: true,
  },
  { id: "VIS-11-1440", path: "/coordination?time=presets&from=1&to=3", viewport: [1440, 900] },
  { id: "VIS-12-narrow", path: "/coordination", viewport: [800, 1000] },
  { id: "VIS-13-modal-narrow", path: MODAL, viewport: [800, 1000] },
  {
    id: "VIS-14-four-weeks",
    path: "/coordination?time=presets&from=0&to=3",
    viewport: [1944, 809],
  },
  {
    id: "VIS-01-LA",
    path: "/coordination",
    viewport: [1942, 809],
    browserZone: "America/Los_Angeles",
  },
  // The mouse resting over the board: the spotlight glow.
  { id: "VIS-15-spotlight", path: "/coordination", viewport: [1942, 809], hover: [1180, 430] },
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
  const port = LIVE_API ? LIVE_PORT : 5400 + Math.floor(Math.random() * 300);
  const vite = join(FRONTEND, "node_modules", "vite", "bin", "vite.js");
  if (!existsSync(vite)) bail(2, "vite is not installed - run `npm install` first");
  const child = spawn(process.execPath, [vite, "--port", String(port), "--strictPort"], {
    cwd: FRONTEND,
    stdio: VERBOSE ? "inherit" : "ignore",
    env: LIVE_API ? { ...process.env, VITE_API_BASE_URL: LIVE_API } : process.env,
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
      `--user-data-dir=${join(tmpdir(), `cv-coord-${Date.now()}`)}`,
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
    if (message.method === "Fetch.requestPaused") void answer(message.params);
  });
  const { targetId } = await call("Target.createTarget", { url: "about:blank" });
  ({ sessionId } = await call("Target.attachToTarget", { targetId, flatten: true }));
  await call("Page.enable");
  await call("Runtime.enable");
  if (LIVE_API) return;
  await call("Fetch.enable", {
    patterns: [{ urlPattern: "*localhost:8000/api/*", requestStage: "Request" }],
  });
  // Frozen before any page script runs.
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
  const status = body === null ? 404 : 200;
  await call("Fetch.fulfillRequest", {
    requestId,
    responseCode: status,
    responseHeaders: [
      { name: "Content-Type", value: "application/json" },
      { name: "Access-Control-Allow-Origin", value: "*" },
    ],
    body: Buffer.from(JSON.stringify(body ?? { detail: "Not found" })).toString("base64"),
  });
}

function responder(items) {
  return (url) => {
    const path = url.pathname.replace(/^\/api/, "");
    if (path === "/ui-config") {
      return { timezone: "Asia/Jerusalem", servicenow_base_url: "https://example.service-now.com" };
    }
    if (path === "/activity-coordination/activities") {
      return windowResponse(
        items,
        url.searchParams.get("start_date"),
        url.searchParams.get("end_date_exclusive"),
      );
    }
    const known = [...SEPTEMBER, ...TEN_AT_ONCE];
    if (path === "/activity-coordination/records") {
      // The background load: every activity's record, twenty to a request.
      const ids = (url.searchParams.get("ids") ?? "").split(",");
      return {
        records: ids.flatMap((id) => {
          const found = known.find((a) => a.sys_id === id);
          return found ? [recordResponse(found)] : [];
        }),
        unknown: ids.filter((id) => !known.some((a) => a.sys_id === id)),
      };
    }
    // The rows after a section's first ones ("load more"): the fixtures' sections
    // fit in their first rows, so there is nothing after them.
    const related = /^\/activity-coordination\/activities\/([^/]+)\/related\/([^/]+)$/.exec(path);
    if (related) return RELATED[related[2]] ?? null;
    const detail = /^\/activity-coordination\/activities\/([^/]+)$/.exec(path);
    if (detail) {
      const found = known.find((a) => a.sys_id === detail[1]);
      return found ? recordResponse(found) : null;
    }
    return null;
  };
}

// --- capture -----------------------------------------------------------------

const evaluate = async (expression) =>
  (await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result
    ?.value;

/** A PNG's pixel size, read from its IHDR chunk. */
function pngSize(bytes) {
  return [bytes.readUInt32BE(16), bytes.readUInt32BE(20)];
}

async function capture(base, state) {
  // The reference's own size wins over the one the specification recorded:
  // the owner has since replaced some of the images, and comparing at the
  // wrong viewport would measure a difference nobody drew.
  if (state.reference) state.viewport = pngSize(readFileSync(join(PHASE, state.reference)));
  const [width, height] = state.viewport;
  respondWith = responder(state.data ?? SEPTEMBER);
  await call("Emulation.setTimezoneOverride", {
    timezoneId: state.browserZone ?? "Asia/Jerusalem",
  });
  await call("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await call("Page.navigate", { url: `${base}${state.path}` });
  for (let i = 0; i < 40; i += 1) {
    await sleep(250);
    const ready = await evaluate(
      `Boolean(document.querySelector('.coord-board:not([aria-busy="true"])')) && !document.querySelector('.coord-dialog .coord-note[role="status"]')`,
    );
    if (ready) break;
  }
  await sleep(700);
  if (state.hover) {
    const [x, y] = state.hover;
    await call("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, pointerType: "mouse" });
    await sleep(500);
  } else {
    // Park the pointer outside the page so no capture shows a stray glow.
    await call("Input.dispatchMouseEvent", {
      type: "mouseMoved",
      x: 0,
      y: 0,
      pointerType: "mouse",
    });
  }
  if (PROBE) console.log(`  probe ${state.id}:`, JSON.stringify(await evaluate(PROBE)));
  let params = { format: "png" };
  if (state.fullPage) {
    const size = await evaluate(
      `({ w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight })`,
    );
    params = {
      format: "png",
      captureBeyondViewport: true,
      clip: { x: 0, y: 0, width: size.w, height: size.h, scale: 1 },
    };
  }
  const { data } = await call("Page.captureScreenshot", params);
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

/** The live review: real records from the development mirror and instance. */
const LIVE_STATES = [
  {
    id: "LIVE-01-month",
    path: "/coordination?time=calendar&view=month&date=2026-09-01",
    viewport: [1944, 1100],
    fullPage: true,
  },
  {
    id: "LIVE-02-dense-day",
    path: "/coordination?time=calendar&view=day&date=2026-09-04",
    viewport: [1944, 809],
  },
  {
    id: "LIVE-03-weeks",
    path: "/coordination?time=calendar&view=week&date=2026-09-06",
    viewport: [1944, 809],
  },
  {
    id: "LIVE-04-current-week",
    path: "/coordination?time=presets&from=0&to=0",
    viewport: [1944, 809],
  },
  {
    id: "LIVE-05-record",
    path: "/coordination?time=calendar&view=week&date=2026-09-13&activity=48401f08c3530750d3819a2ed4013187",
    viewport: [1344, 752],
  },
];

async function main() {
  const out = LIVE_API ? LIVE_OUT : OUT;
  if (!out) bail(2, "live mode needs --out=<directory outside the repository>");
  mkdirSync(out, { recursive: true });
  const base = await startServer();
  await openBrowser();
  const hashes = {};
  const pool = LIVE_API ? LIVE_STATES : STATES;
  const states = ONLY ? pool.filter((s) => ONLY.includes(s.id)) : pool;
  for (const state of states) {
    const shot = await capture(base, state);
    writeFileSync(join(out, `${state.id}.png`), shot);
    if (LIVE_API) {
      console.log(`  ${state.id}`);
      continue;
    }
    hashes[state.id] = createHash("sha256").update(shot).digest("hex");
    console.log(
      `  ${state.id.padEnd(20)} ${state.viewport.join("x").padEnd(10)} ${hashes[state.id].slice(0, 16)}`,
    );
    if (state.reference) {
      const reference = readFileSync(join(PHASE, state.reference));
      writeFileSync(join(OUT, `${state.id}.compare.png`), await compose(reference, shot));
    }
  }
  if (hashes["VIS-01"] && hashes["VIS-01-LA"]) {
    const same = hashes["VIS-01"] === hashes["VIS-01-LA"];
    console.log(`\n  browser in Los Angeles renders the identical board: ${same ? "yes" : "NO"}`);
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
