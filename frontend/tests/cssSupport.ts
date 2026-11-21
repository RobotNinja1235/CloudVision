/**
 * Just enough CSS reading for the tests that hold the stylesheets to a contract.
 *
 * jsdom paints nothing and `css: false` keeps the sheets out of the test run, so a rule about what a
 * sheet says has to read the sheet. This is a small tolerant reader, not a validator: it flattens
 * `@media` / `@supports` / `@container` blocks into their rules (a rule's `context` says where it was),
 * skips `@keyframes` and `@font-face` (a selector cannot theme those), and understands no nesting,
 * which the sheets of this product do not use.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));

export const STYLES_DIR = join(HERE, "..", "src", "styles");

/** The sheets that draw the bright look, which is the look the dark one must leave alone. */
export const BRIGHT_SHEETS = [
  "global.css",
  "sources.css",
  "dashboards.css",
  "record-detail.css",
  "ai-motion.css",
  "motion.css",
  "card-corners.css",
] as const;

export const DARK_SHEET = "theme-dark.css";
export const TOGGLE_SHEET = "theme-toggle.css";

export interface CssRule {
  /** The selector list, whitespace collapsed. */
  selector: string;
  /** The text between the braces. */
  body: string;
  /** The at-rule prelude(s) it sits in, if any. */
  context: string;
}

export function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

export function readSheet(name: string): string {
  return readFileSync(join(STYLES_DIR, name), "utf8");
}

export function parseCss(source: string, context = ""): CssRule[] {
  const css = context === "" ? stripComments(source) : source;
  const rules: CssRule[] = [];
  const length = css.length;
  let index = 0;
  while (index < length) {
    let cursor = index;
    while (cursor < length && css[cursor] !== "{" && css[cursor] !== ";") cursor++;
    if (cursor >= length) break;
    const prelude = css.slice(index, cursor).trim();
    if (css[cursor] === ";") {
      index = cursor + 1;
      continue;
    }
    let depth = 1;
    let end = cursor + 1;
    while (end < length && depth > 0) {
      const char = css[end];
      if (char === '"' || char === "'") {
        end++;
        while (end < length && css[end] !== char) {
          if (css[end] === "\\") end++;
          end++;
        }
      } else if (char === "{") {
        depth++;
      } else if (char === "}") {
        depth--;
      }
      end++;
    }
    const body = css.slice(cursor + 1, end - 1);
    index = end;
    if (prelude.startsWith("@")) {
      if (/^@(media|supports|container|layer)\b/.test(prelude)) {
        rules.push(...parseCss(body, context ? `${context} ${prelude}` : prelude));
      }
      continue;
    }
    rules.push({ selector: prelude.replace(/\s+/g, " "), body, context });
  }
  return rules;
}

/** A selector list split at its top-level commas (not the ones inside `:is(...)` or `[...]`). */
export function splitSelectors(list: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = "";
  for (const char of list) {
    if (char === "(" || char === "[") depth++;
    if (char === ")" || char === "]") depth--;
    if (char === "," && depth === 0) {
      parts.push(current.trim());
      current = "";
    } else {
      current += char;
    }
  }
  if (current.trim()) parts.push(current.trim());
  return parts;
}

export function declarations(body: string): [string, string][] {
  const out: [string, string][] = [];
  let depth = 0;
  let current = "";
  const flush = () => {
    const colon = current.indexOf(":");
    if (colon > 0) out.push([current.slice(0, colon).trim(), current.slice(colon + 1).trim()]);
    current = "";
  };
  for (const char of body) {
    if (char === "(") depth++;
    if (char === ")") depth--;
    if (char === ";" && depth === 0) flush();
    else current += char;
  }
  flush();
  return out;
}

export const DARK_PREFIX = 'html[data-theme="dark"]';

/** `html[data-theme="dark"] .a .b` becomes `.a .b`; the bare prefix becomes the empty string. */
export function withoutDarkPrefix(selector: string): string {
  return selector.startsWith(DARK_PREFIX) ? selector.slice(DARK_PREFIX.length).trim() : selector;
}

/** The value of a custom property in the first rule whose selector list holds `selector`. */
export function tokenIn(rules: readonly CssRule[], selector: string, name: string): string {
  for (const rule of rules) {
    if (!splitSelectors(rule.selector).includes(selector)) continue;
    const found = declarations(rule.body).find(([property]) => property === name);
    if (found) return found[1];
  }
  throw new Error(`no ${name} in ${selector}`);
}

/** WCAG 2.x relative luminance of `#rrggbb`. */
export function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((index) => {
    const channel = parseInt(hex.slice(index, index + 2), 16) / 255;
    return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(foreground: string, background: string): number {
  const [light, dark] = [luminance(foreground), luminance(background)].sort((a, b) => b - a) as [
    number,
    number,
  ];
  return (light + 0.05) / (dark + 0.05);
}
