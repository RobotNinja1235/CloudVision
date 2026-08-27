import { describe, expect, it } from "vitest";

import { ALLOWED, scanSources, scanText } from "../scripts/offline-scan.mjs";

/**
 * Tests for the offline build gate.
 *
 * The gate exists to catch a dependency quietly introducing a CDN reference.
 * A check nobody tests is a check nobody can rely on, so these pin exactly
 * what it promises - and, just as importantly, what it does not.
 */
describe("offline bundle scan", () => {
  describe("what it catches", () => {
    it("fails a literal CDN URL anywhere in the bundle", () => {
      const found = scanText('var x="https://cdn.jsdelivr.net/npm/thing";');
      expect(found.hosts).toContain("cdn.jsdelivr.net");
    });

    it("fails a font or stylesheet pulled from an external host", () => {
      const found = scanText('@font-face{src:url("https://fonts.gstatic.com/s/x.woff2")}');
      expect(found.hosts).toContain("fonts.gstatic.com");
    });

    it("fails a direct fetch of an absolute URL", () => {
      const found = scanText('fetch("https://example.com/data.json")');
      expect(found.requests).toContain("https://example.com/data.json");
    });

    it("fails an XMLHttpRequest opened against an absolute URL", () => {
      const found = scanText('var r=new XMLHttpRequest();r.open("GET","https://example.com/x");');
      expect(found.requests).toContain("https://example.com/x");
    });

    it("fails a WebSocket, EventSource or Worker built from an absolute URL", () => {
      for (const source of [
        'new WebSocket("https://example.com/ws")',
        'new EventSource("https://example.com/stream")',
        'new Worker("https://example.com/w.js")',
      ]) {
        expect(scanText(source).requests.length).toBeGreaterThan(0);
      }
    });

    it("fails a script element pointed at an external host", () => {
      const found = scanText('<script src="https://cdn.example.com/a.js"></script>');
      expect(found.hosts).toContain("cdn.example.com");
      expect(found.requests).toContain("https://cdn.example.com/a.js");
    });

    it("fails a runtime call to an ALLOWLISTED host", () => {
      // The allowlist means "this string is never requested". The moment
      // something requests it, the reason it was allowlisted is gone.
      const found = scanText('fetch("https://react.dev/telemetry")');
      expect(found.hosts).toHaveLength(0);
      expect(found.requests).toContain("https://react.dev/telemetry");
    });
  });

  describe("what it allows", () => {
    it("allows an allowlisted host as an inert string", () => {
      const found = scanText('throw new Error("see https://react.dev/errors/418")');
      expect(found.hosts).toHaveLength(0);
      expect(found.requests).toHaveLength(0);
    });

    it("allows SVG and XML namespace URIs", () => {
      const found = scanText('el.setAttribute("xmlns","http://www.w3.org/2000/svg")');
      expect(found.hosts).toHaveLength(0);
    });

    it("allows a relative fetch, which is how this app talks to its backend", () => {
      const found = scanText('fetch("/api/analytics/changes/summary?from=x")');
      expect(found.requests).toHaveLength(0);
    });

    it("carries a stated reason for every allowlisted host", () => {
      // An allowlist without reasons decays into "whatever was there when
      // someone last silenced the check".
      for (const entry of ALLOWED) {
        expect(entry.why.length).toBeGreaterThan(10);
      }
    });
  });

  describe("what it explicitly does not claim", () => {
    it("does not detect a URL assembled at runtime", () => {
      // Documented as a limit, and asserted so the limit stays honest: if this
      // ever starts passing, the guarantee in the docs has changed and should
      // be rewritten rather than quietly widened.
      const found = scanText('var h="cdn"+".example.com";fetch("https://"+h+"/x")');
      expect(found.requests).toHaveLength(0);
    });

    it("is a build-time regression check, not the network boundary", () => {
      // The real guarantee is that the deployment has no route out. This is a
      // scan of one artefact, and it reports per file.
      const result = scanSources([
        { name: "clean.js", text: 'fetch("/api/x")' },
        { name: "dirty.js", text: 'fetch("https://cdn.example.com/x")' },
      ]);
      expect(result.ok).toBe(false);
      expect(result.requests.get("https://cdn.example.com/x")).toEqual(["dirty.js"]);
    });
  });

  describe("aggregation across files", () => {
    it("passes a bundle with nothing unexpected in it", () => {
      const result = scanSources([{ name: "a.js", text: 'fetch("/api/x")' }]);
      expect(result.ok).toBe(true);
    });

    it("names every file a finding appears in", () => {
      const result = scanSources([
        { name: "a.js", text: 'var u="https://cdn.example.com/x"' },
        { name: "b.js", text: 'var v="https://cdn.example.com/y"' },
      ]);
      expect(result.hosts.get("cdn.example.com")).toEqual(["a.js", "b.js"]);
    });
  });
});
