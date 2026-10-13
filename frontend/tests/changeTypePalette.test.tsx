/**
 * The activity-type palette, keyed by category name rather than position.
 *
 * The previous version of this file tested a *reversed positional* palette:
 * colour N was whichever category happened to be Nth in the API's response.
 * That contract is gone, and testing it would now be testing the wrong thing
 * - assigning by position is exactly the bug this file exists to keep out.
 * `TYPE_COLOURS[index]` looked stable in a fixture with a fixed label order
 * and silently reassigned every colour the moment a team filter dropped one
 * category from the population.
 *
 * So these check the mapping itself: that a name always resolves to the same
 * colour, however the API happens to have ordered or populated its response.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ChangeTypeByTeamChart } from "@/features/changes/ChangeCharts";
import {
  CHANGE_TYPES,
  TYPE_COLOURS_BY_TYPE,
  colourForType,
  type ChangeType,
} from "@/features/changes/palette";

import { jsonResponse, renderWithProviders } from "./testUtils";

const HERE = dirname(fileURLToPath(import.meta.url));

const FILTERS = {
  range: {
    from: "2026-08-01T00:00:00.000Z",
    to: "2026-09-01T00:00:00.000Z",
    timezone: "Asia/Jerusalem",
    preset: "last_month" as const,
    label: "חודש אחרון",
  },
  team: null,
  timezone: "Asia/Jerusalem",
  setPreset: vi.fn(),
  setCustom: vi.fn(),
  setTeam: vi.fn(),
  preset: "last_month" as const,
  custom: { start: "", end: "" },
  error: "",
};

function stubTypesByTeam(labels: string[], teams: Record<string, unknown>[] = []) {
  const response = {
    applied_range: {
      start: "2026-08-01T00:00:00+03:00",
      end: "2026-09-01T00:00:00+03:00",
      timezone: "Asia/Jerusalem",
    },
    labels,
    teams,
    completed_only: true,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: unknown) =>
      String(url).includes("types-by-team") ? jsonResponse(response) : jsonResponse({}),
    ),
  );
}

/** The rendered legend's swatch colours, keyed by the label it labels. */
async function renderedSwatchColours(): Promise<Record<string, string>> {
  renderWithProviders(<ChangeTypeByTeamChart filters={FILTERS} />);
  const legend = await screen.findByRole("list");
  const items = within(legend).getAllByRole("listitem");
  const out: Record<string, string> = {};
  for (const item of items) {
    const label = item.textContent?.trim() ?? "";
    const swatch = item.querySelector(".type-legend__swatch") as HTMLElement;
    out[label] = swatch.style.backgroundColor;
  }
  return out;
}

/** The browser reports an inline colour back as `rgb(r, g, b)`. */
function hexToRgb(hex: string): string {
  const value = hex.replace("#", "");
  const parts = [0, 2, 4].map((offset) => parseInt(value.slice(offset, offset + 2), 16));
  return `rgb(${parts.join(", ")})`;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the taxonomy this palette actually covers", () => {
  it("is db_change_type's seven categories, not u_type's three", () => {
    // Inspected from app/services/change_classification/taxonomy.py, not
    // guessed: this chart draws types_by_team()'s `db_change_type`, and that
    // function's own docstring says "never u_type" - a different ServiceNow
    // dimension with its own, unrelated three-value vocabulary
    // (תיאום פעילות יחידתי / פעילות מתפרצת / נוהל תקלה, see
    // CHANGE_U_TYPE_LABELS in app/models/servicenow.py). None of those three
    // strings can ever reach this chart's `labels` array.
    expect(CHANGE_TYPES).toEqual([
      "תחזוקה",
      "שדרוג",
      "גיבוי ושחזור",
      "מיגרציה",
      "גריטה",
      "חידוש תעודות",
      "טיפול בתקלה",
    ]);
  });

  it("has no colour keyed to the unrelated u_type field", () => {
    // Guards the exact confusion the taxonomy note above exists to prevent:
    // "נוהל תקלה" reads like a fault/incident category and is not one here.
    expect(Object.keys(TYPE_COLOURS_BY_TYPE)).not.toContain("נוהל תקלה");
  });
});

describe("the three mandated colours", () => {
  /*
   * The hexes below were reset by hand in `303244f`, the commit that finalised
   * the Phase 16.1 Changes visuals. They are pinned here as the committed
   * product decision rather than re-derived, so a later accidental edit to the
   * palette still fails a test - which is the whole point of this block.
   *
   * Note that maintenance is no longer the pink the Phase 16.1 remediation
   * specified; `#dfd400` is a yellow. That is a deliberate visual change and
   * not a defect to correct here, but it does mean the colour *names* in
   * `palette.ts`'s trailing comments no longer describe their values.
   */
  it("תחזוקה (maintenance, the default category) has its own stable colour", () => {
    expect(TYPE_COLOURS_BY_TYPE["תחזוקה"]).toBe("#dfd400");
  });

  it("חידוש תעודות (certificate renewal) is blue", () => {
    expect(TYPE_COLOURS_BY_TYPE["חידוש תעודות"]).toBe("#1052e2");
  });

  it("the fault/incident category is red", () => {
    // The requested key was "נוהל תקלה", which - per the taxonomy tests above
    // - is not a category this chart can ever draw. `טיפול בתקלה` ("handling
    // of a fault") is the real category in db_change_type that carries that
    // meaning, and is the one that receives the alert red.
    expect(TYPE_COLOURS_BY_TYPE["טיפול בתקלה"]).toBe("#e05353");
  });
});

describe("every canonical type", () => {
  it("has an explicit, stable colour", () => {
    for (const type of CHANGE_TYPES) {
      expect(TYPE_COLOURS_BY_TYPE[type], `${type} has no colour`).toMatch(/^#[0-9a-f]{6}$/i);
    }
  });

  it("is a colour no other category shares", () => {
    const colours = CHANGE_TYPES.map((type) => TYPE_COLOURS_BY_TYPE[type]);
    expect(new Set(colours).size).toBe(colours.length);
  });

  it("resolves through the same lookup colourForType uses", () => {
    for (const type of CHANGE_TYPES) {
      expect(colourForType(type)).toBe(TYPE_COLOURS_BY_TYPE[type]);
    }
  });
});

describe("the mapping does not depend on position or population", () => {
  const A: ChangeType = "תחזוקה";
  const B: ChangeType = "מיגרציה";
  const C: ChangeType = "טיפול בתקלה";

  it("gives the same category the same colour under every ordering", () => {
    const orderings = [
      [A, B, C],
      [C, B, A],
      [B, A, C],
      [C, A, B],
    ];
    // Compared as name -> colour, not as a positional array: a shuffled
    // ordering produces its colours in a different *position*, by
    // definition, and asserting the arrays equal positionally would fail for
    // a correct implementation. What must hold is that each *name* still
    // resolves to the one colour that belongs to it, whichever order the
    // caller happened to list the names in.
    const canonical = new Map([A, B, C].map((label) => [label, colourForType(label)]));
    for (const order of orderings) {
      const resolved = new Map(order.map((label) => [label, colourForType(label)]));
      expect(resolved).toEqual(canonical);
    }
  });

  it("keeps a category's colour when another category disappears from the population", () => {
    const full = [A, B, C].map(colourForType);
    const withoutB = [A, C].map(colourForType);

    expect(withoutB).toEqual([full[0], full[2]]);
  });

  it("renders the same colour for a label whether the population has four categories or one", async () => {
    stubTypesByTeam(
      ["תחזוקה", "שדרוג", "גיבוי ושחזור", "מיגרציה"],
      [{ team: "Data", total: 4, counts: { תחזוקה: 1, שדרוג: 1, "גיבוי ושחזור": 1, מיגרציה: 1 } }],
    );
    const full = await renderedSwatchColours();

    vi.unstubAllGlobals();
    stubTypesByTeam(["מיגרציה"], [{ team: "Data", total: 1, counts: { מיגרציה: 1 } }]);
    const narrowed = await renderedSwatchColours();

    expect(narrowed["מיגרציה"]).toBe(full["מיגרציה"]);
  });

  it("renders the same colour for a label under two different API orderings", async () => {
    stubTypesByTeam(
      ["תחזוקה", "שדרוג", "גיבוי ושחזור", "מיגרציה"],
      [{ team: "Data", total: 4, counts: { תחזוקה: 1, שדרוג: 1, "גיבוי ושחזור": 1, מיגרציה: 1 } }],
    );
    const forwards = await renderedSwatchColours();

    vi.unstubAllGlobals();
    stubTypesByTeam(
      ["מיגרציה", "גיבוי ושחזור", "שדרוג", "תחזוקה"],
      [{ team: "Data", total: 4, counts: { תחזוקה: 1, שדרוג: 1, "גיבוי ושחזור": 1, מיגרציה: 1 } }],
    );
    const reversed = await renderedSwatchColours();

    for (const label of Object.keys(forwards)) {
      expect(reversed[label], `${label} changed colour when the API order reversed`).toBe(
        forwards[label],
      );
    }
  });
});

describe("the fallback category", () => {
  it("a fallback תחזוקה is indistinguishable from - and coloured exactly as - a classified one", async () => {
    // effective_change_type() coalesces an unclassified activity to תחזוקה
    // before the API response is built; there is no separate "fallback" flag
    // reaching the frontend; see palette.ts's own note. So there is nothing
    // to construct that a classified תחזוקה fixture does not already cover -
    // this test exists to say so explicitly, rather than leave the guarantee
    // implicit.
    stubTypesByTeam(["תחזוקה"], [{ team: "Data", total: 1, counts: { תחזוקה: 1 } }]);
    const colours = await renderedSwatchColours();

    expect(colours["תחזוקה"]).toBe(hexToRgb(TYPE_COLOURS_BY_TYPE["תחזוקה"]));
  });

  it("never offers an unclassified category", async () => {
    stubTypesByTeam(
      ["תחזוקה", "שדרוג", "גיבוי ושחזור", "מיגרציה"],
      [{ team: "Data", total: 4, counts: { תחזוקה: 1, שדרוג: 1, "גיבוי ושחזור": 1, מיגרציה: 1 } }],
    );
    renderWithProviders(<ChangeTypeByTeamChart filters={FILTERS} />);

    const legend = await screen.findByRole("list");
    expect(within(legend).queryByText("לא סווג")).toBeNull();
    expect(within(legend).getByText("תחזוקה")).toBeInTheDocument();
  });
});

describe("legend and chart agree", () => {
  it("draws each rendered swatch in colourForType's colour for that label", async () => {
    const labels = ["תחזוקה", "שדרוג", "גיבוי ושחזור", "מיגרציה"];
    stubTypesByTeam(labels, [
      { team: "Data", total: 4, counts: { תחזוקה: 1, שדרוג: 1, "גיבוי ושחזור": 1, מיגרציה: 1 } },
    ]);
    const colours = await renderedSwatchColours();

    for (const label of labels) {
      expect(colours[label]).toBe(hexToRgb(colourForType(label)));
    }
  });

  it("uses one lookup for both the legend swatch and the chart bar", () => {
    // Recharts renders the Bar's fill into an SVG jsdom does not lay out
    // (the same reason chartMotion.test.ts and chartMotionCoverage.test.ts
    // read source rather than rendered bars), so the bar half of "legend and
    // chart agree" is proven statically: both call sites in the component
    // source must be the exact same function call, not two lookups that only
    // happen to agree today.
    const source = readFileSync(
      join(HERE, "..", "src", "features", "changes", "ChangeCharts.tsx"),
      "utf8",
    );
    const legendSwatch = /backgroundColor:\s*colourForType\(label\)/;
    const barFill = /fill=\{colourForType\(label\)\}/;

    expect(source, "legend swatch does not call colourForType(label)").toMatch(legendSwatch);
    expect(source, "Bar fill does not call colourForType(label)").toMatch(barFill);
    // Neither call site indexes into an array by position any more.
    expect(source).not.toMatch(/TYPE_COLOURS\[index/);
  });
});
