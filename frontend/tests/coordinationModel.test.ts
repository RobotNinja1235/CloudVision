import { describe, expect, it } from "vitest";

import {
  boardTitle,
  dayBoundaries,
  hebrewDayRange,
  intervalLabel,
  daysSummary,
  startOfWeek,
  stepCalendar,
  visibleRange,
} from "@/features/coordination/calendar";
import {
  allocateLanes,
  columnBoundaries,
  columnWeights,
  gridTemplate,
  hourTicks,
  layoutDay,
  segmentOn,
} from "@/features/coordination/layout";
import {
  DEFAULT_SELECTION,
  clickPreset,
  clickView,
  isViewSelected,
  parseSelection,
  sameSelection,
  selectDay,
  selectWeek,
  writeSelection,
  type TimeSelection,
  type WeekOffset,
} from "@/features/coordination/selection";
import { NEUTRAL_PALETTE, paletteFor } from "@/features/coordination/teamPalette";
import {
  dayOfWeek,
  formatZonedDate,
  parseZonedDate,
  startOfZonedDay,
} from "@/features/time-range/zonedTime";

const ZONE = "Asia/Jerusalem";
const at = (iso: string) => Date.parse(iso);

function presets(from: WeekOffset, to: WeekOffset): Extract<TimeSelection, { kind: "presets" }> {
  return { kind: "presets", fromWeek: from, toWeek: to };
}

function weeks(selection: TimeSelection): number[] {
  if (selection.kind !== "presets") return [];
  const out: number[] = [];
  for (let w = selection.fromWeek; w <= selection.toWeek; w += 1) out.push(w);
  return out;
}

describe("contiguous preset selection", () => {
  const cases: [string, TimeSelection, WeekOffset, number[]][] = [
    ["next then +2 extends", presets(1, 1), 2, [1, 2]],
    ["next,+2 then +3 extends", presets(1, 2), 3, [1, 2, 3]],
    ["+2,+3 then next extends backwards", presets(2, 3), 1, [1, 2, 3]],
    ["+2,+3 then current resets", presets(2, 3), 0, [0]],
    ["current,next then +3 resets - never fills the gap", presets(0, 1), 3, [3]],
    ["current then +2 resets", presets(0, 0), 2, [2]],
    ["a selected lower boundary shrinks", presets(1, 3), 1, [2, 3]],
    ["a selected upper boundary shrinks", presets(1, 3), 3, [1, 2]],
    ["a selected interior week resets to it", presets(1, 3), 2, [2]],
    ["the only selected week stays selected", presets(1, 1), 1, [1]],
    ["four adjacent weeks are valid", presets(0, 2), 3, [0, 1, 2, 3]],
  ];
  it.each(cases)("%s", (_name, before, click, after) => {
    expect(weeks(clickPreset(before, click))).toEqual(after);
  });

  it("a preset from calendar mode switches families to that one week", () => {
    const calendar: TimeSelection = { kind: "calendar", view: "month", anchorDate: "2026-09-01" };
    expect(clickPreset(calendar, 2)).toEqual(presets(2, 2));
  });

  it("the default is next week only", () => {
    expect(DEFAULT_SELECTION).toEqual(presets(1, 1));
  });
});

describe("calendar modes", () => {
  const TODAY = "2026-09-29"; // a Tuesday
  const at = (view: "day" | "week" | "month", anchorDate: string): TimeSelection => ({
    kind: "calendar",
    view,
    anchorDate,
  });

  it("היום / השבוע / החודש go to the current period, wherever the board was", () => {
    expect(clickView("day", TODAY)).toEqual(at("day", TODAY));
    expect(clickView("week", TODAY)).toEqual(at("week", TODAY));
    expect(clickView("month", TODAY)).toEqual(at("month", TODAY));
  });

  it("clicking the button that is already showing its period changes nothing", () => {
    expect(sameSelection(clickView("day", TODAY), at("day", TODAY))).toBe(true);
  });

  it("a button is lit only while the board shows its current period", () => {
    expect(isViewSelected(at("day", TODAY), "day", TODAY)).toBe(true);
    expect(isViewSelected(at("day", "2026-09-30"), "day", TODAY)).toBe(false);
    // Any date in this week is this week; next Sunday is not.
    expect(isViewSelected(at("week", "2026-10-03"), "week", TODAY)).toBe(true);
    expect(isViewSelected(at("week", "2026-10-04"), "week", TODAY)).toBe(false);
    expect(isViewSelected(at("month", "2026-09-01"), "month", TODAY)).toBe(true);
    expect(isViewSelected(at("month", "2026-10-29"), "month", TODAY)).toBe(false);
    // Never a button of the other view, and never while presets are showing.
    expect(isViewSelected(at("day", TODAY), "week", TODAY)).toBe(false);
    expect(isViewSelected(presets(0, 0), "week", TODAY)).toBe(false);
  });

  it("stepping away and back relights the button", () => {
    const away = stepCalendar(at("week", TODAY), 1);
    expect(isViewSelected(away, "week", TODAY)).toBe(false);
    expect(isViewSelected(stepCalendar(away, -1), "week", TODAY)).toBe(true);
  });

  it("a week header shows that week alone; a date header shows that day", () => {
    expect(selectWeek(0)).toEqual(presets(0, 0));
    expect(selectDay("2026-10-08")).toEqual(at("day", "2026-10-08"));
    expect(isViewSelected(selectDay("2026-10-08"), "day", TODAY)).toBe(false);
  });

  it("steps by a day, a week or a clamped month", () => {
    const at = (view: "day" | "week" | "month", date: string, dir: -1 | 1) =>
      stepCalendar({ kind: "calendar", view, anchorDate: date }, dir);
    expect(at("day", "2026-09-30", 1)).toMatchObject({ anchorDate: "2026-10-01" });
    expect(at("week", "2026-09-08", -1)).toMatchObject({ anchorDate: "2026-09-01" });
    expect(at("month", "2026-03-31", -1)).toMatchObject({ anchorDate: "2026-02-28" });
  });
});

describe("the address bar", () => {
  it("round-trips both families", () => {
    for (const selection of [
      presets(1, 3),
      { kind: "calendar", view: "week", anchorDate: "2026-09-08" } as const,
    ]) {
      const params = writeSelection(new URLSearchParams("activity=abc"), selection);
      expect(parseSelection(params)).toEqual({ selection, valid: true });
      expect(params.get("activity")).toBe("abc");
    }
  });

  it.each([
    "time=presets&from=3&to=1",
    "time=presets&from=0&to=4",
    "time=calendar&view=year&date=2026-09-01",
    "time=calendar&view=day&date=2026-02-30",
    "time=weird",
  ])("normalises %s to the default", (query) => {
    expect(parseSelection(new URLSearchParams(query))).toEqual({
      selection: DEFAULT_SELECTION,
      valid: false,
    });
  });
});

describe("visible dates", () => {
  const today = parseZonedDate("2026-09-29")!;

  it("weeks begin on Sunday", () => {
    expect(formatZonedDate(startOfWeek(today))).toBe("2026-09-27");
    // 7 September 2026 is a Monday - the generated reference had it as Sunday.
    expect(dayOfWeek(parseZonedDate("2026-09-07")!)).toBe(1);
  });

  it.each([
    [presets(0, 0), "2026-09-27", "2026-10-04"],
    [presets(1, 1), "2026-10-04", "2026-10-11"],
    [presets(2, 2), "2026-10-11", "2026-10-18"],
    [presets(3, 3), "2026-10-18", "2026-10-25"],
    [presets(1, 3), "2026-10-04", "2026-10-25"],
  ])("%o covers %s up to %s", (selection, start, endExclusive) => {
    const range = visibleRange(selection, today);
    expect([range.startDate, range.endDateExclusive]).toEqual([start, endExclusive]);
  });

  it.each([
    [presets(1, 1), 7],
    [presets(1, 2), 14],
    [presets(1, 3), 21],
    [presets(0, 3), 28],
  ])("%o shows exactly %i distinct dates", (selection, count) => {
    const dates = visibleRange(selection, today).dates.map(formatZonedDate);
    expect(new Set(dates).size).toBe(count);
  });

  it("a month grid is complete Sunday-to-Saturday rows of real dates", () => {
    const month = visibleRange(
      { kind: "calendar", view: "month", anchorDate: "2026-09-15" },
      today,
    );
    expect(month.startDate).toBe("2026-08-30");
    expect(month.endDateExclusive).toBe("2026-10-04");
    expect(month.weeks).toHaveLength(5);
    // A month needing six rows, and leap-year February.
    expect(
      visibleRange({ kind: "calendar", view: "month", anchorDate: "2026-08-01" }, today).weeks,
    ).toHaveLength(6);
    const february = visibleRange(
      { kind: "calendar", view: "month", anchorDate: "2028-02-10" },
      today,
    );
    expect(february.dates.map(formatZonedDate)).toContain("2028-02-29");
  });

  it("a local week across the October clock change is seven dates and 169 hours", () => {
    const range = visibleRange({ kind: "calendar", view: "week", anchorDate: "2026-10-25" }, today);
    const bounds = dayBoundaries(range.dates, ZONE);
    expect(bounds[bounds.length - 1]! - bounds[0]!).toBe(169 * 3_600_000);
  });
});

describe("titles", () => {
  const today = parseZonedDate("2026-09-03")!;

  it("a range title says only how many days the board shows", () => {
    const selection = presets(1, 3);
    const title = boardTitle(selection, visibleRange(selection, today));
    expect(title.title).toBe("Sep 6, 2026 – Sep 26, 2026");
    expect(title.subtitle).toBe("21 ימים");
    expect(daysSummary(visibleRange(presets(1, 1), today))).toBe("7 ימים");
    const week: TimeSelection = { kind: "calendar", view: "week", anchorDate: "2026-09-08" };
    expect(boardTitle(week, visibleRange(week, today)).subtitle).toBe("7 ימים");
  });

  it("the day and month titles are Hebrew", () => {
    const day: TimeSelection = { kind: "calendar", view: "day", anchorDate: "2026-09-08" };
    expect(boardTitle(day, visibleRange(day, today)).title).toBe("יום שלישי, 8 בספטמבר 2026");
    const month: TimeSelection = { kind: "calendar", view: "month", anchorDate: "2026-09-08" };
    expect(boardTitle(month, visibleRange(month, today)).title).toBe("ספטמבר 2026");
  });

  it("week group ranges read naturally across a month", () => {
    expect(hebrewDayRange(parseZonedDate("2026-09-06")!, parseZonedDate("2026-09-12")!)).toBe(
      "6 - 12 בספטמבר 2026",
    );
    expect(hebrewDayRange(parseZonedDate("2026-09-27")!, parseZonedDate("2026-10-03")!)).toBe(
      "27 בספטמבר - 3 באוקטובר 2026",
    );
  });

  it("card intervals use the application zone, and a midnight end stays on its day", () => {
    expect(intervalLabel(at("2026-09-08T04:00:00Z"), at("2026-09-08T16:00:00Z"), ZONE)).toBe(
      "07:00 - 19:00",
    );
    expect(intervalLabel(at("2026-09-08T05:00:00Z"), at("2026-09-13T15:00:00Z"), ZONE)).toBe(
      "8/9 08:00 - 13/9 18:00",
    );
    expect(intervalLabel(at("2026-09-08T17:00:00Z"), at("2026-09-08T21:00:00Z"), ZONE)).toBe(
      "20:00 - 24:00",
    );
    // The zone is an argument, never the browser's: another zone, another reading.
    expect(
      intervalLabel(at("2026-09-08T04:00:00Z"), at("2026-09-08T16:00:00Z"), "America/Los_Angeles"),
    ).toBe("7/9 21:00 - 8/9 09:00");
  });
});

describe("columns", () => {
  const week = visibleRange(presets(1, 1), parseZonedDate("2026-09-29")!).dates;

  it("Friday and Saturday are half a weekday", () => {
    expect(columnWeights(week)).toEqual([1, 1, 1, 1, 1, 0.5, 0.5]);
  });

  it("the earliest date is at the right edge and the widths follow the weights", () => {
    const edges = columnBoundaries(week, 600);
    expect(edges[0]!.right).toBe(600);
    expect(edges[6]!.left).toBeCloseTo(0);
    const width = (i: number) => edges[i]!.right - edges[i]!.left;
    expect(width(5)).toBeCloseTo(width(0) / 2);
    for (let i = 1; i < edges.length; i += 1)
      expect(edges[i]!.right).toBeCloseTo(edges[i - 1]!.left);
  });

  it("the grid template is the same weights, with the gutter last - physically left in RTL", () => {
    const template = gridTemplate(week, "9.5rem").split(" minmax").length;
    expect(template).toBe(7);
    expect(gridTemplate(week, "9.5rem").endsWith("9.5rem")).toBe(true);
  });
});

describe("segments and lanes", () => {
  const dates = visibleRange(presets(1, 1), parseZonedDate("2026-09-29")!).dates;
  const bounds = dayBoundaries(dates, ZONE); // Sun 4 Oct .. Sat 10 Oct

  it("a same-day activity paints one date", () => {
    expect(
      segmentOn(
        { key: "a", start: at("2026-10-05T04:00:00Z"), end: at("2026-10-05T16:00:00Z") },
        bounds,
      ),
    ).toEqual({
      key: "a",
      first: 1,
      last: 1,
      continuesBefore: false,
      continuesAfter: false,
    });
  });

  it("an activity started earlier is clipped, not dropped, and says it continues", () => {
    const segment = segmentOn(
      { key: "a", start: at("2026-09-30T04:00:00Z"), end: at("2026-10-06T10:00:00Z") },
      bounds,
    );
    expect(segment).toMatchObject({
      first: 0,
      last: 2,
      continuesBefore: true,
      continuesAfter: false,
    });
  });

  it("ending at local midnight does not paint the next date", () => {
    // 20:00 Monday to 00:00 Tuesday, local.
    const segment = segmentOn(
      { key: "a", start: at("2026-10-05T17:00:00Z"), end: at("2026-10-05T21:00:00Z") },
      bounds,
    );
    expect(segment).toMatchObject({ first: 1, last: 1 });
  });

  it("touching the window's edges from outside is not on the board", () => {
    expect(
      segmentOn({ key: "a", start: at("2026-10-02T00:00:00Z"), end: bounds[0]! }, bounds),
    ).toBeNull();
    expect(
      segmentOn({ key: "b", start: bounds[7]!, end: bounds[7]! + 3_600_000 }, bounds),
    ).toBeNull();
  });

  it("a multi-day activity crosses the weekend continuously", () => {
    const segment = segmentOn(
      { key: "a", start: at("2026-10-08T19:30:00Z"), end: at("2026-10-11T01:15:00Z") },
      bounds,
    );
    expect(segment).toMatchObject({ first: 4, last: 6, continuesAfter: true });
  });

  it("same-date activities of one team take separate lanes, deterministically", () => {
    const segments = [
      { key: "postgres", first: 2, last: 2 },
      { key: "mongo", first: 2, last: 2 },
      { key: "redis", first: 2, last: 2 },
      { key: "later", first: 4, last: 5 },
    ];
    const { lanes, count } = allocateLanes(segments);
    expect(count).toBe(3);
    expect(new Set(["postgres", "mongo", "redis"].map((key) => lanes.get(key))).size).toBe(3);
    expect(lanes.get("later")).toBe(0);
    expect(allocateLanes([...segments].reverse()).lanes).toEqual(lanes);
  });
});

describe("the day's time axis", () => {
  const dayStart = startOfZonedDay(parseZonedDate("2026-09-08")!, ZONE);
  const dayEnd = startOfZonedDay(parseZonedDate("2026-09-09")!, ZONE);
  const hour = (h: number) => dayStart + h * 3_600_000;

  it("places MongoDB 07-19 and PostgreSQL 10-16 at their true hours, side by side", () => {
    const blocks = layoutDay(
      [
        { key: "mongo", start: hour(7), end: hour(19) },
        { key: "postgres", start: hour(10), end: hour(16) },
      ],
      dayStart,
      dayEnd,
      960,
      24,
    );
    const mongo = blocks.find((b) => b.key === "mongo")!;
    const postgres = blocks.find((b) => b.key === "postgres")!;
    expect([mongo.top, mongo.height]).toEqual([280, 480]);
    expect([postgres.top, postgres.height]).toEqual([400, 240]);
    expect(mongo.columns).toBe(2);
    expect(mongo.column).not.toBe(postgres.column);
  });

  it("ten simultaneous activities get ten columns", () => {
    const blocks = layoutDay(
      Array.from({ length: 10 }, (_, i) => ({ key: `k${i}`, start: hour(9), end: hour(12) })),
      dayStart,
      dayEnd,
      960,
      24,
    );
    expect(new Set(blocks.map((b) => b.column)).size).toBe(10);
    expect(blocks.every((b) => b.columns === 10)).toBe(true);
  });

  it("a short event's readable box still claims its space", () => {
    const blocks = layoutDay(
      [
        { key: "tiny", start: hour(9), end: hour(9) + 5 * 60_000 },
        { key: "next", start: hour(9) + 10 * 60_000, end: hour(10) },
      ],
      dayStart,
      dayEnd,
      960,
      30,
    );
    // Their hours do not overlap, but the painted boxes would.
    expect(blocks[0]!.column).not.toBe(blocks[1]!.column);
  });

  it("disjoint activities reuse the full width", () => {
    const blocks = layoutDay(
      [
        { key: "a", start: hour(8), end: hour(9) },
        { key: "b", start: hour(9), end: hour(10) },
      ],
      dayStart,
      dayEnd,
      960,
      20,
    );
    expect(blocks.map((b) => b.columns)).toEqual([1, 1]);
  });

  it("a 25-hour day has 25 hour ticks", () => {
    const start = startOfZonedDay(parseZonedDate("2026-10-25")!, ZONE);
    const end = startOfZonedDay(parseZonedDate("2026-10-26")!, ZONE);
    expect(hourTicks(start, end)).toHaveLength(25);
  });
});

describe("team colours", () => {
  it("one team is one colour, whatever else is on the board", () => {
    expect(paletteFor("Databases")).toBe(paletteFor("  databases "));
    expect(paletteFor("Databases").key).toBe("green");
    expect(paletteFor("Software")).toBe(paletteFor("Software"));
  });

  it("an activity with no team is neutral, not somebody else's colour", () => {
    expect(paletteFor(null)).toBe(NEUTRAL_PALETTE);
    expect(paletteFor("   ")).toBe(NEUTRAL_PALETTE);
  });
});
