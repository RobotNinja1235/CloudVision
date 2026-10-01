import type { DciSite } from "@/types/dci";

import { compareText } from "./presentation";

/**
 * Where the four sites, their real connections and the pair tiles are drawn.
 *
 * Pure: the same sites, pairs and width always give the same picture, so it is
 * tested as arithmetic rather than through a browser.
 *
 * **Slots are geometry, not topology.** Four slots have six possible pairings,
 * and there is a template for each - but a template is drawn only for a pair the
 * API returned. Nothing here creates a connection.
 *
 * **A site keeps its slot.** Slots are assigned from the sites' stable keys in
 * code-point order, and in Hebrew reading order: the first key sits top-right,
 * where a reader of this page starts. Refetching, reordering the response or
 * renaming a site's display name moves nothing. The site *names* play no part,
 * because a name says nothing reliable about where a site is.
 *
 * **Tiles never cover each other or a site.** Perimeter tiles sit at their
 * connection's midpoint, where nothing else can be. The two diagonals cross at
 * the centre, so when both exist each tile moves along its own diagonal until
 * the two sit side by side - above the crossing, or below it if something
 * already occupies that space - and then each is raised a further two
 * centimetres toward its upper end, so the pair sits clear of the crossing and
 * reads as two lines rather than one knot. Every candidate is checked against
 * every card and every tile placed before it; a real pair is never dropped to
 * make room, and a raise that would not fit is shortened or given up instead.
 *
 * All values are CSS pixels on a stage of fixed height. Below `minWidth` the
 * stage stops shrinking and its container scrolls instead, so the arrangement is
 * never squeezed into overlap.
 */

export type Slot = "top-right" | "top-left" | "bottom-right" | "bottom-left";

/** Hebrew reading order: right to left, then down. */
export const SLOT_ORDER: readonly Slot[] = ["top-right", "top-left", "bottom-right", "bottom-left"];

export const GEOMETRY = {
  cardWidth: 236,
  cardHeight: 104,
  tileWidth: 156,
  tileHeight: 62,
  height: 460,
  minWidth: 780,
  padX: 28,
  padY: 22,
  /** The widest gap between two cards; wider screens add margin instead. */
  maxGapX: 620,
  /** How far inside a card's corner a diagonal starts. */
  diagonalInset: 26,
  /** The space kept between the two diagonal tiles. */
  tileGap: 18,
  /** The least space kept between a tile and anything else. */
  clearance: 8,
  /**
   * How far each diagonal tile is raised along its own line: two centimetres at
   * the CSS reference of 96 pixels to the inch. A physical length rather than a
   * fraction of the diagonal, because it is a distance the owner measured on the
   * screen and a fraction would grow and shrink with the window.
   */
  diagonalRaise: 76,
} as const;

/** What a raise is shortened to when the full one does not fit, in order. */
const RAISE_STEPS: readonly number[] = [
  GEOMETRY.diagonalRaise,
  GEOMETRY.diagonalRaise * 0.75,
  GEOMETRY.diagonalRaise * 0.5,
  GEOMETRY.diagonalRaise * 0.25,
];

export interface Point {
  x: number;
  y: number;
}

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export type PairKind = "horizontal" | "vertical" | "diagonal";

export interface PairLayout {
  pairId: string;
  kind: PairKind;
  from: Point;
  to: Point;
  tile: Rect;
}

export interface TopologyLayout {
  width: number;
  height: number;
  /** Each site's card, by site key. */
  cards: Map<string, Rect>;
  /** One entry per input pair, in input order. */
  pairs: PairLayout[];
}

export interface PairEndpoints {
  id: string;
  site_a: string;
  site_b: string;
}

/**
 * Each site's slot, or `null` when there are not exactly four sites.
 *
 * Four slots hold four sites. Anything else is a source or configuration fault
 * the page reports; squeezing five sites into four slots, or leaving a slot
 * empty and drawing as if nothing were missing, would picture a topology that
 * does not exist.
 */
export function assignSlots(sites: readonly DciSite[]): Map<string, Slot> | null {
  if (sites.length !== SLOT_ORDER.length) return null;
  const keys = sites.map((site) => site.key).sort(compareText);
  if (new Set(keys).size !== keys.length) return null;
  return new Map(keys.map((key, index) => [key, SLOT_ORDER[index] as Slot]));
}

function row(slot: Slot): "top" | "bottom" {
  return slot.startsWith("top") ? "top" : "bottom";
}

function column(slot: Slot): "left" | "right" {
  return slot.endsWith("left") ? "left" : "right";
}

export function slotRects(width: number): Record<Slot, Rect> {
  const g = GEOMETRY;
  const stageWidth = Math.max(width, g.minWidth);
  const gapX = Math.min(g.maxGapX, stageWidth - 2 * g.padX - 2 * g.cardWidth);
  const left = (stageWidth - (2 * g.cardWidth + gapX)) / 2;
  const right = left + g.cardWidth + gapX;
  const top = g.padY;
  const bottom = g.height - g.padY - g.cardHeight;
  const card = (x: number, y: number): Rect => ({
    x,
    y,
    width: g.cardWidth,
    height: g.cardHeight,
  });
  return {
    "top-left": card(left, top),
    "top-right": card(right, top),
    "bottom-left": card(left, bottom),
    "bottom-right": card(right, bottom),
  };
}

function centeredTile(point: Point): Rect {
  return {
    x: point.x - GEOMETRY.tileWidth / 2,
    y: point.y - GEOMETRY.tileHeight / 2,
    width: GEOMETRY.tileWidth,
    height: GEOMETRY.tileHeight,
  };
}

function along(from: Point, to: Point, t: number): Point {
  return { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t };
}

/** Whether two rectangles come closer than `gap` to each other. */
export function overlaps(a: Rect, b: Rect, gap = 0): boolean {
  return (
    a.x < b.x + b.width + gap &&
    b.x < a.x + a.width + gap &&
    a.y < b.y + b.height + gap &&
    b.y < a.y + a.height + gap
  );
}

function path(kind: PairKind, a: Rect, b: Rect): { from: Point; to: Point } {
  const g = GEOMETRY;
  if (kind === "horizontal") {
    const [near, far] = a.x < b.x ? [a, b] : [b, a];
    const y = near.y + g.cardHeight / 2;
    return { from: { x: near.x + g.cardWidth, y }, to: { x: far.x, y } };
  }
  if (kind === "vertical") {
    const [upper, lower] = a.y < b.y ? [a, b] : [b, a];
    const x = upper.x + g.cardWidth / 2;
    return { from: { x, y: upper.y + g.cardHeight }, to: { x, y: lower.y } };
  }
  const [upper, lower] = a.y < b.y ? [a, b] : [b, a];
  // From the upper card's inner corner to the lower card's inner corner.
  const upperIsLeft = upper.x < lower.x;
  return {
    from: {
      x: upperIsLeft ? upper.x + g.cardWidth - g.diagonalInset : upper.x + g.diagonalInset,
      y: upper.y + g.cardHeight,
    },
    to: {
      x: upperIsLeft ? lower.x + g.diagonalInset : lower.x + g.cardWidth - g.diagonalInset,
      y: lower.y,
    },
  };
}

/**
 * Where the two diagonal tiles go when both diagonals are real.
 *
 * Offsets along each diagonal, tried in order: the smallest move that separates
 * the two tiles by `tileGap`, above the crossing and then below it, then
 * progressively further out. The first arrangement clear of every card and
 * every perimeter tile wins.
 */
function placeDiagonalPair(
  diagonals: { from: Point; to: Point }[],
  occupied: Rect[],
  stage: Rect,
): Rect[] {
  const g = GEOMETRY;
  const first = diagonals[0] as { from: Point; to: Point };
  const span = Math.abs(first.to.x - first.from.x);
  const minimal = (g.tileWidth + g.tileGap) / (2 * span);
  const candidates: number[] = [];
  for (const extra of [0, 0.04, 0.08, 0.12]) {
    const offset = minimal + extra;
    if (offset >= 0.5) continue;
    candidates.push(0.5 - offset, 0.5 + offset);
  }
  const inside = (tile: Rect) =>
    tile.x >= stage.x &&
    tile.y >= stage.y &&
    tile.x + tile.width <= stage.x + stage.width &&
    tile.y + tile.height <= stage.y + stage.height;
  const clearOf = (tiles: Rect[]) => {
    const [one, two] = tiles as [Rect, Rect];
    return (
      tiles.every(inside) &&
      !overlaps(one, two, g.tileGap - 1) &&
      tiles.every((tile) => occupied.every((other) => !overlaps(tile, other, g.clearance)))
    );
  };
  const lengthOf = (diagonal: { from: Point; to: Point }) =>
    Math.hypot(diagonal.to.x - diagonal.from.x, diagonal.to.y - diagonal.from.y);

  for (const t of candidates) {
    const tiles = diagonals.map((diagonal) => centeredTile(along(diagonal.from, diagonal.to, t)));
    if (!clearOf(tiles)) continue;
    // Above the crossing, each tile can be raised toward its upper end: the
    // parameter runs from the upper card to the lower one, so a smaller `t` is
    // higher. Below the crossing there is nothing to raise toward without passing
    // back over it, so that arrangement is left exactly where it is.
    if (t < 0.5) {
      for (const lift of RAISE_STEPS) {
        const raised = diagonals.map((diagonal) =>
          centeredTile(along(diagonal.from, diagonal.to, t - lift / lengthOf(diagonal))),
        );
        if (clearOf(raised)) return raised;
      }
    }
    return tiles;
  }
  // Unreachable at or above `minWidth`, which the tests pin. Still a defined
  // answer rather than no tiles: every real pair stays on the page.
  const fallback = candidates[0] ?? 0.5;
  return diagonals.map((diagonal) => centeredTile(along(diagonal.from, diagonal.to, fallback)));
}

export function layoutTopology(
  width: number,
  slots: ReadonlyMap<string, Slot>,
  pairs: readonly PairEndpoints[],
): TopologyLayout {
  const g = GEOMETRY;
  const stageWidth = Math.max(width, g.minWidth);
  const rects = slotRects(stageWidth);
  const cards = new Map<string, Rect>();
  for (const [key, slot] of slots) cards.set(key, rects[slot]);

  const placed: (PairLayout | null)[] = pairs.map(() => null);
  const diagonalIndexes: number[] = [];
  const occupied: Rect[] = [...cards.values()];

  pairs.forEach((pair, index) => {
    const slotA = slots.get(pair.site_a);
    const slotB = slots.get(pair.site_b);
    if (!slotA || !slotB || slotA === slotB) return;
    const kind: PairKind =
      row(slotA) === row(slotB)
        ? "horizontal"
        : column(slotA) === column(slotB)
          ? "vertical"
          : "diagonal";
    const { from, to } = path(kind, rects[slotA], rects[slotB]);
    const tile = centeredTile(along(from, to, 0.5));
    placed[index] = { pairId: pair.id, kind, from, to, tile };
    if (kind === "diagonal") {
      diagonalIndexes.push(index);
    } else {
      occupied.push(tile);
    }
  });

  if (diagonalIndexes.length === 2) {
    const layouts = diagonalIndexes.map((index) => placed[index] as PairLayout);
    const tiles = placeDiagonalPair(layouts, occupied, {
      x: 0,
      y: 0,
      width: stageWidth,
      height: g.height,
    });
    layouts.forEach((layout, position) => {
      layout.tile = tiles[position] as Rect;
    });
  }

  return {
    width: stageWidth,
    height: g.height,
    cards,
    pairs: placed.filter((layout): layout is PairLayout => layout !== null),
  };
}

/**
 * Tiles in the order a keyboard should meet them: as a Hebrew reader scans the
 * picture - top to bottom, right to left within a row.
 */
export function readingOrder(layouts: readonly PairLayout[]): PairLayout[] {
  const rowOf = (layout: PairLayout) => Math.round(layout.tile.y + layout.tile.height / 2);
  return [...layouts].sort((a, b) => rowOf(a) - rowOf(b) || b.tile.x - a.tile.x);
}
