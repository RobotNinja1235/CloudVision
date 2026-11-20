/**
 * The table of records on the AI page, held to what the owner asked of it (2026-10-27).
 *
 * - **Every column is centred, its heading too, except the name** - which reads from its start.
 * - **A record is one line high.** A text that does not fit is cut with dots, and its full text is
 *   its tooltip; nothing wraps.
 * - **Every value is bold**, not only the name.
 * - **The cells say what the Activities page says.** An activity's status is its word, in the
 *   Activities page's own chip, and its start in fact is the activity's own - empty for one that
 *   has not started - never a raw `-3` and never a start it does not have.
 * - **The columns are the server's.** The listing carries them; this page keeps a copy for one that
 *   arrives without, held equal to the server's by the same file the server's test reads.
 *
 * jsdom paints nothing and loads no sheet, so what the *stylesheet* says is read from the sheet.
 */

import { render, screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { RecordResultsTable } from "@/features/ai/RecordResultsTable";
import { DEFAULT_COLUMNS, listedColumns } from "@/features/ai/recordResults";
import type { AssistantSource, RecordColumn } from "@/types/assistant";

import { declarations, parseCss, readSheet, splitSelectors } from "./cssSupport";

const HERE = dirname(fileURLToPath(import.meta.url));

function listing(table: string, rows: Record<string, unknown>[], extra = {}): AssistantSource {
  return {
    evidence_id: "Q1",
    evidence_type: "structured",
    operation: "list_records",
    source_table: table,
    contributing_count: rows.length,
    value: rows,
    ...extra,
  };
}

function draw(source: AssistantSource) {
  return render(
    <RecordResultsTable source={source} timezone="Asia/Jerusalem" serviceNowBaseUrl={null} />,
  );
}

const headings = () =>
  screen.getAllByRole("columnheader").map((heading) => heading.textContent?.trim());

describe("the columns of a table", () => {
  it("are the ones the listing carries, in its order", () => {
    const columns: RecordColumn[] = [
      { key: "name", label: "שם", kind: "name", field: "short_description" },
      { key: "status", label: "סטטוס", kind: "status", field: "state_label" },
      { key: "team", label: "צוות", kind: "text", field: "team" },
    ];
    draw(
      listing(
        "incident",
        [{ number: "INC1", short_description: "DNS", state_label: "חדש", team: "Data" }],
        { columns },
      ),
    );

    expect(headings()).toEqual(["שם", "סטטוס", "צוות"]);
  });

  it("fall back to the table's own when the listing carries none", () => {
    draw(listing("incident", [{ number: "INC1" }]));

    // The order and the words of the Cloud Statistics lists.
    expect(headings()).toEqual(["מספר", "שם", "סטטוס", "צוות", "שירות", "פרויקט", "נפתח בתאריך"]);
  });

  it("leave out a column of a kind this page does not know, rather than draw it as something else", () => {
    const columns = [
      { key: "number", label: "מספר", kind: "number", field: "number" },
      { key: "odd", label: "משהו", kind: "hologram", field: "odd" },
    ] as unknown as RecordColumn[];

    expect(listedColumns(listing("incident", [{ number: "INC1" }], { columns }))).toEqual([
      columns[0],
    ]);
  });

  it("fall back too when none of what was sent can be drawn", () => {
    const columns = [{ key: "x", label: "x", kind: "hologram", field: "x" }] as never;

    expect(listedColumns(listing("problem", [{ number: "P" }], { columns }))).toEqual(
      DEFAULT_COLUMNS.problem,
    );
  });

  it("are the same as the server's, which holds itself to the same file", () => {
    const shared = JSON.parse(
      readFileSync(
        join(HERE, "..", "..", "backend", "tests", "fixtures", "record_table_columns.json"),
        "utf8",
      ),
    ) as Record<string, RecordColumn[]>;

    expect(DEFAULT_COLUMNS).toEqual(shared);
  });

  it("have the project for a ticket and a request, and not for an activity or a problem", () => {
    for (const [table, project] of [
      ["incident", true],
      ["sc_req_item", true],
      ["problem", false],
      ["change_request", false],
    ] as const) {
      const { unmount } = draw(listing(table, [{ number: "X1" }]));
      expect(headings().includes("פרויקט"), table).toBe(project);
      unmount();
    }
  });
});

describe("a cell", () => {
  it("shows the project of a request, and says nothing but a dash where it has no service", () => {
    draw(
      listing("sc_req_item", [
        {
          number: "RITM1",
          short_description: "Increase Your Budget",
          state: 6,
          state_label: "ממתינה לפונה",
          service: null,
          team: "CV-DEMO Compute",
          project: "CV-DEMO Project Finance",
          opened_at: "2026-10-17T09:07:42+00:00",
        },
      ]),
    );

    const row = screen.getAllByRole("row")[1] as HTMLElement;
    const cell = (column: string) => row.querySelector(`[data-column="${column}"]`) as HTMLElement;
    expect(cell("project")).toHaveTextContent("CV-DEMO Project Finance");
    expect(cell("service")).toHaveTextContent("—");
    expect(cell("team")).toHaveTextContent("CV-DEMO Compute");
  });

  it("keeps the full text of a text as its tooltip, on one line", () => {
    const long = "שם ארוך מאוד של פרויקט ".repeat(8).trim();
    draw(listing("incident", [{ number: "INC1", short_description: long, project: long }]));

    const row = screen.getAllByRole("row")[1] as HTMLElement;
    for (const column of ["name", "project"]) {
      const clip = row.querySelector(
        `[data-column="${column}"] .assistant-record-results__clip`,
      ) as HTMLElement;
      expect(clip, column).not.toBeNull();
      expect(clip).toHaveAttribute("title", long);
    }
  });

  it("writes a text the way its script reads, so an English name loses its end and never its start", () => {
    draw(
      listing("incident", [
        { number: "INC1", short_description: "CV-REHEARSAL delta fixture", team: "Storage" },
        { number: "INC2", short_description: "בעיית DNS", team: "צוות נתונים" },
      ]),
    );

    const names = [
      ...document.querySelectorAll('td[data-column="name"] .assistant-record-results__clip'),
    ];
    expect(names.map((name) => name.getAttribute("dir"))).toEqual(["ltr", "rtl"]);
  });

  it("is a dash, quietly, when it has no value", () => {
    draw(listing("problem", [{ number: "PRB1" }]));

    const row = screen.getAllByRole("row")[1] as HTMLElement;
    for (const column of ["service", "team"]) {
      const none = row.querySelector(`[data-column="${column}"] .assistant-record-results__none`);
      expect(none, column).toHaveTextContent("—");
    }
  });
});

describe("the status of an activity", () => {
  const rows = [
    { number: "C1", state: -3, state_label: "ממתין לביצוע" },
    { number: "C2", state: -1, state_label: "בביצוע" },
    { number: "C3", state: 3, state_label: "הסתיים" },
    { number: "C4", state: -2, state_label: "ממתין לאישור" },
    { number: "C5", state: 4, state_label: "בוטל" },
    { number: "C6", state: -5, state_label: "נפתח" },
  ];

  it("is its word, in the chip the Activities page draws, coloured by its state", () => {
    draw(listing("change_request", rows));

    const chip = (word: string) => screen.getByText(word);
    expect(chip("ממתין לביצוע")).toHaveClass("coord-state", "coord-state--scheduled");
    expect(chip("בביצוע")).toHaveClass("coord-state", "coord-state--active");
    expect(chip("הסתיים")).toHaveClass("coord-state", "coord-state--done");
    expect(chip("ממתין לאישור")).toHaveClass("coord-state", "coord-state--waiting");
    expect(chip("נפתח")).toHaveClass("coord-state", "coord-state--open");
    expect(chip("בוטל")).toHaveClass("coord-state", "coord-state--cancelled");
  });

  it("is never a bare number when the row carries its word", () => {
    draw(listing("change_request", rows));

    for (const number of ["-3", "-1", "3", "-2", "4", "-5"]) {
      expect(screen.queryByText(number)).not.toBeInTheDocument();
    }
  });

  it("is the number it is, read left to right, when the state has no word", () => {
    draw(listing("sc_req_item", [{ number: "RITM1", state: -5 }]));

    const chip = screen.getByText("-5");
    expect(chip).toHaveAttribute("dir", "ltr");
    expect(chip).toHaveClass("assistant-record-results__status--raw");
  });

  it("wears the dashboards' pill for a ticket, a problem and a request, not the activity chip", () => {
    draw(listing("incident", [{ number: "I1", state: 1, state_label: "חדש", state_key: "new" }]));

    expect(screen.getByText("חדש")).not.toHaveClass("coord-state");
    expect(screen.getByText("חדש")).toHaveClass("ops-pill", "ops-pill--status");
  });
});

describe("the start in fact of an activity", () => {
  const waiting = {
    number: "C1",
    state: -3,
    state_label: "ממתין לביצוע",
    planned_start: "2026-10-25T04:00:00+00:00",
    // What ChangeForge copies in from the plan: the row holds it, and the page does not draw it.
    actual_start: "2026-10-25T04:00:00+00:00",
  };
  const finished = {
    number: "C2",
    state: 3,
    state_label: "הסתיים",
    planned_start: "2026-10-07T07:00:00+00:00",
    actual_start: "2026-10-07T07:05:00+00:00",
  };
  const actual = (row: HTMLElement) =>
    row.querySelector('[data-column="actual_start"]') as HTMLElement;

  it("is drawn for an activity that has started and is a dash for one that has not", () => {
    draw(listing("change_request", [waiting, finished]));

    const [first, second] = screen.getAllByRole("row").slice(1) as HTMLElement[];
    expect(actual(first as HTMLElement)).toHaveTextContent("—");
    expect(actual(first as HTMLElement).querySelector("time")).toBeNull();
    expect(actual(second as HTMLElement).querySelector("time")).toHaveAttribute(
      "datetime",
      "2026-10-07T07:05:00.000Z",
    );
    // The plan is there for both.
    for (const row of [first, second]) {
      expect(
        (row as HTMLElement).querySelector('[data-column="planned_start"] time'),
      ).not.toBeNull();
    }
  });

  it("is drawn by the rule the server sent, whatever the rule is", () => {
    const columns: RecordColumn[] = [
      { key: "number", label: "מספר", kind: "number", field: "number" },
      {
        key: "actual_start",
        label: "התחלה בפועל",
        kind: "moment",
        field: "actual_start",
        visible_when: { field: "state", in: [4] },
      },
    ];
    draw(listing("change_request", [waiting, { ...finished, state: 4 }], { columns }));

    const [first, second] = screen.getAllByRole("row").slice(1) as HTMLElement[];
    expect(actual(first as HTMLElement).querySelector("time")).toBeNull();
    expect(actual(second as HTMLElement).querySelector("time")).not.toBeNull();
  });

  it("reads a state that arrives as text the same as a number", () => {
    draw(listing("change_request", [{ ...finished, state: "3" }]));

    expect(
      actual(screen.getAllByRole("row")[1] as HTMLElement).querySelector("time"),
    ).not.toBeNull();
  });

  it("falls back to the table's columns when the rule the server sent is not one", () => {
    const columns = [
      {
        key: "actual_start",
        label: "x",
        kind: "moment",
        field: "actual_start",
        visible_when: "always",
      },
    ] as unknown as RecordColumn[];

    expect(listedColumns(listing("change_request", [waiting], { columns }))).toEqual(
      DEFAULT_COLUMNS.change_request,
    );
  });
});

describe("a row", () => {
  it("knows its place on the page, so a page of ten comes in one after another", () => {
    draw(
      listing(
        "problem",
        Array.from({ length: 12 }, (_, index) => ({ number: `P${index}`, sys_id: `${index}` })),
      ),
    );

    const rows = screen.getAllByRole("row").slice(1) as HTMLElement[];
    // A page is ten: the place is capped at nine, so no row waits longer than the ninth.
    expect(rows.slice(0, 10).map((row) => row.style.getPropertyValue("--row"))).toEqual([
      "0",
      "1",
      "2",
      "3",
      "4",
      "5",
      "6",
      "7",
      "8",
      "9",
    ]);
  });

  it("is one table of one set of cells per column", () => {
    draw(listing("incident", [{ number: "I1" }, { number: "I2" }]));

    const table = screen.getByRole("table");
    for (const row of within(table).getAllByRole("row")) {
      const cells = within(row).queryAllByRole("cell");
      if (cells.length > 0) expect(cells).toHaveLength(7);
    }
  });
});

/** The declarations of the first rule whose selector list contains `selector`, merged. */
function rule(selector: string): Map<string, string> {
  const found = new Map<string, string>();
  for (const sheetRule of parseCss(readSheet("global.css"))) {
    if (splitSelectors(sheetRule.selector).includes(selector)) {
      for (const [property, value] of declarations(sheetRule.body)) found.set(property, value);
    }
  }
  return found;
}

describe("what the stylesheet says of the table", () => {
  const TABLE = ".assistant-record-results__table";

  it("centres every column, its heading included", () => {
    expect(rule(`${TABLE} th`).get("text-align")).toBe("center");
    expect(rule(`${TABLE} td`).get("text-align")).toBe("center");
  });

  it("lets the name read from its start, and only the name", () => {
    expect(rule(`${TABLE} td.assistant-record-results__name`).get("text-align")).toBe("start");
    expect(rule(`${TABLE} th.assistant-record-results__name`).get("text-align")).toBe("start");
  });

  it("keeps an English name against the same edge as the Hebrew ones", () => {
    expect(
      rule('.assistant-record-results__name .assistant-record-results__clip[dir="ltr"]').get(
        "text-align",
      ),
    ).toBe("right");
  });

  it("lets a text take two lines, with dots after them, and never scrolls (2026-11-09)", () => {
    expect(rule(TABLE).get("table-layout")).toBe("fixed");
    const cell = rule(`${TABLE} td`);
    expect(cell.get("white-space")).toBe("nowrap");
    expect(cell.get("overflow")).toBe("hidden");
    expect(cell.get("text-overflow")).toBe("ellipsis");
    const clip = rule(".assistant-record-results__clip");
    expect(clip.get("white-space")).toBe("normal");
    expect(clip.get("text-overflow")).toBe("ellipsis");
    expect(clip.get("line-clamp")).toBe("2");
    expect(rule(".assistant-record-results__scroll").get("overflow")).toBe("clip");
  });

  it("makes every value bold, and no heavier than the font that has Hebrew allows", () => {
    // Weight 800 or 900 picks Segoe UI Black, which has no Hebrew: the heaviest is 700.
    expect(rule(`${TABLE} td`).get("font-weight")).toBe("700");
    expect(rule(`${TABLE} th`).get("font-weight")).toBe("700");
  });

  it("leaves no rule for the columns it no longer has", () => {
    const sheet = readSheet("global.css");
    for (const gone of ["__label", "__status-column", "__date"]) {
      expect(sheet).not.toContain(`.assistant-record-results${gone}`);
    }
  });
});
