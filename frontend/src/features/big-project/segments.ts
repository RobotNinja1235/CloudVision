/**
 * Cutting a piece of text at the project's own phrase.
 *
 * Pure, so it is tested as arithmetic over strings; `highlight.tsx` is the part
 * that draws it.
 *
 * The match follows the rule the server decides membership by, as far as a
 * browser can: case-insensitive, and a run of any of the whitespace characters
 * the project contract treats as one space - ordinary, tab, newline, and the two
 * no-break spaces phones insert - matches a space in the phrase. It does not try
 * to repeat the server's Unicode normalisation: a phrase that differs only in
 * its composition is simply not marked, which costs a highlight and never a
 * record.
 */

/** The whitespace the project phrase contract treats as an ordinary space. */
const WHITESPACE_CLASS = "[ \\t\\n\\r\\u00a0\\u202f]+";

const WORD_BREAK = /[ \t\n\r\u00a0\u202f]+/;

const REGEX_SPECIALS = /[.*+?^${}()|[\]\\]/g;

function patternFor(term: string): string {
  return term
    .trim()
    .split(WORD_BREAK)
    .map((word) => word.replace(REGEX_SPECIALS, "\\$&"))
    .join(WHITESPACE_CLASS);
}

/** One expression matching any of the terms, longest first, or null for none. */
export function termExpression(terms: readonly string[]): RegExp | null {
  const alternatives = terms
    .filter((term) => term.trim() !== "")
    .sort((a, b) => b.length - a.length)
    .map(patternFor);
  if (alternatives.length === 0) return null;
  return new RegExp(`(${alternatives.join("|")})`, "giu");
}

export interface TextSegment {
  text: string;
  /** Whether this stretch is one of the terms. */
  match: boolean;
}

/** The text cut into stretches that are, or are not, one of the terms. */
export function segmentsOf(text: string, terms: readonly string[]): TextSegment[] {
  const expression = termExpression(terms);
  if (!expression || text === "") return [{ text, match: false }];
  // A capturing group in `split` puts each match at an odd index.
  return text
    .split(expression)
    .map((part, index) => ({ text: part, match: index % 2 === 1 }))
    .filter((segment) => segment.text !== "");
}
