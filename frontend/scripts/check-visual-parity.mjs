/**
 * The rendered-background gate.
 *
 * Every unit test in this repository passed while both dashboard backgrounds
 * were visibly wrong - one a flat pastel where the reference is a warm-to-deep
 * blue wash, the other pure white where the reference has a blue halo. Nothing
 * in a jsdom suite can see that: jsdom does not paint, so a gradient is a
 * string to it, and a string was all the tests ever checked.
 *
 * So this paints. It serves the working tree, opens it in real Chrome, reads
 * pixels out of the rendered page, and compares them against the golden
 * references in `visual-references/` - or, for a page whose background is a surface
 * rather than a picture, against the assertions in the contract. The contract - which points, which
 * bounds, and why - lives in `visual-parity-contract.mjs`.
 *
 * It needs no backend: a background paints whether or not the data behind it
 * loads, and the points deliberately avoid anything a request could change.
 *
 * Exit codes
 *   0  the rendered backgrounds match the references
 *   1  they do not - the report says which points and why
 *   2  the check could not run (no Chrome, no dev server, page never mounted)
 *
 * Usage
 *   node scripts/check-visual-parity.mjs [--base-url=http://localhost:5173]
 *                                        [--keep-shots] [--verbose]
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";

import {
  PAGES,
  VIEWPORT,
  envelopeFailure,
  luminance,
  saturation,
} from "./visual-parity-contract.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const FRONTEND = join(HERE, "..");
const REFERENCES = join(FRONTEND, "..", "visual-references");
const SHOTS = join(FRONTEND, ".visual-parity");

const argv = process.argv.slice(2);
const flag = (name) =>
  argv
    .find((a) => a.startsWith(`--${name}=`))
    ?.split("=")
    .slice(1)
    .join("=");
const KEEP_SHOTS = argv.includes("--keep-shots");
const VERBOSE = argv.includes("--verbose");
let baseUrl = flag("base-url") ?? null;

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].filter(Boolean);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const bail = (code, message) => {
  console.error(message);
  process.exit(code);
};

// --- the server ------------------------------------------------------------

const started = [];

async function reachable(url) {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(2000) });
    return response.ok;
  } catch {
    return false;
  }
}

/** Serve the working tree, unless the caller pointed us at a running server. */
async function ensureServer() {
  if (baseUrl) {
    if (!(await reachable(baseUrl))) bail(2, `nothing answering at ${baseUrl}`);
    return;
  }
  const port = 5300 + Math.floor(Math.random() * 400);
  const vite = join(FRONTEND, "node_modules", "vite", "bin", "vite.js");
  if (!existsSync(vite)) bail(2, "vite is not installed - run `npm install` first");
  const child = spawn(process.execPath, [vite, "--port", String(port), "--strictPort"], {
    cwd: FRONTEND,
    stdio: VERBOSE ? "inherit" : "ignore",
  });
  started.push(child);
  baseUrl = `http://localhost:${port}`;
  for (let i = 0; i < 60; i += 1) {
    if (await reachable(baseUrl)) return;
    await sleep(500);
  }
  bail(2, `the dev server did not come up on ${baseUrl}`);
}

// --- the browser -----------------------------------------------------------

let chrome;
let ws;
let nextId = 1;
const pending = new Map();
let sessionId;

const call = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });

async function openBrowser() {
  const binary = CHROME_CANDIDATES.find((p) => existsSync(p));
  if (!binary) {
    bail(
      2,
      "no Chrome found. Set CHROME_PATH to a Chrome or Chromium binary.\n" +
        `looked in:\n  ${CHROME_CANDIDATES.join("\n  ")}`,
    );
  }
  const port = 9200 + Math.floor(Math.random() * 500);
  chrome = spawn(
    binary,
    [
      "--headless=new",
      `--remote-debugging-port=${port}`,
      `--window-size=${VIEWPORT.width},${VIEWPORT.height}`,
      "--hide-scrollbars",
      "--force-device-scale-factor=1",
      "--no-first-run",
      "--no-default-browser-check",
      `--user-data-dir=${join(tmpdir(), `cv-visual-${Date.now()}`)}`,
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  started.push(chrome);

  let debuggerUrl = null;
  for (let i = 0; i < 60; i += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/version`, {
        signal: AbortSignal.timeout(1500),
      });
      debuggerUrl = (await response.json()).webSocketDebuggerUrl;
      break;
    } catch {
      await sleep(500);
    }
  }
  if (!debuggerUrl) bail(2, "Chrome did not expose a debugging endpoint");

  ws = new WebSocket(debuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const { resolve, reject } = pending.get(message.id);
    pending.delete(message.id);
    message.error ? reject(new Error(JSON.stringify(message.error))) : resolve(message.result);
  });

  const { targetId } = await call("Target.createTarget", { url: "about:blank" });
  ({ sessionId } = await call("Target.attachToTarget", { targetId, flatten: true }));
  await call("Page.enable");
  await call("Runtime.enable");
  await call("Emulation.setDeviceMetricsOverride", {
    width: VIEWPORT.width,
    height: VIEWPORT.height,
    deviceScaleFactor: 1,
    mobile: false,
  });
}

const evaluate = async (expression) =>
  (await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result
    ?.value;

/**
 * Read the named points out of a PNG.
 *
 * Chrome is the decoder: the image goes in as a data: URL, which keeps the
 * canvas untainted and needs no image library in the repository.
 *
 * `fit: "cover"` first redraws the image into a viewport-sized canvas using the
 * same rule `background-size: cover` applies - scale to fill, crop the overflow,
 * centred. Without it, a reference whose aspect ratio differs from the viewport
 * is sampled at the wrong pixels: the AI artwork is 1344x752 against a 1449x1086
 * viewport, so `cover` scales it by height and crops a quarter off each side,
 * and fraction 0.988 across the *page* is nowhere near fraction 0.988 across the
 * *file*. Comparing those two would be comparing different parts of the picture
 * and calling the difference a regression.
 *
 * A screenshot is already viewport-shaped, so it is sampled directly.
 */
async function samplePng(bytes, points, fit = null) {
  const value = await evaluate(`new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const fit = ${JSON.stringify(fit)};
      const view = ${JSON.stringify(VIEWPORT)};
      const c = document.createElement("canvas");
      const ctx0 = () => c.getContext("2d", { willReadFrequently: true });
      let ctx;
      if (fit === "cover") {
        c.width = view.width;
        c.height = view.height;
        ctx = ctx0();
        const scale = Math.max(view.width / img.naturalWidth, view.height / img.naturalHeight);
        const w = img.naturalWidth * scale;
        const h = img.naturalHeight * scale;
        ctx.drawImage(img, (view.width - w) / 2, (view.height - h) / 2, w, h);
      } else {
        c.width = img.naturalWidth;
        c.height = img.naturalHeight;
        ctx = ctx0();
        ctx.drawImage(img, 0, 0);
      }
      const out = {};
      for (const [name, [fx, fy]] of Object.entries(${JSON.stringify(points)})) {
        const x = Math.min(c.width - 1, Math.round(fx * c.width));
        const y = Math.min(c.height - 1, Math.round(fy * c.height));
        const d = ctx.getImageData(x, y, 1, 1).data;
        out[name] = [d[0], d[1], d[2]];
      }
      resolve(JSON.stringify(out));
    };
    img.onerror = () => resolve("null");
    img.src = "data:image/png;base64,${bytes.toString("base64")}";
  })`);
  const parsed = JSON.parse(value ?? "null");
  if (!parsed) bail(2, "Chrome could not decode a PNG");
  return parsed;
}

async function renderPage(page) {
  await call("Page.navigate", { url: `${baseUrl}${page.path}` });
  // Long enough for the route to mount and the fonts to settle. The background
  // does not wait on data, so this is not a race with the API.
  await sleep(6000);

  const mounted = await evaluate(`Boolean(document.querySelector(${JSON.stringify(page.root)}))`);
  if (!mounted) {
    bail(
      2,
      `${page.path} never mounted ${page.root} - the page failed to render, so this check ` +
        "cannot say anything about its background.",
    );
  }
  const { data } = await call("Page.captureScreenshot", { format: "png" });
  return Buffer.from(data, "base64");
}

// --- the check -------------------------------------------------------------

function report(page, live, references) {
  const width = Math.max(...Object.keys(page.points).map((k) => k.length)) + 2;
  const cell = (rgb) =>
    `${`rgb(${rgb.join(",")})`.padEnd(18)}l=${String(luminance(rgb)).padStart(3)} s=${String(saturation(rgb)).padStart(3)}%`;

  console.log(
    `\n  ${"point".padEnd(width)}${"rendered".padEnd(34)}${references.length ? "references" : ""}`,
  );
  console.log(`  ${"-".repeat(width + 68)}`);
  for (const name of Object.keys(page.points)) {
    const refs = references.map((r) => `rgb(${r[name].join(",")})`).join("  ");
    console.log(`  ${name.padEnd(width)}${cell(live[name]).padEnd(34)}${refs}`);
  }
}

async function checkPage(page) {
  const shot = await renderPage(page);
  if (KEEP_SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    writeFileSync(join(SHOTS, `${page.name}.png`), shot);
  }

  const live = await samplePng(shot, page.points);
  const references = [];
  for (const file of page.references) {
    const path = join(REFERENCES, file);
    if (!existsSync(path)) bail(2, `missing golden reference: ${path}`);
    references.push(await samplePng(readFileSync(path), page.points, page.fit ?? null));
  }

  report(page, live, references);

  const failures = [];
  // A page with no golden image is held to its assertions alone: there is no envelope to sit in.
  for (const name of references.length ? Object.keys(page.points) : []) {
    const outside = envelopeFailure(
      live[name],
      references.map((r) => r[name]),
    );
    if (outside) failures.push(`${name}: ${outside}`);
  }
  for (const assertion of page.assertions) {
    const result = assertion.check({ points: live, luminance, saturation });
    if (result !== true) failures.push(`${assertion.id}: ${result}`);
  }
  return failures;
}

async function main() {
  await ensureServer();
  await openBrowser();

  let failed = 0;
  for (const page of PAGES) {
    console.log(`\n${page.path}`);
    const failures = await checkPage(page);
    if (failures.length === 0) {
      console.log(
        `\n  OK - ${page.path} matches ${page.references.length ? "the golden references" : "its contract"}`,
      );
    } else {
      failed += failures.length;
      console.log(`\n  FAILED - ${page.path}`);
      for (const failure of failures) console.log(`    - ${failure}`);
    }
  }

  console.log();
  if (failed) {
    console.log(
      `visual parity: ${failed} failure(s). Compare against visual-references/ and adjust the\n` +
        "background, or - if the design genuinely changed - update the references and the\n" +
        "contract in scripts/visual-parity-contract.mjs together.",
    );
  } else {
    console.log("visual parity: rendered backgrounds match the golden references.");
  }
  return failed ? 1 : 0;
}

let code = 2;
try {
  code = await main();
} catch (error) {
  console.error(`visual parity check failed to run: ${error?.message ?? error}`);
  code = 2;
} finally {
  try {
    ws?.close();
  } catch {
    /* already gone */
  }
  for (const child of started) child.kill();
  if (!KEEP_SHOTS) rmSync(SHOTS, { recursive: true, force: true });
}
process.exit(code);
