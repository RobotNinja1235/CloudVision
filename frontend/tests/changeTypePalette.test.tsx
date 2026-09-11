/**
 * The activity-type palette, after the order was reversed.
 *
 * Reversing a colour sequence is the kind of change that is trivially easy to
 * do to the wrong thing: reverse the categories instead of the colours and the
 * chart still renders, still has seven bars, still has a legend — and every
 * activity is now filed under somebody else's heading.
 *
 * So these check the mapping rather than the array: which colour each named
 * category is actually drawn in, read off the rendered legend.
 */

import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChangeTypeByTeamChart } from "@/features/changes/ChangeCharts";
import { TYPE_COLOURS } from "@/features/changes/palette";

import { jsonResponse, renderWithProviders } from "./testUtils";

/** The order the reference established, before the reversal. */
const ORIGINAL = ["#1877e8", "#1ec8d8", "#8b2fe0", "#f472b6", "#15803d", "#f59e0b", "#be123c"];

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

/** Four real categories, in the order the API returns them. */
const LABELS = ["תחזוקה", "שדרוג", "גיבוי ושחזור", "מיגרציה"];

const RESPONSE = {
  applied_range: {
    start: "2026-08-01T00:00:00+03:00",
    end: "2026-09-01T00:00:00+03:00",
    timezone: "Asia/Jerusalem",
  },
  labels: LABELS,
  teams: [
    { team: "Data", total: 4, counts: { תחזוקה: 1, שדרוג: 1, "גיבוי ושחזור": 1, מיגרציה: 1 } },
  ],
  completed_only: true,
};

describe("the reversed activity-type palette", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: unknown) =>
        String(url).includes("types-by-team") ? jsonResponse(RESPONSE) : jsonResponse({}),
      ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("is the original sequence, reversed", () => {
    expect(TYPE_COLOURS).toEqual([...ORIGINAL].reverse());
  });

  it("still has one colour per category and no duplicates", () => {
    expect(TYPE_COLOURS).toHaveLength(ORIGINAL.length);
    expect(new Set(TYPE_COLOURS).size).toBe(TYPE_COLOURS.length);
  });

  it("keeps the same colours, only in a different order", () => {
    // A reversal must not introduce or drop a colour; if it did, the palette
    // was rewritten rather than reversed.
    expect([...TYPE_COLOURS].sort()).toEqual([...ORIGINAL].sort());
  });

  it("draws each category in its position's colour", async () => {
    renderWithProviders(<ChangeTypeByTeamChart filters={FILTERS} />);

    const legend = await screen.findByRole("list");
    const items = within(legend).getAllByRole("listitem");

    expect(items.map((item) => item.textContent?.trim())).toEqual(LABELS);
    items.forEach((item, index) => {
      const swatch = item.querySelector(".type-legend__swatch") as HTMLElement;
      expect(swatch.style.backgroundColor).toBe(hexToRgb(TYPE_COLOURS[index] as string));
    });
  });

  it("does not reverse the categories themselves", async () => {
    // The data order is the API's. Only the colours moved.
    renderWithProviders(<ChangeTypeByTeamChart filters={FILTERS} />);

    const legend = await screen.findByRole("list");
    const labels = within(legend)
      .getAllByRole("listitem")
      .map((item) => item.textContent?.trim());

    expect(labels).toEqual(LABELS);
    expect(labels).not.toEqual([...LABELS].reverse());
  });

  it("never offers an unclassified category", async () => {
    // The effective change type falls back to תחזוקה; `לא סווג` is not a
    // bucket a reader can act on and must never reach the legend.
    renderWithProviders(<ChangeTypeByTeamChart filters={FILTERS} />);

    const legend = await screen.findByRole("list");
    expect(within(legend).queryByText("לא סווג")).toBeNull();
    expect(within(legend).getByText("תחזוקה")).toBeInTheDocument();
  });
});

/** The browser reports an inline colour back as `rgb(r, g, b)`. */
function hexToRgb(hex: string): string {
  const value = hex.replace("#", "");
  const parts = [0, 2, 4].map((offset) => parseInt(value.slice(offset, offset + 2), 16));
  return `rgb(${parts.join(", ")})`;
}
