/**
 * The DCI page's state colours stay readable.
 *
 * Health is carried by colour, a word and a glyph - but the word has to be
 * legible on the colour it sits on, and a token nudged during a restyle can
 * quietly take it below the line. jsdom paints nothing, so the check is on the
 * stylesheet itself: the colour tokens are read out of `global.css` rather than
 * copied here, so a changed token changes the result.
 *
 * Text pairs need WCAG 2.x AA, 4.5:1. The selection ring is a UI component
 * boundary and needs 3:1 against what it is drawn on.
 *
 * An outage is the one state drawn as a solid fill - strong red with white text -
 * so it is checked the other way round from the pale states: the light ink on
 * the dark fill, and the ratio chips that sit on it.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(HERE, "..", "src", "styles", "global.css"), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

/** The declarations of the first rule whose selector is exactly `selector`. */
function block(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|[}\\n])\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(CSS);
  if (!match?.[1]) throw new Error(`no rule found for \`${selector}\``);
  return match[1];
}

const ROOT = block(":root");
const PAGE = block(".dci-page");

function token(source: string, name: string): string {
  const match = new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`).exec(source);
  if (!match?.[1]) throw new Error(`no colour token ${name}`);
  return match[1];
}

function declared(selector: string, property: string): string {
  const match = new RegExp(`${property}:\\s*(#[0-9a-fA-F]{6})\\s*;`).exec(block(selector));
  if (!match?.[1]) throw new Error(`no ${property} on ${selector}`);
  return match[1];
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((index) => {
    const channel = parseInt(hex.slice(index, index + 2), 16) / 255;
    return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(foreground: string, background: string): number {
  const [light, dark] = [luminance(foreground), luminance(background)].sort((a, b) => b - a) as [
    number,
    number,
  ];
  return (light + 0.05) / (dark + 0.05);
}

const STATES = ["healthy", "partial", "at-risk", "critical", "unknown"] as const;

/** `#rrggbb` mixed with white at `alpha`: what a translucent white chip shows over it. */
function overWhite(background: string, alpha: number): string {
  const mixed = [1, 3, 5].map((index) => {
    const channel = parseInt(background.slice(index, index + 2), 16);
    return Math.round(alpha * 255 + (1 - alpha) * channel)
      .toString(16)
      .padStart(2, "0");
  });
  return `#${mixed.join("")}`;
}

/** The ratio chip's own fill, read from its rule. */
function chipAlpha(): number {
  const match = /background-color:\s*rgba\(255,\s*255,\s*255,\s*([0-9.]+)\)/.exec(
    block(".dci-ratio"),
  );
  if (!match?.[1]) throw new Error("the ratio chip has no translucent white fill");
  return Number(match[1]);
}

const colour = {
  surface: token(ROOT, "--color-surface"),
  surfaceMuted: token(ROOT, "--color-surface-muted"),
  text: token(ROOT, "--color-text"),
  muted: token(ROOT, "--color-text-muted"),
  heading: token(ROOT, "--color-heading"),
  accentStrong: token(ROOT, "--color-accent-strong"),
  accentSoft: token(ROOT, "--color-accent-soft"),
  error: token(ROOT, "--color-error"),
  errorSurface: token(ROOT, "--color-error-surface"),
  warn: token(ROOT, "--color-warn"),
  warnSurface: token(ROOT, "--color-warn-surface"),
  unknownRow: declared(".dci-line--unknown", "background-color"),
};

const state = (name: (typeof STATES)[number]) => ({
  ink: token(PAGE, `--dci-${name}`),
  surface: token(PAGE, `--dci-${name}-surface`),
});

const outage = {
  fill: token(PAGE, "--dci-outage"),
  edge: token(PAGE, "--dci-outage-edge"),
  ink: token(PAGE, "--dci-outage-ink"),
};

describe("state colours on their own surfaces", () => {
  it.each(STATES)("%s: the word, the pill and the summary text read on the tile", (name) => {
    const { ink, surface } = state(name);
    expect(contrast(ink, surface)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(STATES)("%s: the line count, the detail and the muted note read on it too", (name) => {
    const { surface } = state(name);
    expect(contrast(colour.heading, surface)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(colour.text, surface)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(colour.muted, surface)).toBeGreaterThanOrEqual(4.5);
  });
});

describe("state colours on the page's white", () => {
  it.each(STATES)("%s: a count or a line state reads on white", (name) => {
    expect(contrast(state(name).ink, colour.surface)).toBeGreaterThanOrEqual(4.5);
  });

  it("a DOWN line reads on its tinted row, and its note does too", () => {
    const { ink, surface } = state("critical");
    expect(contrast(ink, surface)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(colour.muted, surface)).toBeGreaterThanOrEqual(4.5);
  });

  it("an UNKNOWN line reads on its grey row, with its reason and its note", () => {
    const { ink } = state("unknown");
    expect(contrast(ink, colour.unknownRow)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(colour.muted, colour.unknownRow)).toBeGreaterThanOrEqual(4.5);
  });

  it("the outage tags read on their fills", () => {
    expect(contrast(colour.muted, colour.surfaceMuted)).toBeGreaterThanOrEqual(4.5);
    const healthy = state("healthy");
    expect(contrast(healthy.ink, healthy.surface)).toBeGreaterThanOrEqual(4.5);
  });
});

describe("an outage is solid strong red with white text", () => {
  it("the word, the line count and the detail read on the red tile and in its pill", () => {
    expect(contrast(outage.ink, outage.fill)).toBeGreaterThanOrEqual(4.5);
  });

  it("the red is strong: it stands clear of the pale tiles beside it", () => {
    for (const name of ["healthy", "partial", "at-risk", "unknown"] as const) {
      expect(contrast(outage.fill, state(name).surface)).toBeGreaterThanOrEqual(3);
    }
    // Its edge is darker than its fill, so the tile has an outline of its own.
    expect(luminance(outage.edge)).toBeLessThan(luminance(outage.fill));
  });

  it("is a different, stronger red than the one that reads on a pale row", () => {
    expect(outage.fill).not.toBe(state("critical").ink);
    expect(luminance(outage.fill)).toBeGreaterThan(luminance(state("critical").ink));
    expect(contrast(outage.fill, colour.surface)).toBeGreaterThanOrEqual(3);
  });
});

describe("the ratio chips read on every tile", () => {
  const inks = {
    up: state("healthy").ink,
    partial: state("partial").ink,
    "at-risk": state("at-risk").ink,
    down: state("critical").ink,
    unknown: state("unknown").ink,
  };
  const tiles = {
    healthy: state("healthy").surface,
    partial: state("partial").surface,
    "at-risk": state("at-risk").surface,
    outage: outage.fill,
    unknown: state("unknown").surface,
    "the site drawer, on white": colour.surface,
  };

  it.each(Object.entries(tiles))("on %s", (_where, fill) => {
    const chip = overWhite(fill, chipAlpha());
    for (const [family, ink] of Object.entries(inks)) {
      expect(contrast(ink, chip), `${family} ink on ${chip}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("banners and the selection ring", () => {
  it("the error, warning and information banners read", () => {
    expect(contrast(colour.error, colour.errorSurface)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(colour.warn, colour.warnSurface)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(colour.heading, colour.accentSoft)).toBeGreaterThanOrEqual(4.5);
  });

  it("the selection ring stands out from the white gap around the tile", () => {
    expect(contrast(colour.accentStrong, colour.surface)).toBeGreaterThanOrEqual(3);
  });
});

describe("the five states stay apart without colour", () => {
  it("each state has its own glyph shape", () => {
    const icons = readFileSync(join(HERE, "..", "src", "features", "dci", "icons.tsx"), "utf8");
    // A tick, a half-filled disc, a warning triangle, a cross and a dashed ring:
    // five distinct paths, so greyscale and colour-blind readers are not left
    // with hue alone - and the orange state is the only one that is not a circle.
    for (const marker of [
      'd="m8 12.3 2.7',
      'fill="currentColor"',
      'd="M12 3.6 21.2 19.4H2.8z"',
      'd="m9 9 6 6',
      "strokeDasharray",
    ]) {
      expect(icons).toContain(marker);
    }
  });
});

describe("a connection's line is a graphic and is seen against the canvas", () => {
  // The canvas the lines are drawn on. Its dots are a texture, not a colour a line
  // has to be told apart from, so the plain fill is what a line is measured against.
  const canvas = declared(".dci-canvas", "background-color");

  it.each(STATES)("%s: its line has 3:1 against the canvas (WCAG 1.4.11)", (name) => {
    expect(contrast(token(PAGE, `--dci-${name}-line`), canvas)).toBeGreaterThanOrEqual(3);
  });

  it("is the same hue family as its tile, not the old blue", () => {
    const hueOf = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((index) => parseInt(hex.slice(index, index + 2), 16));
      return { r: r as number, g: g as number, b: b as number };
    };
    // Healthy is green, an outage is red, at-risk is orange: the dominant channel
    // of the line is the tile's.
    expect(hueOf(token(PAGE, "--dci-healthy-line")).g).toBeGreaterThan(
      hueOf(token(PAGE, "--dci-healthy-line")).r,
    );
    expect(hueOf(token(PAGE, "--dci-critical-line")).r).toBeGreaterThan(
      hueOf(token(PAGE, "--dci-critical-line")).g * 3,
    );
    expect(hueOf(token(PAGE, "--dci-at-risk-line")).r).toBeGreaterThan(
      hueOf(token(PAGE, "--dci-at-risk-line")).b * 3,
    );
  });
});

describe("the summary strip's tones", () => {
  it.each([
    ["good", "--dci-healthy", "--dci-healthy-surface"],
    ["bad", "--dci-critical", "--dci-critical-surface"],
    ["warn", "--dci-at-risk", "--dci-at-risk-surface"],
  ] as const)("%s: its mark reads on its tint", (_tone, ink, surface) => {
    expect(contrast(token(PAGE, ink), token(PAGE, surface))).toBeGreaterThanOrEqual(4.5);
  });

  it("types read on their own badges", () => {
    expect(contrast("#1f4fb4", "#e8f0ff")).toBeGreaterThanOrEqual(4.5);
    expect(contrast("#5a2fb0", "#f1e9ff")).toBeGreaterThanOrEqual(4.5);
    // And the CSS still says those values: the check above is about these hexes.
    expect(block(".dci-type--data")).toContain("#1f4fb4");
    expect(block(".dci-type--oob")).toContain("#5a2fb0");
  });
});
