/**
 * The dark theme, held to its contract.
 *
 * The product has two looks. Bright is the one it always had and must stay exactly that; dark is
 * `styles/theme-dark.css`, switched by `data-theme="dark"` on `<html>`. jsdom paints nothing and the
 * sheets are not loaded in a test run, so what can be pinned is what the sheets say:
 *
 * - **Dark can reach nothing but dark.** Every selector in the dark sheet starts with the attribute,
 *   and the switch's own sheet touches only its own classes, so no bright rule is changed by either.
 * - **Dark answers to bright.** A class the dark sheet styles still exists; a colour token a bright
 *   sheet defines has a dark value; and a bright rule that writes a literal colour either has a dark
 *   counterpart or is on the list of those that deliberately have none (`darkThemeKept.json` - the
 *   header and its controls, which are the same navy in both themes, the vivid fills, the focus rings).
 *   The list is a ratchet: a new literal colour that is on neither fails, and so does an entry that
 *   no longer applies. Regenerate it, on purpose, with `UPDATE_DARK_BASELINE=1 npx vitest run`.
 * - **Dark is readable.** The palette's text, status and fill pairs are held to WCAG 2.x AA from the
 *   sheet itself, the way `dciContrast.test.ts` holds the bright DCI colours.
 * - **The OS is not asked.** The product starts bright until somebody switches it.
 */

import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { THEME_STORAGE_KEY } from "@/features/theme/theme";

import {
  BRIGHT_SHEETS,
  DARK_PREFIX,
  DARK_SHEET,
  TOGGLE_SHEET,
  contrast,
  declarations,
  parseCss,
  readSheet,
  splitSelectors,
  stripComments,
  tokenIn,
  withoutDarkPrefix,
} from "./cssSupport";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = join(HERE, "..", "src");
const BASELINE_PATH = join(HERE, "darkThemeKept.json");

const BRIGHT = BRIGHT_SHEETS.map((file) => ({ file, rules: parseCss(readSheet(file)) }));
const DARK = parseCss(readSheet(DARK_SHEET));
const TOGGLE = parseCss(readSheet(TOGGLE_SHEET));

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    return statSync(full).isDirectory() ? sources(full) : [full];
  });
}

describe("dark can reach nothing but the dark theme", () => {
  it("starts every selector of the dark sheet with the attribute", () => {
    const loose = DARK.flatMap((rule) =>
      splitSelectors(rule.selector).filter((selector) => !selector.startsWith(DARK_PREFIX)),
    );

    expect(loose, `these would style the bright look too:\n${loose.join("\n")}`).toEqual([]);
  });

  it("keeps the switch's sheet to the switch and to the change itself", () => {
    const allowed = [".theme-toggle", "html.theme-switching", "::view-transition-"];
    const stray = TOGGLE.flatMap((rule) =>
      splitSelectors(rule.selector).filter(
        (selector) => !allowed.some((prefix) => selector.startsWith(prefix)),
      ),
    );

    expect(stray, `these reach beyond the switch:\n${stray.join("\n")}`).toEqual([]);
  });

  it("is imported after every other sheet, so a tie is always won by dark", () => {
    const main = readFileSync(join(SRC, "main.tsx"), "utf8");
    const sheets = [...main.matchAll(/import "@\/styles\/([\w-]+\.css)";/g)].map((m) => m[1]);

    expect(sheets.at(-1)).toBe(DARK_SHEET);
    expect(sheets).toContain(TOGGLE_SHEET);
    expect(sheets.indexOf(TOGGLE_SHEET)).toBeLessThan(sheets.indexOf(DARK_SHEET));
  });

  it("does not ask the operating system which look the person prefers", () => {
    const offenders = [...sources(SRC), join(HERE, "..", "index.html")]
      .filter((path) => /\.(css|ts|tsx|html)$/.test(path))
      .filter((path) => /prefers-color-scheme/.test(readFileSync(path, "utf8")))
      .map((path) => path.slice(SRC.length + 1));

    expect(offenders, `these follow the system's setting:\n${offenders.join("\n")}`).toEqual([]);
  });

  it("applies a remembered dark theme before the first paint, with the key and the attribute the app uses", () => {
    const html = readFileSync(join(HERE, "..", "index.html"), "utf8");
    const head = html.slice(html.indexOf("<head>"), html.indexOf("</head>"));

    expect(head).toContain(`getItem("${THEME_STORAGE_KEY}") === "dark"`);
    expect(head).toContain('setAttribute("data-theme", "dark")');
    // Before the page's own module, which would otherwise paint bright first.
    expect(html.indexOf("data-theme")).toBeLessThan(html.indexOf('src="/src/main.tsx"'));
    // A blocked storage must not stop the page.
    expect(head).toMatch(/catch\s*\(/);
  });
});

describe("dark answers to bright", () => {
  it("styles only classes that still exist", () => {
    const known = new Set<string>();
    for (const { rules } of BRIGHT) {
      for (const rule of rules) {
        for (const match of rule.selector.matchAll(/\.([_a-zA-Z][\w-]*)/g)) known.add(match[1]!);
      }
    }
    for (const rule of TOGGLE) {
      for (const match of rule.selector.matchAll(/\.([_a-zA-Z][\w-]*)/g)) known.add(match[1]!);
    }
    const missing = new Set<string>();
    for (const rule of DARK) {
      const selector = rule.selector.replace(/\[[^\]]*\]/g, "");
      for (const match of selector.matchAll(/\.([_a-zA-Z][\w-]*)/g)) {
        const name = match[1]!;
        // The charting library's own classes are not in any of this product's sheets.
        if (!known.has(name) && !name.startsWith("recharts-")) missing.add(name);
      }
    }

    expect(
      [...missing].sort(),
      "the dark sheet styles classes no sheet defines any more - renamed or removed?",
    ).toEqual([]);
  });

  /** Tokens whose bright value is already right in dark: vivid fills and the ink drawn on them. */
  const SAME_IN_DARK = new Set([
    "--stage-approve",
    "--stage-approve-text",
    "--stage-execute",
    "--stage-execute-text",
    "--stage-progress",
    "--stage-progress-text",
    "--stage-done",
    "--stage-done-text",
    "--stage-open-text",
    "--dci-outage",
    "--dci-outage-edge",
    "--dci-outage-ink",
    "--dci-healthy-line",
    "--dci-partial-line",
    "--dci-at-risk-line",
    "--dci-unknown-line",
    "--chip",
    "--chip-ink",
  ]);

  const COLOUR_VALUE = /^(?:#[0-9a-fA-F]{3,8}|rgba?\(.*|hsla?\(.*)$/;

  it("gives every colour token a bright sheet defines a dark value, or says it keeps it", () => {
    const defined = new Map<string, Set<string>>();
    for (const rule of DARK) {
      for (const selector of splitSelectors(rule.selector)) {
        const key = withoutDarkPrefix(selector) || ":root";
        const set = defined.get(key) ?? new Set<string>();
        for (const [property] of declarations(rule.body)) set.add(property);
        defined.set(key, set);
      }
    }

    const missing: string[] = [];
    for (const { file, rules } of BRIGHT) {
      for (const rule of rules) {
        for (const selector of splitSelectors(rule.selector)) {
          for (const [property, value] of declarations(rule.body)) {
            if (!property.startsWith("--") || !COLOUR_VALUE.test(value)) continue;
            if (SAME_IN_DARK.has(property)) continue;
            if (!defined.get(selector)?.has(property)) {
              missing.push(`${file} :: ${selector} { ${property} }`);
            }
          }
        }
      }
    }

    expect(
      missing,
      "colour tokens with no dark value (add one to theme-dark.css, or to SAME_IN_DARK if bright is right):",
    ).toEqual([]);
  });

  const LITERAL = /#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|\b(?:white|black)\b/;
  const COLOUR_PROPERTY =
    /^(?:color|background(?:-color|-image)?|border(?:-(?:top|right|bottom|left|inline|block)(?:-(?:start|end))?)?(?:-color)?|outline(?:-color)?|fill|stroke|box-shadow|text-shadow|caret-color|accent-color|scrollbar-color|text-decoration-color)$/;

  /** The bright rules that write a literal colour and have no rule of their own in the dark sheet. */
  function uncovered(): Record<string, string[]> {
    const covered = new Set(
      DARK.flatMap((rule) => splitSelectors(rule.selector).map(withoutDarkPrefix)),
    );
    const found: Record<string, Set<string>> = {};
    for (const { file, rules } of BRIGHT) {
      for (const rule of rules) {
        const writesColour = declarations(rule.body).some(
          ([property, value]) => COLOUR_PROPERTY.test(property) && LITERAL.test(value),
        );
        if (!writesColour) continue;
        for (const selector of splitSelectors(rule.selector)) {
          if (!covered.has(selector)) (found[file] ??= new Set()).add(selector);
        }
      }
    }
    return Object.fromEntries(
      Object.entries(found)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([file, set]) => [file, [...set].sort()]),
    );
  }

  it("has a dark counterpart for every bright rule that writes a literal colour, bar the listed ones", () => {
    const current = uncovered();
    if (process.env.UPDATE_DARK_BASELINE === "1") {
      writeFileSync(BASELINE_PATH, `${JSON.stringify(current, null, 2)}\n`, "utf8");
      return;
    }
    const kept = JSON.parse(readFileSync(BASELINE_PATH, "utf8")) as Record<string, string[]>;

    const flat = (record: Record<string, string[]>) =>
      new Set(Object.entries(record).flatMap(([file, list]) => list.map((s) => `${file} :: ${s}`)));
    const now = flat(current);
    const listed = flat(kept);

    const unthemed = [...now].filter((entry) => !listed.has(entry));
    const stale = [...listed].filter((entry) => !now.has(entry));

    expect(
      unthemed,
      "bright rules with a literal colour and no dark rule: give each one in theme-dark.css, or list it on purpose",
    ).toEqual([]);
    expect(
      stale,
      "listed as having no dark rule, but it now has one (or no longer writes a colour): remove it from the list",
    ).toEqual([]);
  });
});

describe("dark is readable", () => {
  const ROOT = `${DARK_PREFIX}`;
  const token = (name: string, selector = ROOT) => tokenIn(DARK, selector, name);

  const SURFACES = [
    "--color-background",
    "--color-surface",
    "--color-surface-muted",
    "--color-accent-soft",
  ];
  const TEXTS = [
    "--color-text",
    "--color-text-muted",
    "--color-text-soft",
    "--color-heading",
    "--color-accent",
    "--color-accent-strong",
  ];

  it.each(TEXTS)("%s reads on every surface (4.5:1)", (name) => {
    for (const surface of SURFACES) {
      expect(contrast(token(name), token(surface)), `${name} on ${surface}`).toBeGreaterThanOrEqual(
        4.5,
      );
    }
  });

  it.each([
    ["--color-ok", "--color-ok-surface"],
    ["--color-warn", "--color-warn-surface"],
    ["--color-error", "--color-error-surface"],
  ])("%s reads on %s, and on a card", (ink, surface) => {
    expect(contrast(token(ink), token(surface))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(token(ink), token("--color-surface"))).toBeGreaterThanOrEqual(4.5);
  });

  /** Controls drawn as white words (or a white mark) on the accent blue, which is bright's own fill. */
  const ACCENT_FILLED = [
    ".app-nav__list > .app-nav__item > .app-nav__link--active",
    ".app-nav__list > .app-nav__item > .app-nav__link--active:hover",
    ".ai-sidebar__new",
    ".ai-sidebar__new:hover",
    ".composer__send",
    ".composer__send:hover:not(:disabled)",
    ".answer-text__count",
  ];

  it.each(ACCENT_FILLED)("gives %s a fill its white words read on (4.5:1)", (selector) => {
    // More than one dark rule may carry the selector (a derived shadow, a fill): any may hold the fill.
    const fill = DARK.filter((candidate) =>
      splitSelectors(candidate.selector).includes(`${DARK_PREFIX} ${selector}`),
    )
      .flatMap((candidate) => declarations(candidate.body))
      .find(([property]) => property === "background-color");

    expect(fill, `no fill on ${selector}`).toBeDefined();
    expect(contrast("#ffffff", fill![1])).toBeGreaterThanOrEqual(4.5);
  });

  it("gives what a pressed button of the activities board is filled with a fill white reads on", () => {
    const active = tokenIn(DARK, `${DARK_PREFIX} .coord-page`, "--coord-active");

    expect(contrast("#ffffff", active)).toBeGreaterThanOrEqual(4.5);
    // It is also the ring of a focused field, which has to be seen on a card (3:1).
    expect(contrast(active, token("--color-surface"))).toBeGreaterThanOrEqual(3);
  });

  const STATES = ["healthy", "partial", "at-risk", "critical", "unknown"] as const;
  const PAGE = `${DARK_PREFIX} .dci-page`;

  it.each(STATES)("the DCI state %s reads on its own surface and on a card", (name) => {
    const ink = token(`--dci-${name}`, PAGE);
    const surface = token(`--dci-${name}-surface`, PAGE);

    expect(contrast(ink, surface)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(ink, token("--color-surface"))).toBeGreaterThanOrEqual(4.5);
    for (const text of ["--color-text", "--color-text-muted", "--color-heading"]) {
      expect(contrast(token(text), surface), `${text} on ${name}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(STATES)(
    "the DCI line of a connection in state %s is seen on the canvas (3:1)",
    (name) => {
      let line: string;
      try {
        line = token(`--dci-${name}-line`, PAGE);
      } catch {
        // Not re-valued for dark: its bright value is the one in use, and must clear the bar too.
        const bright = BRIGHT.flatMap(({ rules }) => rules).find(
          (rule) => rule.selector === ".dci-page",
        );
        line = tokenIn(bright ? [bright] : [], ".dci-page", `--dci-${name}-line`);
      }
      const canvas = DARK.flatMap((rule) =>
        rule.selector === `${DARK_PREFIX} .dci-canvas` ? declarations(rule.body) : [],
      ).find(([property]) => property === "background-color");
      expect(canvas, "the dark canvas colour").toBeDefined();

      expect(contrast(line, canvas![1])).toBeGreaterThanOrEqual(3);
    },
  );

  it("keeps the header the same navy in both themes: no dark rule restyles the header or its controls", () => {
    const header = DARK.flatMap((rule) => splitSelectors(rule.selector)).filter((selector) =>
      /\.(?:app-shell__(?:header|title|brand|logo)|app-nav__(?:list|link)|knowledge__trigger|page-search)\b/.test(
        selector,
      ),
    );

    // The active pill of the navigation is the one thing in it that is re-valued, for its words.
    expect(header.filter((selector) => !/app-nav__link--active/.test(selector))).toEqual([]);
  });
});

describe("what the stylesheet says about the sheets themselves", () => {
  it("reads as plain CSS to the reader the tests use (no rule is lost to a stray brace)", () => {
    for (const { file, rules } of BRIGHT) {
      const text = stripComments(readSheet(file));
      const opens = (text.match(/\{/g) ?? []).length;
      const closes = (text.match(/\}/g) ?? []).length;

      expect(opens, file).toBe(closes);
      expect(rules.length, file).toBeGreaterThan(0);
    }
    expect(DARK.length).toBeGreaterThan(100);
  });
});
