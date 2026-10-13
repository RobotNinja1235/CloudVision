/**
 * Where the searched words fall in a piece of text, so the page can mark them.
 *
 * The server matches a word anywhere inside a word, ignoring case; this marks the same
 * way, so what is highlighted is what was found. The words are data, not patterns:
 * `50%`, `a_b` and `(x)` are looked for as written.
 */

export interface Segment {
  text: string;
  hit: boolean;
}

const SPECIALS = /[.*+?^${}()|[\]\\]/g;

export function highlightSegments(text: string, terms: readonly string[]): Segment[] {
  const words = [...new Set(terms.map((term) => term.trim()).filter(Boolean))].sort(
    (a, b) => b.length - a.length,
  );
  if (!text || words.length === 0) return [{ text, hit: false }];
  const pattern = new RegExp(`(${words.map((w) => w.replace(SPECIALS, "\\$&")).join("|")})`, "giu");
  const segments: Segment[] = [];
  let from = 0;
  for (const match of text.matchAll(pattern)) {
    const at = match.index ?? 0;
    if (match[0].length === 0) continue;
    if (at > from) segments.push({ text: text.slice(from, at), hit: false });
    segments.push({ text: match[0], hit: true });
    from = at + match[0].length;
  }
  if (from < text.length) segments.push({ text: text.slice(from), hit: false });
  return segments.length > 0 ? segments : [{ text, hit: false }];
}

/** The words of a query as the server splits them: on any whitespace, no empty ones. */
export function queryWords(query: string): string[] {
  return query.split(/\s+/).filter(Boolean);
}
