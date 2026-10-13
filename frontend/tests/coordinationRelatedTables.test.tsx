/**
 * The record's related tables: how each column is set from what it holds, and how the
 * rollback total sits inside the rollback steps' card.
 *
 * Both are about what the meeting can read: a risk written one letter to a line, or a header
 * cut off by the edge of the card, is information that is on the page and cannot be read.
 */

import { render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { RelatedPanel } from "@/features/coordination/RelatedPanel";
import { columnShape, groupSections } from "@/features/coordination/relatedRows";
import type { RecordSection } from "@/types/coordination";

const cell = (name: string, kind: string, display: string) => ({
  name,
  label: name,
  kind,
  value: display,
  display,
});

function section(
  key: string,
  overrides: Partial<RecordSection> = {},
  rows: RecordSection["rows"] = [],
  columns: RecordSection["columns"] = [],
): RecordSection {
  return {
    key,
    table: `u_${key}`,
    label: `label ${key}`,
    technical_label: key,
    layout: "full",
    state: "loaded",
    reason: null,
    columns,
    rows,
    total: rows.length,
    has_more: false,
    ...overrides,
  };
}

describe("how a column is set, from what it holds", () => {
  it("reads a column of short numbers as figures", () => {
    expect(columnShape(["1", "2", "10"])).toBe("number");
    expect(columnShape(["4", "2,5", "-1"])).toBe("number");
  });

  it("reads a word or two as a label that stays on one line", () => {
    expect(columnShape(["ממתין לביצוע", "ממתין לביצוע"])).toBe("short");
    expect(columnShape(["5 דק׳", "15 דק׳"])).toBe("short");
    expect(columnShape(["0000000000"])).toBe("short");
  });

  it("reads a sentence as text, however many of the other values are short", () => {
    expect(columnShape(["ok", "יש לוודא שהשירות חזר לפעול ולבדוק את הקישוריות"])).toBe("text");
  });

  it("counts characters, not the bytes Hebrew takes", () => {
    expect(columnShape(["א".repeat(16)])).toBe("short");
    expect(columnShape(["א".repeat(17)])).toBe("text");
  });

  it("is short for a column with nothing in it, so an empty column takes no room", () => {
    expect(columnShape([null, "", "  "])).toBe("short");
    expect(columnShape([])).toBe("short");
  });

  it("ignores the blanks beside the values", () => {
    expect(columnShape(["3", null, "4"])).toBe("number");
  });

  it("does not take a long figure for a figure: an identifier is a label", () => {
    expect(columnShape(["1234567"])).toBe("short");
  });
});

describe("which sections share a card", () => {
  const steps = section("rollback");
  const total = section("rollback_total", { layout: "attached" });
  const risk = section("risk");

  it("draws an attached section inside the one before it", () => {
    expect(groupSections([section("execution"), steps, total, risk])).toEqual([
      { main: section("execution"), attached: [] },
      { main: steps, attached: [total] },
      { main: risk, attached: [] },
    ]);
  });

  it("gives an attached section with nothing before it a card of its own", () => {
    expect(groupSections([total, risk])).toEqual([
      { main: total, attached: [] },
      { main: risk, attached: [] },
    ]);
  });

  it("keeps every section, in the order it came", () => {
    const all = [section("a"), section("b", { layout: "attached" }), section("c")];
    const grouped = groupSections(all);

    expect(grouped.flatMap((group) => [group.main, ...group.attached]).map((s) => s.key)).toEqual([
      "a",
      "b",
      "c",
    ]);
  });
});

describe("the rollback steps and their total", () => {
  const columns = [
    { name: "u_order", label: 'מס"ד', kind: "number" },
    { name: "u_action_perform", label: "פעולה לביצוע", kind: "text" },
  ];
  const steps = section(
    "rollback",
    { label: "שלבי חזרה לאחור", technical_label: "Roll Backs" },
    [
      {
        sys_id: "r1",
        cells: [
          cell("u_order", "number", "1"),
          cell("u_action_perform", "text", "עצירת הפעולות ובדיקת הקישוריות לשירות"),
        ],
      },
    ],
    columns,
  );
  const total = section(
    "rollback_total",
    { label: 'סה"כ זמן חזרה לאחור', layout: "attached", technical_label: "total roll backs" },
    [{ sys_id: "t1", cells: [cell("u_duration_roll_back", "duration", "25 דק׳")] }],
    [{ name: "u_duration_roll_back", label: 'סה"כ זמן חזרה לאחור', kind: "duration" }],
  );

  function renderPanel(attached: RecordSection[], showNames = false) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <RelatedPanel
          sysId={"a".repeat(32)}
          section={steps}
          attached={attached}
          timeZone="Asia/Jerusalem"
          showNames={showNames}
          onRetry={() => {}}
        />
      </QueryClientProvider>,
    );
  }

  it("draws the total in the same card as the steps, under a divider", () => {
    renderPanel([total]);

    const card = screen.getByRole("region", { name: /^שלבי חזרה לאחור/ });
    const attached = within(card).getByRole("region", { name: 'סה"כ זמן חזרה לאחור' });
    expect(within(card).getByRole("separator")).toBeInTheDocument();
    // The divider sits between the two tables, not before them or after them.
    const tables = within(card).getAllByRole("table");
    expect(tables).toHaveLength(2);
    const [first, second] = tables as [HTMLElement, HTMLElement];
    const divider = card.querySelector(".coord-related__divider") as HTMLElement;
    expect(first.compareDocumentPosition(divider) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(divider.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(attached).toContainElement(second);
    expect(within(attached).getByText("25 דק׳")).toBeInTheDocument();
  });

  it("is one card: the total is not a second one", () => {
    const { container } = renderPanel([total]);

    expect(container.querySelectorAll(".coord-related")).toHaveLength(1);
  });

  it("draws nothing extra when there is no total to attach", () => {
    renderPanel([]);

    expect(screen.queryByRole("separator")).not.toBeInTheDocument();
    expect(screen.getAllByRole("table")).toHaveLength(1);
  });

  it("says plainly that the total could not be read, under the steps that could", () => {
    renderPanel([{ ...total, state: "forbidden", rows: [], columns: [] }]);

    const card = screen.getByRole("region", { name: /^שלבי חזרה לאחור/ });
    expect(within(card).getAllByRole("table")).toHaveLength(1);
    expect(within(card).getByText("אין הרשאה להצגת המידע")).toBeInTheDocument();
  });

  it("collapses the total with the steps", () => {
    renderPanel([total]);
    const body = document.querySelector(".coord-related__body") as HTMLElement;

    expect(body).toContainElement(screen.getByRole("separator"));
    expect(body).toContainElement(screen.getByRole("region", { name: 'סה"כ זמן חזרה לאחור' }));
  });

  it("sets each column by what it holds", () => {
    const { container } = renderPanel([total]);

    const headers = [...container.querySelectorAll("thead")][0]!.querySelectorAll("th");
    expect(headers[0]).toHaveClass("coord-related__col--number");
    expect(headers[1]).toHaveClass("coord-related__col--text");
    const cells = [...container.querySelectorAll("tbody")][0]!.querySelectorAll("td");
    expect(cells[0]).toHaveClass("coord-related__col--number");
    expect(cells[1]).toHaveClass("coord-related__col--text");
  });

  it("lets a header break after a star, so it is never what pushes a column off the card", () => {
    const risk = section(
      "risk",
      { label: "ניהול סיכונים" },
      [{ sys_id: "k1", cells: [cell("u_level_risk", "text", "8")] }],
      [{ name: "u_level_risk", label: "רמת הסיכון (חומרה*סבירות)", kind: "text" }],
    );
    const client = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={client}>
        <RelatedPanel
          sysId={"a".repeat(32)}
          section={risk}
          timeZone="Asia/Jerusalem"
          showNames={false}
          onRetry={() => {}}
        />
      </QueryClientProvider>,
    );

    const header = container.querySelector("th") as HTMLElement;
    expect(header.querySelector("wbr")).not.toBeNull();
    expect(header.textContent).toBe("רמת הסיכון (חומרה*סבירות)");
  });
});
