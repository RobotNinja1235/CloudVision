/**
 * The offline build check, as a testable function.
 *
 * ## What this guarantees
 *
 * CloudVision runs on a network with no route to the internet. A dependency
 * that pulls a font, a sprite sheet or a lazily-loaded chunk from a CDN does
 * not fail in development - it fails in production, silently, as a blank
 * panel. This scans the built bundle and fails on:
 *
 * - an absolute `http(s)://` URL to a host that is not on the allowlist;
 * - a direct call to a networking primitive (`fetch`, `XMLHttpRequest.open`,
 *   `importScripts`, `new WebSocket/EventSource/Worker`) written with a
 *   literal absolute URL - **including** an allowlisted host, since a host is
 *   allowlisted precisely because nothing requests it.
 *
 * That covers the regression this project actually risks: a dependency
 * upgrade quietly introducing a CDN reference.
 *
 * ## What this deliberately does NOT claim
 *
 * This is a text scan, not a data-flow analysis, and it is not a proof that no
 * network request can occur. It cannot see a URL assembled at runtime
 * (`"https://" + host`), a request made through an indirection it cannot
 * follow, or a host read from configuration. Treating it as a proof would be
 * worse than not having it, because it would license trusting a bundle it
 * never actually cleared.
 *
 * The real enforcement is the network itself: the deployment has no route out.
 * This check exists to catch the mistake early, at build time, with a useful
 * error message - not to replace that boundary.
 */

/** Hosts that appear in a bundle without ever being requested. */
export const ALLOWED = [
  // XML and SVG namespace identifiers. Namespaces are names, not addresses;
  // no user agent dereferences them.
  { host: "www.w3.org", why: "XML/SVG namespace URI, never fetched" },
  // React, React Router and Redux embed documentation links in their error
  // messages. They are strings printed to a console, not requests.
  { host: "react.dev", why: "documentation link inside an error message" },
  { host: "reactrouter.com", why: "documentation link inside an error message" },
  { host: "redux.js.org", why: "documentation link inside an error message" },
  { host: "redux-toolkit.js.org", why: "documentation link inside an error message" },
  { host: "bit.ly", why: "documentation link inside an error message" },
  // React Router's `useSearchParams` warns about missing URLSearchParams
  // support with a polyfill link. Bundled since Phase 18, the first page to
  // keep its state in the address bar; a console string, not a request.
  { host: "github.com", why: "polyfill link inside a React Router warning" },
  // CloudVision's own default API base, and React Router's internal fallback
  // origin. Both are the local machine.
  { host: "localhost", why: "local API base / router fallback origin" },
];

const ALLOWED_HOSTS = new Set(ALLOWED.map((entry) => entry.host));

const HOST_PATTERN = /https?:\/\/([a-zA-Z0-9.-]+)/g;

/**
 * Networking primitives written against a literal absolute URL.
 *
 * `XMLHttpRequest` is reached through `.open(method, url)`, so it needs its
 * own shape rather than the call-with-URL-first form the others share.
 */
const REQUEST_PATTERNS = [
  /(?:^|[^.\w])fetch\s*\(\s*["'`](https?:\/\/[^"'`]+)/g,
  /importScripts\s*\(\s*["'`](https?:\/\/[^"'`]+)/g,
  /new\s+(?:WebSocket|EventSource|Worker|SharedWorker)\s*\(\s*["'`](https?:\/\/[^"'`]+)/g,
  /\.open\s*\(\s*["'`][A-Z]+["'`]\s*,\s*["'`](https?:\/\/[^"'`]+)/g,
  /\.src\s*=\s*["'`](https?:\/\/[^"'`]+)/g,
  /<(?:script|link|img|iframe)[^>]*?(?:src|href)\s*=\s*["'](https?:\/\/[^"']+)/g,
];

/**
 * Scan one file's text.
 *
 * @returns {{hosts: string[], requests: string[]}} unexpected hosts, and
 *   literal absolute URLs handed to a networking primitive.
 */
export function scanText(text) {
  const hosts = new Set();
  for (const match of text.matchAll(HOST_PATTERN)) {
    const host = match[1];
    if (!ALLOWED_HOSTS.has(host)) {
      hosts.add(host);
    }
  }

  const requests = new Set();
  for (const pattern of REQUEST_PATTERNS) {
    // Each pattern carries /g, so reset before reuse across files.
    pattern.lastIndex = 0;
    for (const match of text.matchAll(pattern)) {
      requests.add(match[1]);
    }
  }

  return { hosts: [...hosts], requests: [...requests] };
}

/** Scan several named sources, merging their findings. */
export function scanSources(sources) {
  const hosts = new Map();
  const requests = new Map();
  for (const { name, text } of sources) {
    const found = scanText(text);
    for (const host of found.hosts) {
      hosts.set(host, [...(hosts.get(host) ?? []), name]);
    }
    for (const url of found.requests) {
      requests.set(url, [...(requests.get(url) ?? []), name]);
    }
  }
  return { hosts, requests, ok: hosts.size === 0 && requests.size === 0 };
}
