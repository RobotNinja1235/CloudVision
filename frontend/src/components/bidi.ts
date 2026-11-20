/**
 * Which way a piece of free text - a title, a team, a service, a name - is written out.
 *
 * The pages read right to left, and so does a Hebrew sentence that mentions English names in it:
 * "Volume אינו מתחבר ל-Virtual Machine" has to read from its first word at the right edge, which
 * is what an `rtl` paragraph does and what `dir="auto"` does not (it takes the first letter, here
 * a Latin one, and writes the whole sentence left to right with its Hebrew words scrambled).
 *
 * So the direction follows the *script of the text*, not its first letter:
 *
 * - any Hebrew in it: `rtl`, as the page is;
 * - Latin letters and no Hebrew: `ltr`, so it is written from its first character and a line that
 *   is too long loses its end (with the ellipsis there) and never its beginning, which an English
 *   name in a right-to-left cell otherwise does;
 * - anything else (a number, a dash, nothing): no direction of its own - the page's.
 */

const HEBREW = /\p{Script=Hebrew}/u;
const LATIN = /\p{Script=Latin}/u;

export type TextDirection = "rtl" | "ltr";

export function bidiDir(text: string | null | undefined): TextDirection | undefined {
  if (!text) return undefined;
  if (HEBREW.test(text)) return "rtl";
  if (LATIN.test(text)) return "ltr";
  return undefined;
}
