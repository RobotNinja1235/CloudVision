/**
 * The DCI topology geometry, as arithmetic.
 *
 * jsdom does not lay anything out, so the picture's guarantees are proved on
 * the pure layout function the page draws from: which slot each site gets,
 * which pairs get a path and a tile, and that no tile ever covers a site card
 * or another tile - for every subset of the six possible pairs, at every width
 * the stage can take.
 */

import { describe, expect, it } from "vitest";

import {
  GEOMETRY,
  SLOT_ORDER,
  assignSlots,
  layoutTopology,
  overlaps,
  readingOrder,
  type PairEndpoints,
  type Rect,
} from "@/features/dci/geometry";
import type { DciSite } from "@/types/dci";

/** Test data only: four arbitrary sites, deliberately not in key order. */
const SITES: DciSite[] = [
  { key: "site-west", display_name: "West DC" },
  { key: "site-east", display_name: "DC East-01" },
  { key: "site-north", display_name: "מרכז צפון" },
  { key: "site-south", display_name: "מרכז דרום (גיבוי)" },
];

const KEYS = SITES.map((site) => site.key);

/** Every unordered pair of the four sites: the six possible templates. */
const ALL_PAIRS: PairEndpoints[] = KEYS.flatMap((a, i) =>
  KEYS.slice(i + 1).map((b) => ({ id: `${a}|${b}`, site_a: a, site_b: b })),
);

const WIDTHS = [0, 400, GEOMETRY.minWidth, 820, 900, 1000, 1200, 1440, 1800, 2600];

function subsets<T>(items: readonly T[]): T[][] {
  return Array.from({ length: 2 ** items.length }, (_, mask) =>
    items.filter((_, index) => (mask >> index) & 1),
  );
}

function slots() {
  const assigned = assignSlots(SITES);
  if (!assigned) throw new Error("four sites must have slots");
  return assigned;
}

function finite(rect: Rect): boolean {
  return [rect.x, rect.y, rect.width, rect.height].every(Number.isFinite);
}

describe("slot assignment", () => {
  it("gives four sites four distinct slots", () => {
    const assigned = slots();
    expect(new Set(assigned.values()).size).toBe(4);
    expect([...assigned.keys()].sort()).toEqual([...KEYS].sort());
  });

  it("orders sites by their stable key, in Hebrew reading order", () => {
    const assigned = slots();
    expect(assigned.get("site-east")).toBe(SLOT_ORDER[0]);
    expect(assigned.get("site-north")).toBe(SLOT_ORDER[1]);
    expect(assigned.get("site-south")).toBe(SLOT_ORDER[2]);
    expect(assigned.get("site-west")).toBe(SLOT_ORDER[3]);
    expect(SLOT_ORDER[0]).toBe("top-right");
  });

  it("does not depend on the order the API returned the sites in", () => {
    expect(assignSlots([...SITES].reverse())).toEqual(assignSlots(SITES));
  });

  it("does not move a site whose display name changed", () => {
    const renamed = SITES.map((site) => ({
      ...site,
      display_name: `${site.display_name} (renamed)`,
    }));
    expect(assignSlots(renamed)).toEqual(assignSlots(SITES));
  });

  it.each([0, 1, 3, 5, 6])("assigns no slots for %i sites", (count) => {
    const sites = Array.from({ length: count }, (_, index) => ({
      key: `k${index}`,
      display_name: `k${index}`,
    }));
    expect(assignSlots(sites)).toBeNull();
  });

  it("assigns no slots when two sites share a key", () => {
    const sites = [...SITES.slice(0, 3), { key: "site-west", display_name: "again" }];
    expect(assignSlots(sites)).toBeNull();
  });
});

describe("which pairs are drawn", () => {
  it("draws exactly the pairs it was given, for every subset of the six", () => {
    for (const pairs of subsets(ALL_PAIRS)) {
      const layout = layoutTopology(1000, slots(), pairs);
      expect(layout.pairs.map((item) => item.pairId).sort()).toEqual(
        pairs.map((pair) => pair.id).sort(),
      );
    }
  });

  it("draws nothing for a pair naming a site without a slot", () => {
    const layout = layoutTopology(1000, slots(), [
      { id: "ghost", site_a: "site-east", site_b: "not-returned" },
    ]);
    expect(layout.pairs).toEqual([]);
  });

  it("classifies the six templates as two rows, two columns and two diagonals", () => {
    const layout = layoutTopology(1000, slots(), ALL_PAIRS);
    const kinds = layout.pairs.map((item) => item.kind).sort();
    expect(kinds).toEqual([
      "diagonal",
      "diagonal",
      "horizontal",
      "horizontal",
      "vertical",
      "vertical",
    ]);
  });

  it("places every site card whatever the pairs", () => {
    const layout = layoutTopology(1000, slots(), []);
    expect(layout.cards.size).toBe(4);
    expect(layout.pairs).toEqual([]);
  });
});

describe("nothing covers anything", () => {
  for (const width of WIDTHS) {
    it(`keeps every tile clear at ${width}px, for all 64 pair sets`, () => {
      for (const pairs of subsets(ALL_PAIRS)) {
        const layout = layoutTopology(width, slots(), pairs);
        const cards = [...layout.cards.values()];
        const tiles = layout.pairs.map((item) => item.tile);
        const stage: Rect = { x: 0, y: 0, width: layout.width, height: layout.height };

        for (const rect of [...cards, ...tiles]) {
          expect(finite(rect)).toBe(true);
          expect(rect.x).toBeGreaterThanOrEqual(stage.x);
          expect(rect.y).toBeGreaterThanOrEqual(stage.y);
          expect(rect.x + rect.width).toBeLessThanOrEqual(stage.width);
          expect(rect.y + rect.height).toBeLessThanOrEqual(stage.height);
        }
        tiles.forEach((tile, index) => {
          for (const card of cards) expect(overlaps(tile, card, GEOMETRY.clearance)).toBe(false);
          tiles.slice(index + 1).forEach((other) => expect(overlaps(tile, other)).toBe(false));
        });
      }
    });
  }

  it("keeps both diagonal tiles on their own diagonals, side by side", () => {
    const layout = layoutTopology(1200, slots(), ALL_PAIRS);
    const diagonals = layout.pairs.filter((item) => item.kind === "diagonal");
    expect(diagonals).toHaveLength(2);
    for (const item of diagonals) {
      const cx = item.tile.x + item.tile.width / 2;
      const cy = item.tile.y + item.tile.height / 2;
      // The tile's centre lies on the segment from `from` to `to`.
      const t = (cy - item.from.y) / (item.to.y - item.from.y);
      expect(t).toBeGreaterThan(0);
      expect(t).toBeLessThan(1);
      expect(cx).toBeCloseTo(item.from.x + (item.to.x - item.from.x) * t, 6);
    }
    const [one, two] = diagonals.map((item) => item.tile) as [Rect, Rect];
    expect(one.y).toBeCloseTo(two.y, 6);
    expect(Math.abs(one.x - two.x)).toBeGreaterThanOrEqual(GEOMETRY.tileWidth);
  });

  it("puts a lone diagonal's tile at the centre", () => {
    const diagonal = ALL_PAIRS.find(
      (pair) => layoutTopology(1000, slots(), [pair]).pairs[0]?.kind === "diagonal",
    ) as PairEndpoints;
    const layout = layoutTopology(1000, slots(), [diagonal]);
    const tile = layout.pairs[0]?.tile as Rect;
    expect(tile.x + tile.width / 2).toBeCloseTo(layout.width / 2, 6);
  });
});

describe("the raised diagonal tiles", () => {
  /**
   * How far each diagonal's tile sits above where the plain arrangement puts it,
   * measured along its own line: the plain arrangement is the smallest move that
   * parts the two tiles, which is what the layout tries first.
   */
  function raisedBy(width: number): number[] {
    const layout = layoutTopology(width, slots(), ALL_PAIRS);
    return layout.pairs
      .filter((item) => item.kind === "diagonal")
      .map((item) => {
        const length = Math.hypot(item.to.x - item.from.x, item.to.y - item.from.y);
        const span = Math.abs(item.to.x - item.from.x);
        const plain = 0.5 - (GEOMETRY.tileWidth + GEOMETRY.tileGap) / (2 * span);
        const centreY = item.tile.y + item.tile.height / 2;
        const t = (centreY - item.from.y) / (item.to.y - item.from.y);
        return (plain - t) * length;
      });
  }

  it("is two centimetres: 76 pixels at the CSS reference of 96 to the inch", () => {
    expect(GEOMETRY.diagonalRaise).toBeCloseTo((2 / 2.54) * 96, 0);
  });

  it.each([1000, 1200, 1440, 1800, 2600])(
    "moves each tile its two centimetres along its own line at %ipx",
    (width) => {
      const raised = raisedBy(width);
      expect(raised).toHaveLength(2);
      for (const moved of raised) expect(moved).toBeCloseTo(GEOMETRY.diagonalRaise, 4);
    },
  );

  it.each([1000, 1440, 2600])("keeps both tiles on their lines, level, at %ipx", (width) => {
    const layout = layoutTopology(width, slots(), ALL_PAIRS);
    const diagonals = layout.pairs.filter((item) => item.kind === "diagonal");
    const levels: number[] = [];
    for (const item of diagonals) {
      const cx = item.tile.x + item.tile.width / 2;
      const cy = item.tile.y + item.tile.height / 2;
      const t = (cy - item.from.y) / (item.to.y - item.from.y);
      // Still strictly between the cards - raised toward the upper end, not past it.
      expect(t).toBeGreaterThan(0);
      expect(cx).toBeCloseTo(item.from.x + (item.to.x - item.from.x) * t, 6);
      levels.push(item.tile.y);
    }
    expect(levels[0]).toBeCloseTo(levels[1] as number, 6);
  });

  it("raises them clear of the crossing: above where the plain arrangement has them", () => {
    const layout = layoutTopology(1440, slots(), ALL_PAIRS);
    const crossing = GEOMETRY.height / 2;
    for (const item of layout.pairs.filter((pair) => pair.kind === "diagonal")) {
      expect(item.tile.y + item.tile.height).toBeLessThan(crossing);
    }
  });
});

describe("stage size", () => {
  it("never shrinks below its minimum width", () => {
    expect(layoutTopology(300, slots(), ALL_PAIRS).width).toBe(GEOMETRY.minWidth);
  });

  it("follows the container above it, at a fixed height", () => {
    const layout = layoutTopology(1400, slots(), ALL_PAIRS);
    expect(layout.width).toBe(1400);
    expect(layout.height).toBe(GEOMETRY.height);
  });

  it("gives the same answer for the same input", () => {
    expect(layoutTopology(1111, slots(), ALL_PAIRS)).toEqual(
      layoutTopology(1111, slots(), ALL_PAIRS),
    );
  });
});

describe("keyboard order", () => {
  it("meets tiles top to bottom, right to left", () => {
    const ordered = readingOrder(layoutTopology(1200, slots(), ALL_PAIRS).pairs);
    const centres = ordered.map((item) => ({
      x: item.tile.x + item.tile.width / 2,
      y: Math.round(item.tile.y + item.tile.height / 2),
    }));
    for (let index = 1; index < centres.length; index += 1) {
      const previous = centres[index - 1] as { x: number; y: number };
      const current = centres[index] as { x: number; y: number };
      expect(current.y > previous.y || (current.y === previous.y && current.x < previous.x)).toBe(
        true,
      );
    }
  });
});
