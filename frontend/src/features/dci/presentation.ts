import type {
  DciDownLine,
  DciFamily,
  DciFamilyState,
  DciLineState,
  DciPairDetailResponse,
  DciPairState,
  DciPairSummary,
  DciSite,
  DciTopologyResponse,
} from "@/types/dci";
import { DCI_FAMILIES } from "@/types/dci";

import { LINE_STATE_LABELS, PAIR_STATE_LABELS } from "./labels";

/**
 * Presentation over what the API returned - lookups, labels and counts.
 *
 * What is allowed here is exactly what a reader could do with a pencil: look a
 * name up, add the counts the API already made, put rows in order. What is not
 * is anything the backend owns - which pairs exist, what state a line or a
 * pair is in, whether evidence is fresh. None of those is computed below.
 */

/**
 * The CSS modifier for a state: `dci-tile--partial`, `dci-line--down`,
 * `dci-tile--at-risk`. The hyphen is the stylesheet's spelling of the API's
 * underscore.
 */
export function stateTone(state: DciPairState | DciLineState | DciFamilyState): string {
  return state.toLowerCase().replace("_", "-");
}

export type SiteNames = ReadonlyMap<string, string>;

export function siteNames(sites: readonly DciSite[]): SiteNames {
  return new Map(sites.map((site) => [site.key, site.display_name || site.key]));
}

export function siteName(names: SiteNames, key: string): string {
  return names.get(key) ?? key;
}

/**
 * `A ל-B`: both names as the source spells them, in words.
 *
 * The plain-text form, for everywhere a string is what there is - a select's
 * option, a sentence, an accessible name, a sort key. It says "to" the way the
 * drawer's own title does ("קווי DCI בין A ל-B"), because a symbol in text is
 * read aloud as a symbol, and an arrow is neither the right word for a circuit
 * that carries traffic both ways nor one anybody wants announced. Where the page
 * can draw, it draws `PairName` instead.
 */
export function pairLabel(
  pair: Pick<DciPairSummary, "site_a" | "site_b">,
  names: SiteNames,
): string {
  return `${siteName(names, pair.site_a)} ל-${siteName(names, pair.site_b)}`;
}

export interface LineCounts {
  up: number;
  down: number;
  unknown: number;
}

/** The pair's line states, added across its two families. */
export function pairLineCounts(pair: DciPairSummary): LineCounts {
  return DCI_FAMILIES.reduce<LineCounts>(
    (total, family) => ({
      up: total.up + pair.families[family].up,
      down: total.down + pair.families[family].down,
      unknown: total.unknown + pair.families[family].unknown,
    }),
    { up: 0, down: 0, unknown: 0 },
  );
}

/**
 * One family of a pair as a tile writes it: how many of its lines are up, out of
 * how many it has. "2/3" is the whole of the redundancy story - and the state
 * beside it is the backend's reading of that number, never this file's.
 */
export interface FamilyRatio {
  family: DciFamily;
  state: DciFamilyState;
  up: number;
  total: number;
}

/** The families a pair actually has, DATA first. An absent family is not a failure. */
export function familyRatios(pair: DciPairSummary): FamilyRatio[] {
  return DCI_FAMILIES.flatMap((family) => {
    const summary = pair.families[family];
    return summary.line_count === 0
      ? []
      : [{ family, state: summary.state, up: summary.up, total: summary.line_count }];
  });
}

/** `DATA 2/3 · OOB 2/2`. */
export function ratiosText(pair: DciPairSummary): string {
  return familyRatios(pair)
    .map((ratio) => `${ratio.family} ${ratio.up}/${ratio.total}`)
    .join(" · ");
}

/** What a site card says: its real peers, and the circuits that end there. */
export interface SiteSummary extends LineCounts {
  peers: number;
  lines: number;
  /** The worst state among the pairs that end here, or null when none does. */
  worst: DciPairState | null;
}

export function siteSummaries(
  sites: readonly DciSite[],
  pairs: readonly DciPairSummary[],
): Map<string, SiteSummary> {
  const summaries = new Map<string, SiteSummary>(
    sites.map((site) => [
      site.key,
      { peers: 0, lines: 0, up: 0, down: 0, unknown: 0, worst: null },
    ]),
  );
  for (const pair of pairs) {
    const counts = pairLineCounts(pair);
    for (const key of [pair.site_a, pair.site_b]) {
      const summary = summaries.get(key);
      if (!summary) continue;
      summary.worst = summary.worst === null ? pair.state : worseOf(summary.worst, pair.state);
      summary.peers += 1;
      summary.lines += pair.line_count;
      summary.up += counts.up;
      summary.down += counts.down;
      summary.unknown += counts.unknown;
    }
  }
  return summaries;
}

/**
 * The pairs that end at a site, worst first, with the site on the far end of
 * each. The order is for scanning: the connection an operator must look at first
 * is the one at the top.
 */
export function pairsOfSite(
  siteKey: string,
  pairs: readonly DciPairSummary[],
  names: SiteNames,
): { pair: DciPairSummary; peer: string }[] {
  return pairs
    .filter((pair) => pair.site_a === siteKey || pair.site_b === siteKey)
    .map((pair) => ({ pair, peer: pair.site_a === siteKey ? pair.site_b : pair.site_a }))
    .sort(
      (a, b) =>
        STATE_ORDER[a.pair.state] - STATE_ORDER[b.pair.state] ||
        compareText(siteName(names, a.peer), siteName(names, b.peer)),
    );
}

/** The exceptions worth a glance, in words: `1 למטה · 1 לא ידוע`. */
export function exceptionText(counts: LineCounts): string {
  const parts: string[] = [];
  if (counts.down) parts.push(`${counts.down} ${LINE_STATE_LABELS.DOWN}`);
  if (counts.unknown) parts.push(`${counts.unknown} ${LINE_STATE_LABELS.UNKNOWN}`);
  return parts.join(" · ");
}

export function linesText(count: number): string {
  return count === 1 ? "קו אחד" : `${count} קווים`;
}

/**
 * What a pair tile says to a screen reader: everything its colour, position and
 * text say to a sighted reader, starting with the words that are visible on it.
 */
export function pairAccessibleName(pair: DciPairSummary, names: SiteNames): string {
  const parts = [
    `${pairLabel(pair, names)}: ${PAIR_STATE_LABELS[pair.state]}`,
    linesText(pair.line_count),
  ];
  // How many are left in each family is what the colour is a reading of.
  const left = familyRatios(pair).map(
    (ratio) => `${ratio.family}: ${ratio.up} מתוך ${ratio.total} פעילים`,
  );
  if (left.length > 0) parts.push(left.join(", "));
  const exceptions = exceptionText(pairLineCounts(pair));
  if (exceptions) parts.push(exceptions);
  if (pair.is_stale) parts.push("נתונים לא עדכניים");
  return parts.join(", ");
}

/**
 * Pairs in reading order: the worst state first, then by name. The order is the
 * backend's own precedence for a pair - an outage, then one line from an outage,
 * then evidence that is missing, then redundancy that remains - so a site card
 * and a table row rank two states the way the pair's own state was chosen.
 */
const STATE_ORDER = { CRITICAL: 0, AT_RISK: 1, UNKNOWN: 2, PARTIAL: 3, HEALTHY: 4 } as const;

/** The worse of two states, by the same scanning order. */
export function worseOf(a: DciPairState, b: DciPairState): DciPairState {
  return STATE_ORDER[a] <= STATE_ORDER[b] ? a : b;
}

/** Every down line of a pair set, DATA first - for a site that has several pairs. */
export function downLinesOf(pairs: readonly DciPairSummary[]): DciDownLine[] {
  return pairs.flatMap((pair) => pair.down_lines);
}

export function pairsForList(pairs: readonly DciPairSummary[], names: SiteNames): DciPairSummary[] {
  return [...pairs].sort(
    (a, b) =>
      STATE_ORDER[a.state] - STATE_ORDER[b.state] ||
      compareText(pairLabel(a, names), pairLabel(b, names)),
  );
}

/** A locale-independent order, so two browsers never disagree about it. */
export function compareText(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * How a pair-detail response relates to the topology on screen.
 *
 * `same` - one publication; its counts must agree, and do.
 * `contradiction` - one publication, and they do not: an impossible answer.
 * `detail-newer` / `topology-newer` - a publication landed between the two
 *   requests. Nothing is wrong; the older one is refetched.
 */
export type SnapshotRelation = "same" | "contradiction" | "detail-newer" | "topology-newer";

export function compareSnapshots(
  topology: DciTopologyResponse,
  detail: DciPairDetailResponse,
): SnapshotRelation {
  const shown = topology.source.published_run_id;
  const read = detail.source.published_run_id;
  if (shown !== null && read !== null && shown !== read) {
    return read > shown ? "detail-newer" : "topology-newer";
  }
  if (shown !== read) return read === null ? "topology-newer" : "detail-newer";
  const summary = topology.pairs.find((pair) => pair.id === detail.pair.id);
  if (!summary) return "contradiction";
  const agree =
    summary.line_count === detail.pair.line_count &&
    summary.data_count === detail.pair.data_count &&
    summary.oob_count === detail.pair.oob_count &&
    summary.site_a === detail.pair.site_a &&
    summary.site_b === detail.pair.site_b;
  return agree ? "same" : "contradiction";
}
