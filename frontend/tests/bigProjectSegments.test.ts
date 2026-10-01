/**
 * Cutting text at the project's own phrase.
 *
 * The match has to follow the rule the server decided membership by, as far as a
 * browser can, and has to be safe on every string it is handed: a phrase with a
 * regex special in it must match itself and nothing else.
 */

import { describe, expect, it } from "vitest";

import { segmentsOf, termExpression } from "@/features/big-project/segments";

const PHRASE = "הפרויקט הגדול";

/** The matches only, in order. */
function matches(text: string, terms: string[]): string[] {
  return segmentsOf(text, terms)
    .filter((segment) => segment.match)
    .map((segment) => segment.text);
}

/** Putting the segments back together gives the text exactly. */
function rejoined(text: string, terms: string[]): string {
  return segmentsOf(text, terms)
    .map((segment) => segment.text)
    .join("");
}

describe("finding the phrase", () => {
  it("cuts the text at the phrase and nowhere else", () => {
    expect(segmentsOf(`התחלנו ${PHRASE} אתמול`, [PHRASE])).toEqual([
      { text: "התחלנו ", match: false },
      { text: PHRASE, match: true },
      { text: " אתמול", match: false },
    ]);
  });

  it("finds every occurrence", () => {
    expect(matches(`${PHRASE}, ${PHRASE} ושוב ${PHRASE}`, [PHRASE])).toEqual([
      PHRASE,
      PHRASE,
      PHRASE,
    ]);
  });

  it("is case-insensitive, like the membership rule", () => {
    expect(matches("the BIG project, the big PROJECT", ["Big Project"])).toEqual([
      "BIG project",
      "big PROJECT",
    ]);
  });

  it("keeps the text's own case in what it marks", () => {
    expect(matches("Big Project", ["big project"])).toEqual(["Big Project"]);
  });

  it("matches a phrase's space against every whitespace the project contract counts", () => {
    for (const glue of [" ", "  ", "\t", "\n", "\u00a0", "\u202f", " \u00a0\u202f "]) {
      expect(matches(`בפרויקט ${"הפרויקט"}${glue}${"הגדול"}`, [PHRASE])).toEqual([
        `הפרויקט${glue}הגדול`,
      ]);
    }
  });

  it("does not match across whitespace the contract does not count", () => {
    // An em space is not one of the enumerated characters, on the server either.
    expect(matches("הפרויקט\u2003הגדול", [PHRASE])).toEqual([]);
  });

  it("does not match words in a different order or with a word between them", () => {
    expect(matches("הגדול הפרויקט", [PHRASE])).toEqual([]);
    expect(matches("הפרויקט החדש הגדול", [PHRASE])).toEqual([]);
  });
});

describe("more than one term", () => {
  it("marks each, and prefers the longer where one contains the other", () => {
    expect(
      matches("Big Project Atlas and Big Project", ["Big Project", "Big Project Atlas"]),
    ).toEqual(["Big Project Atlas", "Big Project"]);
  });

  it("does not let the caller's array be reordered", () => {
    const terms = ["a", "abc"];
    termExpression(terms);

    expect(terms).toEqual(["a", "abc"]);
  });
});

describe("a term is data, not a pattern", () => {
  it.each(["100%", "a.b", "a+b", "(x)", "[y]", "a|b", "a\\b", "^start$", "what?", "a*b", "{1}"])(
    "matches %s literally",
    (term) => {
      expect(matches(`before ${term} after`, [term])).toEqual([term]);
    },
  );

  it("does not let a special character widen the match", () => {
    expect(matches("axb", ["a.b"])).toEqual([]);
    expect(matches("ab", ["a+b"])).toEqual([]);
    expect(matches("anything", [".*"])).toEqual([]);
  });
});

describe("nothing to find", () => {
  it("returns the whole text as one unmarked piece when no term occurs", () => {
    expect(segmentsOf("שום דבר מיוחד", [PHRASE])).toEqual([
      { text: "שום דבר מיוחד", match: false },
    ]);
  });

  it("ignores a blank term, which would otherwise match between every letter", () => {
    expect(termExpression(["", "   "])).toBeNull();
    expect(segmentsOf("abc", ["", "  "])).toEqual([{ text: "abc", match: false }]);
  });

  it("returns an empty piece for empty text without throwing", () => {
    expect(segmentsOf("", [PHRASE])).toEqual([{ text: "", match: false }]);
  });

  it("has no expression for no terms", () => {
    expect(termExpression([])).toBeNull();
  });
});

describe("the text itself is never changed", () => {
  it.each([
    `התחלנו ${PHRASE} אתמול`,
    `${PHRASE}`,
    `  ${PHRASE}  `,
    `${PHRASE}${PHRASE}`,
    "a\nb\u00a0c",
    "no match here",
  ])("rejoins to the original for %j", (text) => {
    expect(rejoined(text, [PHRASE])).toBe(text);
  });
});
