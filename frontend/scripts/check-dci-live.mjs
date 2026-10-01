/**
 * Phase 20 live check: real Chrome against a running frontend and the real
 * Phase 19 API. Read-only - it clicks, presses keys and reads; it changes
 * nothing, and it never talks to Grafana.
 *
 * It checks what jsdom cannot: real layout (nothing overlaps, the drawer sits
 * on the physical right), real key events and focus (Enter opens, Escape closes
 * and returns focus), sideways page scroll at several widths, the network log
 * (every request goes to the frontend or the CloudVision API, none to a Grafana
 * host) and the console (no error).
 *
 * Expectations come from the API itself - one tile per returned pair, each in
 * the state the API sent - so it holds for whatever the source currently
 * reports, and names no site or line.
 *
 * Usage
 *   node scripts/check-dci-live.mjs [--front=http://localhost:5173] [--api=http://localhost:8000/api]
 *
 * `--api` must be the base the frontend itself is configured with.
 * Exit codes: 0 every check passed, 1 a check failed or the run failed.
 */
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const argument = (name, fallback) =>
  process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) ?? fallback;
const FRONT = argument("front", "http://localhost:5173");
const API = argument("api", "http://localhost:8000/api");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  [${detail}]` : ""}`);
};

const binary = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
]
  .filter(Boolean)
  .find((p) => existsSync(p));
const port = 9300 + Math.floor(Math.random() * 400);
const chrome = spawn(
  binary,
  [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    "--hide-scrollbars",
    "--force-device-scale-factor=1",
    "--no-first-run",
    `--user-data-dir=${join(tmpdir(), `cv-dcichk-${Date.now()}`)}`,
    "about:blank",
  ],
  { stdio: "ignore" },
);

let ws;
let nextId = 1;
let sessionId;
const pending = new Map();
const requests = [];
const consoleErrors = [];
const call = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });
const evaluate = async (expression) => {
  const r = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails).slice(0, 300));
  return r.result?.value;
};
const key = async (name, code, vk, text) => {
  for (const type of ["keyDown", "keyUp"]) {
    await call("Input.dispatchKeyEvent", {
      type,
      key: name,
      code,
      windowsVirtualKeyCode: vk,
      nativeVirtualKeyCode: vk,
      // A real Enter carries a character; without one Chrome does not run the
      // button's default action, which is a property of the harness, not the page.
      ...(type === "keyDown" && text ? { text, unmodifiedText: text } : {}),
    });
  }
};

try {
  let url = null;
  for (let i = 0; i < 60 && !url; i += 1) {
    try {
      url = (await (await fetch(`http://127.0.0.1:${port}/json/version`)).json())
        .webSocketDebuggerUrl;
    } catch {
      await sleep(500);
    }
  }
  ws = new WebSocket(url);
  await new Promise((resolve) => ws.addEventListener("open", resolve, { once: true }));
  ws.addEventListener("message", (event) => {
    const m = JSON.parse(event.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id);
      pending.delete(m.id);
      if (m.error) reject(new Error(JSON.stringify(m.error)));
      else resolve(m.result);
      return;
    }
    if (m.method === "Network.requestWillBeSent") requests.push(m.params.request.url);
    if (m.method === "Runtime.exceptionThrown") consoleErrors.push(m.params.exceptionDetails.text);
    if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") {
      consoleErrors.push(
        m.params.args
          .map((a) => a.value ?? a.description)
          .join(" ")
          .slice(0, 200),
      );
    }
  });
  const { targetId } = await call("Target.createTarget", { url: "about:blank" });
  ({ sessionId } = await call("Target.attachToTarget", { targetId, flatten: true }));
  for (const domain of ["Page", "Runtime", "Network"]) await call(`${domain}.enable`);

  const apiTopology = await (await fetch(`${API}/dci/topology`)).json();
  const FRONT_API = API;
  const expected = new Map(apiTopology.pairs.map((p) => [p.id, p]));

  const open = async (width, height) => {
    await call("Emulation.setDeviceMetricsOverride", {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: width < 600,
    });
    await call("Page.navigate", { url: `${FRONT}/dci` });
    for (let i = 0; i < 60; i += 1) {
      await sleep(250);
      if (
        await evaluate(
          `Boolean(document.querySelector('.dci-stage')) && !document.querySelector('.dci-topology__loading')`,
        )
      )
        break;
    }
    await sleep(600);
  };

  // ---- 1344 x 752 ----------------------------------------------------------
  await open(1344, 752);
  const tiles = await evaluate(`[...document.querySelectorAll('.dci-tile')].map((t) => ({
    id: t.dataset.dciPair, cls: t.className, text: t.innerText, label: t.getAttribute('aria-label'),
    r: (({x, y, width, height}) => ({x, y, width, height}))(t.getBoundingClientRect()) }))`);
  check(
    "one tile per API pair",
    tiles.length === apiTopology.pairs.length,
    `${tiles.length} tiles / ${apiTopology.pairs.length} pairs`,
  );
  check(
    "one path per API pair",
    (await evaluate(`document.querySelectorAll('[data-dci-link]').length`)) ===
      apiTopology.pairs.length,
  );
  const wordOf = {
    HEALTHY: "תקין",
    PARTIAL: "חלקי",
    AT_RISK: "בסיכון",
    CRITICAL: "השבתה",
    UNKNOWN: "לא ידוע",
  };
  for (const t of tiles) {
    const p = expected.get(t.id);
    check(
      `tile ${p?.site_a} <-> ${p?.site_b}: class and word follow API state ${p?.state}`,
      Boolean(p) &&
        t.cls.includes(`dci-tile--${p.state.toLowerCase().replace("_", "-")}`) &&
        t.text.includes(wordOf[p.state]),
      `${t.cls.split(" ").pop()} | ${t.text.replace(/\n/g, " ")}`,
    );
  }
  const cards = await evaluate(`[...document.querySelectorAll('.dci-site')].map((c) => {
    const r = c.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height, name: c.innerText.split('\\n')[0] }; })`);
  const hit = (a, b) =>
    a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
  let overlaps = 0;
  const boxes = [...tiles.map((t) => t.r), ...cards];
  for (let i = 0; i < boxes.length; i += 1)
    for (let j = i + 1; j < boxes.length; j += 1) if (hit(boxes[i], boxes[j])) overlaps += 1;
  check(
    "no real tile or card overlaps another (measured layout)",
    overlaps === 0,
    `${boxes.length} boxes`,
  );
  // Reading order = DOM order: top to bottom, right to left.
  const ordered = tiles.every((t, i) => {
    if (i === 0) return true;
    const a = tiles[i - 1].r,
      b = t.r;
    const rowA = Math.round(a.y + a.height / 2),
      rowB = Math.round(b.y + b.height / 2);
    return rowB > rowA || (rowB === rowA && b.x + b.width / 2 < a.x + a.width / 2);
  });
  check("keyboard (DOM) order is top-to-bottom, right-to-left", ordered);
  check(
    "page does not scroll sideways at 1344",
    await evaluate(`document.documentElement.scrollWidth <= window.innerWidth`),
  );

  // ---- keyboard: Enter opens, focus moves, Escape closes and returns --------
  const target = tiles.find((t) => t.cls.includes("critical")) ?? tiles[0];
  await evaluate(`document.querySelector('[data-dci-pair="${target.id}"]').focus()`);
  await key("Enter", "Enter", 13, "\r");
  await sleep(1200);
  const drawer = await evaluate(`(() => {
    const d = document.querySelector('.dci-drawer'); if (!d) return null;
    const r = d.getBoundingClientRect();
    return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: window.innerWidth, height: window.innerHeight,
      role: d.getAttribute('role'), labelled: d.getAttribute('aria-labelledby'),
      focusId: document.activeElement?.id, dir: getComputedStyle(document.documentElement).direction || '',
      rtl: document.querySelector('.app-shell')?.getAttribute('dir'),
      title: document.getElementById('dci-drawer-title')?.innerText,
      expanded: document.querySelector('[data-dci-pair="${target.id}"]').getAttribute('aria-expanded'),
      rows: [...d.querySelectorAll('.dci-line')].map((l) => l.innerText.replace(/\\n/g, ' | ')) };
  })()`);
  check("Enter on a tile opens the drawer", drawer !== null);
  check(
    "drawer is on the physical RIGHT of the viewport",
    drawer !== null && Math.abs(drawer.right - drawer.width) < 1 && drawer.left > drawer.width / 2,
    `left ${drawer?.left}, right ${drawer?.right}, viewport ${drawer?.width} (page dir=${drawer?.rtl})`,
  );
  check("focus moved to the drawer heading", drawer?.focusId === "dci-drawer-title");
  check("tile reports aria-expanded=true", drawer?.expanded === "true");
  const apiPair = await (await fetch(`${API}/dci/pairs/${target.id}`)).json();
  check(
    "drawer lists every API line",
    drawer?.rows.length === apiPair.lines.length,
    `${drawer?.rows.length} rows / ${apiPair.lines.length} lines`,
  );
  console.log("      drawer title:", drawer?.title?.replace(/\n/g, " "));
  for (const row of drawer?.rows ?? []) console.log("      row:", row);
  const topologyStillUsable =
    await evaluate(`(() => { const t = document.querySelector('.dci-tile'); const r = t.getBoundingClientRect();
    const el = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return t.contains(el); })()`);
  check(
    "topology stays clickable beside the open drawer (first tile reachable)",
    topologyStillUsable,
  );
  await key("Escape", "Escape", 27);
  await sleep(500);
  check("(precondition) the drawer was open before Escape", drawer !== null);
  const afterEscape = await evaluate(
    `({ drawer: Boolean(document.querySelector('.dci-drawer')), focus: document.activeElement?.dataset?.dciPair })`,
  );
  check("Escape closes the drawer", afterEscape.drawer === false);
  check("focus returns to the tile that opened it", afterEscape.focus === target.id);

  // ---- a data centre: Enter opens its drawer, Escape closes it and returns --
  const siteKey = apiTopology.sites[0].key;
  const siteButton = `document.querySelector('[data-dci-site="${siteKey}"] button')`;
  await evaluate(`${siteButton}.focus()`);
  await key("Enter", "Enter", 13, "\r");
  await sleep(1000);
  const site = await evaluate(`(() => {
    const d = document.querySelector('.dci-site-drawer'); if (!d) return null;
    const r = d.getBoundingClientRect();
    return { right: r.right, width: window.innerWidth, focusId: document.activeElement?.id,
      expanded: ${siteButton}.getAttribute('aria-expanded'),
      pairDrawers: document.querySelectorAll('.dci-drawer:not(.dci-site-drawer)').length,
      connections: d.querySelectorAll('.dci-connection').length };
  })()`);
  const peers = apiTopology.pairs.filter(
    (p) => p.site_a === siteKey || p.site_b === siteKey,
  ).length;
  check("Enter on a site card opens that site's drawer", site !== null);
  check(
    "the site drawer is on the physical RIGHT of the viewport",
    site !== null && Math.abs(site.right - site.width) < 1,
  );
  check("focus moved to the site drawer heading", site?.focusId === "dci-site-drawer-title");
  check("the site card reports aria-expanded=true", site?.expanded === "true");
  check(
    "the site drawer lists every connection the API has for that site",
    site?.connections === peers,
    `${site?.connections} rows / ${peers} pairs`,
  );
  check("only one drawer is open at a time", site?.pairDrawers === 0);
  await key("Escape", "Escape", 27);
  await sleep(500);
  const afterSite = await evaluate(
    `({ drawer: Boolean(document.querySelector('.dci-site-drawer')),
        focus: document.activeElement === ${siteButton} })`,
  );
  check("Escape closes the site drawer", afterSite.drawer === false);
  check("focus returns to the site card that opened it", afterSite.focus === true);

  // ---- widths: no sideways page scroll, drawer closed and open --------------
  for (const [w, h] of [
    [1100, 800],
    [1000, 900],
    [800, 1000],
    [390, 844],
  ]) {
    await open(w, h);
    const closed = await evaluate(`document.documentElement.scrollWidth <= window.innerWidth`);
    await evaluate(`document.querySelector('.dci-tile')?.click()`);
    await sleep(900);
    const withDrawer =
      await evaluate(`(() => { const d = document.querySelector('.dci-drawer'); const r = d?.getBoundingClientRect();
      const close = document.querySelector('.dci-drawer__close')?.getBoundingClientRect();
      return { scroll: document.documentElement.scrollWidth <= window.innerWidth,
        right: r ? Math.abs(r.right - window.innerWidth) < 1 : null,
        closeVisible: close ? close.top >= 0 && close.left >= 0 && close.right <= window.innerWidth && close.bottom <= window.innerHeight : null }; })()`);
    check(`${w}px: no sideways page scroll (drawer closed / open)`, closed && withDrawer.scroll);
    check(
      `${w}px: drawer on the right, close button on screen`,
      withDrawer.right === true && withDrawer.closeVisible === true,
    );
  }

  // ---- network and console --------------------------------------------------
  const outside = requests.filter(
    (u) =>
      !u.startsWith(FRONT) &&
      !u.startsWith(FRONT_API) &&
      !u.startsWith("data:") &&
      !u.startsWith("blob:"),
  );
  check(
    "every request went to the frontend origin or the CloudVision API",
    outside.length === 0,
    outside.slice(0, 3).join(", "),
  );
  const hosts = [
    ...new Set(requests.filter((u) => /^https?:/.test(u)).map((u) => new URL(u).host)),
  ];
  check(
    "no request goes to a Grafana host",
    hosts.every((h) => !/grafana/i.test(h)),
    `hosts: ${hosts.join(", ")}`,
  );
  const dciCalls = [
    ...new Set(
      requests
        .filter((u) => u.startsWith(FRONT_API) && u.includes("/dci/"))
        .map((u) => new URL(u).pathname),
    ),
  ];
  check(
    "the page used all three DCI endpoints",
    ["topology", "history"].every((n) => dciCalls.some((c) => c.includes(n))) &&
      dciCalls.some((c) => c.includes("/dci/pairs/")),
    dciCalls.join(", "),
  );
  console.log("      DCI endpoints used:", dciCalls.join(", "));
  check(
    "no console error or uncaught exception",
    consoleErrors.length === 0,
    consoleErrors.slice(0, 3).join(" | "),
  );
} catch (error) {
  console.error("check run failed:", error?.message ?? error);
  results.push(false);
} finally {
  try {
    ws?.close();
  } catch {
    /* gone */
  }
  chrome.kill();
}
const failed = results.filter((ok) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} passed`);
process.exit(failed ? 1 : 0);
