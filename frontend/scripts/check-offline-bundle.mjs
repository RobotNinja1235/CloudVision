/**
 * The closed-network build gate.
 *
 * Reads the built bundle and applies the scan in `offline-scan.mjs`, which is
 * where the guarantee - and its deliberate limits - are documented.
 *
 * In short: this fails on an unexpected absolute URL, and on a networking
 * primitive written against a literal absolute URL. It is a text scan and not
 * a proof that no request can occur; the deployment's lack of a route out is
 * the actual boundary. This catches the regression early, with a useful
 * message.
 */
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { ALLOWED, scanSources } from "./offline-scan.mjs";

// fileURLToPath, not `.pathname`: on Windows the latter yields a leading
// slash and percent-encoded spaces, and every read below would miss.
const DIST = join(dirname(fileURLToPath(import.meta.url)), "..", "dist");

function bundleFiles() {
  let entries;
  try {
    entries = readdirSync(join(DIST, "assets"));
  } catch {
    console.error("dist/assets not found - run `npm run build` first.");
    process.exit(2);
  }
  return entries
    .filter((name) => name.endsWith(".js") || name.endsWith(".css"))
    .map((name) => join(DIST, "assets", name))
    .concat([join(DIST, "index.html")]);
}

const sources = bundleFiles().map((file) => ({
  name: file,
  text: readFileSync(file, "utf8"),
}));

const { hosts, requests, ok } = scanSources(sources);

if (ok) {
  console.log(
    `Offline bundle check passed: no unexpected absolute URL, and no literal ` +
      `network call. ${ALLOWED.length} hosts allowlisted as inert strings.`,
  );
  process.exit(0);
}

for (const [host, files] of hosts) {
  console.error(`Unexpected external host in bundle: ${host} (in ${files.length} file(s))`);
}
for (const [url, files] of requests) {
  console.error(`Bundle requests a literal absolute URL: ${url} (in ${files.length} file(s))`);
}
console.error(
  "\nIf a host is genuinely never fetched, add it to ALLOWED in offline-scan.mjs\n" +
    "with the reason. A literal network call is never allowlisted.",
);
process.exit(1);
