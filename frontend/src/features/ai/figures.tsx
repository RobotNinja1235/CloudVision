import type { ReactNode } from "react";

/**
 * A number standing on its own in a sentence: "23", "(21)", "30%", "3.5", "1,234".
 *
 * Not a number that is part of something else - the digits of CHG0030129, a date such as
 * 1.11.2026, a time such as 11:00, or an ISO date - which is what the look-around is for. A date
 * written with dots matches nowhere in it, because every piece of it is followed or preceded by a
 * separator and another digit.
 *
 * A figure may carry its minus ("מצב -5"): the sign is part of the figure and the figure is written
 * left to right, because in a right-to-left sentence a bare minus is a neutral and lands after the
 * digits, as "5-".
 */
const FIGURE =
  /(?<![\p{L}\p{N}_#]|\d[.,:/-])(-?\d+(?:[.,]\d{1,3})?%?)(?![\p{L}\p{N}_]|[.,:/-]\d)/gu;

/** The sentence with its figures set apart, so the counts in a computed answer can be found at a glance. */
export function withFigures(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let cursor = 0;
  for (const match of text.matchAll(FIGURE)) {
    const at = match.index ?? 0;
    if (at > cursor) parts.push(text.slice(cursor, at));
    parts.push(
      <strong
        key={at}
        className="answer-text__figure"
        dir={match[0].startsWith("-") ? "ltr" : undefined}
      >
        {match[0]}
      </strong>,
    );
    cursor = at + match[0].length;
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return parts;
}
