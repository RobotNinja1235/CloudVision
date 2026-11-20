import { cleanup, screen, within } from "@testing-library/react";
import type { UseQueryResult } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { RecordsDialog, type RecordColumn } from "@/features/dashboards/RecordsDialog";
import type { StatusRecord, StatusRecordsResponse } from "@/types/dashboards";

import { renderWithProviders } from "./testUtils";

/**
 * The record lists' columns, in the order the owner named them (2026-10-20), the status in its
 * colour and a delay in red. (The exceptions section of a finished activity is in
 * `ExceptionsSection.test.tsx`.)
 */

function record(overrides: Partial<StatusRecord> = {}): StatusRecord {
  return {
    team_id: "t1",
    team_name: "Identity",
    mapping_status: "mapped",
    sys_id: "r1",
    number: "REC0000001",
    short_description: "A very long name ".repeat(12),
    impact: null,
    impact_label: null,
    date: "2026-10-04T10:00:00Z",
    service: "Kafka",
    project: "Polaris",
    project_id: "p1",
    ...overrides,
  };
}

function list(records: StatusRecord[], date_kind: StatusRecordsResponse["date_kind"] = "opened") {
  const data = {
    status_key: "x",
    status_label: "x",
    total: records.length,
    offset: 0,
    limit: 10,
    date_kind,
    records,
    status: "available",
  } as unknown as StatusRecordsResponse;
  return {
    data,
    isPending: false,
    isError: false,
    isFetching: false,
    refetch: vi.fn(),
  } as unknown as UseQueryResult<StatusRecordsResponse>;
}

function show(
  records: StatusRecord[],
  columns?: readonly RecordColumn[],
  extra: Partial<React.ComponentProps<typeof RecordsDialog>> = {},
) {
  return renderWithProviders(
    <RecordsDialog
      title="x"
      query={list(records)}
      offset={0}
      onOffset={vi.fn()}
      onClose={vi.fn()}
      recordUrl={() => null}
      timezone="Asia/Jerusalem"
      columns={columns}
      {...extra}
    />,
  );
}

const headers = () =>
  screen.getAllByRole("columnheader").map((header) => header.textContent?.trim());

describe("the planned dates every list of activities has", () => {
  const activity = { timeZone: "Asia/Jerusalem", baseUrl: null };

  it("are added before the date of a list that names none, and say when they are", () => {
    show(
      [record({ planned_start: "2026-10-04T10:00:00Z", planned_end: "2026-10-04T12:00:00Z" })],
      ["number", "name", "team", "date"],
      { nameHeader: "שם הפעילות", activity },
    );

    expect(headers()).toEqual([
      "מספר",
      "שם הפעילות",
      "סטטוס",
      "צוות",
      "תאריך התחלה",
      "תאריך סיום",
      "נפתח בתאריך",
    ]);
  });

  it("replace the date of a list that is ordered by its planned start", () => {
    renderWithProviders(
      <RecordsDialog
        title="x"
        query={list([record()], "planned_start")}
        offset={0}
        onOffset={vi.fn()}
        onClose={vi.fn()}
        recordUrl={() => null}
        timezone="Asia/Jerusalem"
        columns={["number", "name", "team", "date"]}
        activity={activity}
      />,
    );

    expect(headers()).toEqual(["מספר", "שם", "סטטוס", "צוות", "תאריך התחלה", "תאריך סיום"]);
  });

  it("are not doubled on a list that has them, and not added to a list that is not of activities", () => {
    show([record()], ["number", "name", "planned_start", "planned_end"], { activity });
    expect(headers().filter((header) => header === "תאריך התחלה")).toHaveLength(1);
    cleanup();

    show([record()], ["number", "name", "team", "date"]);
    expect(headers()).not.toContain("תאריך התחלה");
  });
});

describe("the status every list has", () => {
  it("is added right after the name to a list that names none", () => {
    show([record({ state_key: "new", state_label: "חדש" })], ["number", "name", "team", "date"]);

    expect(headers()).toEqual(["מספר", "שם", "סטטוס", "צוות", "נפתח בתאריך"]);
    expect(screen.getByText("חדש")).toHaveAttribute("data-status", "new");
  });

  it("is added after the number on a list with no name column", () => {
    show([record({ state_key: "new", state_label: "חדש" })], ["number", "team", "date"]);

    expect(headers()).toEqual(["מספר", "סטטוס", "צוות", "נפתח בתאריך"]);
  });

  it("is the activity's own status, in its colours, on an activity list", () => {
    show([record({ state_value: 3, state_label: "הסתיים" })], ["number", "name", "team"], {
      nameHeader: "שם הפעילות",
      activity: { timeZone: "Asia/Jerusalem", baseUrl: null },
    });

    expect(headers()).toEqual(["מספר", "שם הפעילות", "סטטוס", "צוות", "תאריך התחלה", "תאריך סיום"]);
    expect(screen.getByText("הסתיים")).toHaveClass("coord-state--done");
  });

  it("is not doubled on a list that already has it", () => {
    show([record({ state_key: "new", state_label: "חדש" })], ["number", "status", "name"]);

    expect(headers().filter((header) => header === "סטטוס")).toHaveLength(1);
  });

  it("says a dash when the server sent no status, and keeps the column", () => {
    show([record()], ["number", "name", "team"]);

    expect(headers()).toEqual(["מספר", "שם", "סטטוס", "צוות"]);
    expect(within(screen.getByRole("table")).getAllByText("—").length).toBeGreaterThan(0);
  });
});

describe("the columns a list names", () => {
  it("draws them in the order given, with the status before the team", () => {
    show(
      [record({ state_key: "in_progress", state_label: "בטיפול" })],
      ["number", "name", "status", "team", "date"],
    );

    expect(headers()).toEqual(["מספר", "שם", "סטטוס", "צוות", "נפתח בתאריך"]);
    expect(screen.getByText("בטיפול")).toHaveAttribute("data-status", "in_progress");
  });

  it("gives an activity list its status, service and planned start and end", () => {
    show(
      [
        record({
          state_value: 3,
          state_label: "הסתיים",
          planned_start: "2026-10-04T10:00:00Z",
          planned_end: "2026-10-04T12:00:00Z",
        }),
      ],
      ["number", "name", "activity_status", "team", "service", "planned_start", "planned_end"],
      { nameHeader: "שם הפעילות", activity: { timeZone: "Asia/Jerusalem", baseUrl: null } },
    );

    expect(headers()).toEqual([
      "מספר",
      "שם הפעילות",
      "סטטוס",
      "צוות",
      "שירות",
      "תאריך התחלה",
      "תאריך סיום",
    ]);
    // The status wears the tone of its value, as the Activities pages draw it.
    expect(screen.getByText("הסתיים")).toHaveClass("coord-state--done");
    expect(screen.queryByText(/מתוכנן/)).not.toBeInTheDocument();
  });

  it("keeps the usual columns for a list that names none", () => {
    show([record()], undefined, { showImpact: true });

    expect(headers()).toEqual(["מספר", "שם", "סטטוס", "צוות", "Impact", "נפתח בתאריך"]);
  });

  it("is one line to a row: fixed columns, the name clipped and its full text its tooltip", () => {
    show([record()], ["number", "name", "team", "date"]);

    const table = screen.getByRole("table");
    expect(table.querySelectorAll("col")).toHaveLength(5);
    const name = within(table).getByTitle(/A very long name/);
    expect(name.querySelector(".ops-clip")).not.toBeNull();
  });

  it("draws an activity's delay and overrun in the red of the Activities tables", () => {
    show(
      [record({ quantity: 7200, unit: "seconds" })],
      ["number", "name", "team", "measure", "date"],
      {
        measureHeader: "איחור",
        activity: { timeZone: "Asia/Jerusalem", baseUrl: null },
      },
    );

    const flagged = document.querySelector(".top-table__flag.top-table__flag-chip");
    expect(flagged).not.toBeNull();
    expect(flagged).toHaveTextContent(/ש/);
  });

  it("does not paint a ticket's duration red", () => {
    show([record({ duration_seconds: 7200 })], ["number", "name", "team", "measure", "date"], {
      measureHeader: "זמן",
    });

    expect(document.querySelector(".top-table__flag")).toBeNull();
  });

  it("is one dialog, of one size, whether it has few columns or many", () => {
    show([record()], ["number", "name", "team", "date"]);
    const few = screen.getByRole("dialog").className;
    cleanup();

    show([record()], ["number", "name", "status", "team", "service", "project", "impact", "date"]);

    // No variant class: the width and the height are the same CSS for every list (dashboards.css).
    expect(screen.getByRole("dialog").className).toBe(few);
    expect(few).toBe("modal-dialog ops-records");
  });

  it("names every column's width in the stylesheet, not on the column", () => {
    show([record()], ["number", "name", "status", "team", "impact", "date"]);

    const columns = [...screen.getByRole("table").querySelectorAll("col")];
    expect(columns.map((column) => column.getAttribute("data-column"))).toEqual([
      "number",
      "name",
      "status",
      "team",
      "impact",
      "date",
    ]);
    expect(columns.every((column) => !column.hasAttribute("style"))).toBe(true);
  });

  it("keeps the line above the table and the room of the arrows in a list of one page", () => {
    show([record()], ["number", "name", "team", "date"]);

    // Nothing to say - and nothing missing: the table starts where it does in a list of many pages.
    expect(document.querySelector(".ops-records__summary")).toBeEmptyDOMElement();
    expect(document.querySelector(".ops-records__spacer")).not.toBeNull();
    expect(screen.queryByRole("navigation", { name: "דפדוף ברשומות" })).toBeNull();
  });
});
