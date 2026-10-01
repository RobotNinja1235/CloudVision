import type { DciPairSummary } from "@/types/dci";

import { PairGlyph } from "./icons";
import { siteName, type SiteNames } from "./presentation";

/**
 * A pair's two names with the circuit drawn between them.
 *
 * Each name is a `bdi`, kept whole: a name set in one script inside a sentence in
 * another must not have its punctuation reordered by the surrounding direction,
 * and "DC East-01" must not break after its hyphen. The glyph is decoration; what
 * a screen reader hears between the two names is a visually hidden "ל-", the same
 * word the plain-text form (`pairLabel`) and the drawer's title use, so the two
 * ways of writing a pair are read the same.
 */
export function PairName({
  pair,
  names,
}: {
  pair: Pick<DciPairSummary, "site_a" | "site_b">;
  names: SiteNames;
}) {
  return (
    <span className="dci-pair">
      <bdi className="dci-pair__site">{siteName(names, pair.site_a)}</bdi>
      <PairGlyph className="dci-pair__glyph" />
      <span className="visually-hidden">ל-</span>
      <bdi className="dci-pair__site">{siteName(names, pair.site_b)}</bdi>
    </span>
  );
}
