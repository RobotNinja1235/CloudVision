/**
 * Stepping through the records of a list with the arrows of the opened record.
 *
 * A record opened from a list of more than one has two arrows at the sides of its dialog and a
 * "3 / 17": the right one goes to the previous record of the list, the left one to the next, as a
 * reader of Hebrew turns pages - and the keyboard does the same. The way back to the list is still
 * there and still one press: stepping *replaces* the open record, it does not stack up the history.
 * A list that shows a page of what it holds is stepped across its boundary, so the reader never
 * sees one. While stepping, nothing about the dialog moves.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { cloneElement, type ReactElement } from "react";
import { useLocation, useNavigationType } from "react-router-dom";
import type * as Recharts from "recharts";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { RecordResultsTable } from "@/features/ai/RecordResultsTable";
import { RankingTable } from "@/features/dashboards/RankingTable";
import { RecordStepArrows } from "@/features/dashboards/RecordStepArrows";
import {
  setRecordPaging,
  useRecordStepper,
  useRegisterRecordSequence,
  type RecordSequence,
} from "@/features/dashboards/recordSequence";
import { useOpenRecord } from "@/features/dashboards/useOpenRecord";
import type { AssistantSource } from "@/types/assistant";

import {
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  duration,
  falseUrgent,
  statusRecords,
  stubApi,
  team,
} from "./dashboardKit";
import { jsonResponse, renderWithProviders } from "./testUtils";

vi.mock("recharts", async (original) => {
  const library = await original<typeof Recharts>();
  return {
    ...library,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children, { width: 640, height: 320 } as object),
  };
});

vi.mock("@/features/analytics/motion", () => ({
  CHART_ANIMATION_MS: 0,
  chartMotion: () => ({
    isAnimationActive: false,
    animationDuration: 0,
    animationEasing: "ease-out",
  }),
}));

afterEach(() => {
  vi.unstubAllGlobals();
  setRecordPaging(false);
});

const LONG = { timeout: 5000 };
const PREVIOUS = "הרשומה הקודמת ברשימה";
const NEXT = "הרשומה הבאה ברשימה";

// --- the pieces, without a page -------------------------------------------------------------------------

interface Row {
  sys_id: string;
  number: string;
  short_description: string;
}

const rowsOf = (count: number): Row[] =>
  Array.from({ length: count }, (_, index) => ({
    sys_id: `r${index + 1}`,
    number: `INC${index + 1}`,
    short_description: `תקלה ${index + 1}`,
  }));

/** Where the router is and how it got there, and the record the address names. */
function Here() {
  const { pathname, search } = useLocation();
  const how = useNavigationType();
  return <output data-testid="here">{`${pathname}${search} ${how}`}</output>;
}

/** A dialog's worth of the machinery: the open record, and the arrows of its list. */
function Dialog() {
  const { record } = useOpenRecord();
  const stepper = useRecordStepper(record?.kind ?? null, record?.sysId ?? null);
  if (!record) return null;
  return (
    <section role="dialog" aria-label="הרשומה">
      <p data-testid="open">{record.sysId}</p>
      {stepper ? (
        <>
          <p data-testid="position">{stepper.position}</p>
          <RecordStepArrows stepper={stepper} />
        </>
      ) : (
        <p>no arrows</p>
      )}
      <input aria-label="הערה" />
    </section>
  );
}

function Table({ count }: { count: number }) {
  const open = useOpenRecord();
  return (
    <RankingTable
      rows={rowsOf(count)}
      caption="הטבלה"
      columns={[{ key: "n", header: "מספר", cell: (row: Row) => row.number }]}
      onRowClick={(row: Row) => open.open("incident", row.sys_id, { number: row.number })}
      stepping={{
        kind: "incident",
        describe: (row: Row) => ({ number: row.number, title: row.short_description }),
      }}
    />
  );
}

function renderTable(count: number, route = "/") {
  return renderWithProviders(
    <>
      <Table count={count} />
      <Dialog />
      <Here />
    </>,
    { route },
  );
}

const here = () => screen.getByTestId("here").textContent;
const position = () => screen.getByTestId("position").textContent;

describe("the arrows of a table's rows", () => {
  it("offer the rows on both sides of the one opened, and say where it stands", async () => {
    const user = userEvent.setup();
    renderTable(5);

    await user.click(screen.getByText("INC3"));

    expect(position()).toBe("3 / 5");
    expect(screen.getByRole("button", { name: PREVIOUS })).toBeEnabled();
    expect(screen.getByRole("button", { name: NEXT })).toBeEnabled();
  });

  it("stop at the ends of the list", async () => {
    const user = userEvent.setup();
    renderTable(3);

    await user.click(screen.getByText("INC1"));
    expect(screen.getByRole("button", { name: PREVIOUS })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: NEXT }));
    await user.click(screen.getByRole("button", { name: NEXT }));

    expect(position()).toBe("3 / 3");
    expect(screen.getByRole("button", { name: NEXT })).toBeDisabled();
  });

  it("are not drawn for a list that holds only the record", async () => {
    const user = userEvent.setup();
    renderTable(1);

    await user.click(screen.getByText("INC1"));

    expect(screen.getByText("no arrows")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: NEXT })).toBeNull();
  });

  it("step by replacing the record in the address, so the way back is still one press", async () => {
    const user = userEvent.setup();
    renderTable(4);
    await user.click(screen.getByText("INC2"));
    expect(here()).toBe("/?incident=r2 PUSH");

    await user.click(screen.getByRole("button", { name: NEXT }));
    await user.click(screen.getByRole("button", { name: NEXT }));

    expect(here()).toBe("/?incident=r4 REPLACE");
    expect(screen.getByTestId("open")).toHaveTextContent("r4");
  });

  it("answer the keyboard: right goes back, left goes on", async () => {
    const user = userEvent.setup();
    renderTable(5);
    await user.click(screen.getByText("INC3"));

    await user.keyboard("{ArrowLeft}");
    expect(position()).toBe("4 / 5");
    await user.keyboard("{ArrowRight}");
    await user.keyboard("{ArrowRight}");
    expect(position()).toBe("2 / 5");
  });

  it("leave the keys alone while the reader is typing", async () => {
    const user = userEvent.setup();
    renderTable(5);
    await user.click(screen.getByText("INC3"));

    await user.click(screen.getByRole("textbox", { name: "הערה" }));
    await user.keyboard("{ArrowLeft}");

    expect(position()).toBe("3 / 5");
  });

  it("turn the entrances off for as long as the reader is stepping", async () => {
    const user = userEvent.setup();
    renderTable(5);
    await user.click(screen.getByText("INC2"));
    expect(document.documentElement).not.toHaveAttribute("data-record-paging");

    await user.click(screen.getByRole("button", { name: NEXT }));

    expect(document.documentElement).toHaveAttribute("data-record-paging");
  });

  it("are not offered to a record that is in no list", async () => {
    renderWithProviders(
      <>
        <Dialog />
      </>,
      { route: "/?incident=somewhere" },
    );

    expect(screen.getByText("no arrows")).toBeInTheDocument();
  });
});

describe("two lists at once", () => {
  function Two() {
    const open = useOpenRecord();
    const first = useRegisterRecordSequence({
      kind: "incident",
      items: [
        { sysId: "x", number: null, title: null },
        { sysId: "shared", number: null, title: null },
        { sysId: "y", number: null, title: null },
      ],
      first: 0,
      total: 3,
    });
    const second = useRegisterRecordSequence({
      kind: "incident",
      items: [
        { sysId: "shared", number: null, title: null },
        { sysId: "z", number: null, title: null },
      ],
      first: 0,
      total: 2,
    });
    return (
      <>
        <button
          type="button"
          onClick={() => {
            first();
            open.open("incident", "shared");
          }}
        >
          from the first
        </button>
        <button
          type="button"
          onClick={() => {
            second();
            open.open("incident", "shared");
          }}
        >
          from the second
        </button>
      </>
    );
  }

  it("follow the one the record was opened from when it is in both", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Two />
        <Dialog />
      </>,
    );

    await user.click(screen.getByRole("button", { name: "from the first" }));
    expect(position()).toBe("2 / 3");
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: "from the second" }));
    expect(position()).toBe("1 / 2");
  });
});

describe("a list that shows a page of what it holds", () => {
  /** A list of six of which the page on screen holds the first three, and which can load the rest. */
  function Paged({ onReach }: { onReach: (direction: -1 | 1) => void }) {
    const open = useOpenRecord();
    useRegisterRecordSequence({
      kind: "incident",
      items: [1, 2, 3].map((number) => ({ sysId: `p${number}`, number: null, title: null })),
      first: 0,
      total: 6,
      reach: onReach,
    } satisfies RecordSequence);
    return (
      <button type="button" onClick={() => open.open("incident", "p3")}>
        open the last of the page
      </button>
    );
  }

  it("lets the reader reach past its last record, and asks the list for the page beyond", async () => {
    const user = userEvent.setup();
    const reach = vi.fn();
    renderWithProviders(
      <>
        <Paged onReach={reach} />
        <Dialog />
      </>,
    );
    await user.click(screen.getByRole("button", { name: "open the last of the page" }));

    expect(position()).toBe("3 / 6");
    expect(screen.getByRole("button", { name: NEXT })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: NEXT }));

    expect(reach).toHaveBeenCalledWith(1);
  });

  it("does not offer a way back past the first record of the first page", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Paged onReach={vi.fn()} />
        <Dialog />
      </>,
      { route: "/?incident=p1" },
    );
    await act(async () => {});

    expect(position()).toBe("1 / 6");
    expect(screen.getByRole("button", { name: PREVIOUS })).toBeDisabled();
    void user;
  });
});

describe("the table of an answer", () => {
  // Thirty-two characters, and different for every record.
  const idOf = (n: number) => `a${String(n).padStart(2, "0")}`.padEnd(32, "z");
  const answer: AssistantSource = {
    evidence_id: "Q1",
    evidence_type: "structured",
    operation: "list_records",
    source_table: "incident",
    contributing_count: 12,
    value: Array.from({ length: 12 }, (_, index) => ({
      sys_id: idOf(index + 1),
      number: `INC${index + 1}`,
      short_description: `תקלה ${index + 1}`,
      opened_at: "2026-10-10T21:30:00+00:00",
    })),
  };

  function Answer() {
    const open = useOpenRecord();
    return (
      <RecordResultsTable
        source={answer}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
        onOpen={(row) => open.open("incident", String(row.sys_id), { number: String(row.number) })}
      />
    );
  }

  it("steps across the page of ten into the next one and back", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Answer />
        <Dialog />
        <Here />
      </>,
    );

    await user.click(screen.getByText("INC10"));
    expect(position()).toBe("10 / 12");
    await user.click(screen.getByRole("button", { name: NEXT }));

    await waitFor(() => expect(position()).toBe("11 / 12"));
    expect(screen.getByTestId("open")).toHaveTextContent(idOf(11));
    await user.click(screen.getByRole("button", { name: PREVIOUS }));
    await waitFor(() => expect(position()).toBe("10 / 12"));
    expect(screen.getByTestId("open")).toHaveTextContent(idOf(10));
  });

  it("has its own page, and the dialog goes with the record, not the page", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Answer />
        <Dialog />
      </>,
    );
    await user.click(screen.getByText("INC10"));
    await user.click(screen.getByRole("button", { name: NEXT }));
    await waitFor(() => expect(position()).toBe("11 / 12"));

    // The table behind it turned its page with the dialog's arrow: the 11th is on the second.
    expect(screen.getByText("מוצגות 11–12 מתוך 12 טיקטים")).toBeInTheDocument();
  });
});

// --- the whole page: a list of twelve in two pages ------------------------------------------------------

const HELP_DESK = "h".repeat(32);

function detail(id: string, number: string) {
  return {
    ...team("Network"),
    kind: "incident",
    sys_id: id,
    number,
    short_description: `כותרת ${number}`,
    description: `הטקסט המלא של ${number}`,
    status_key: "in_progress",
    status_label: "בטיפול",
    status_value: "in_progress",
    impact: "high",
    impact_label: "High",
    urgent: null,
    service: "PostgreSQL",
    project: "Atlas",
    project_id: "p1",
    opened_at: "2026-10-04T10:13:39Z",
    resolved_at: null,
    closed_at: null,
    first_response_at: null,
    first_response_minutes: null,
    resources: [],
    created_at: "2026-10-04T10:13:39Z",
    updated_at: "2026-10-05T10:13:39Z",
  };
}

const TOTAL = 12;
const recordsOfBar = (offset: number) =>
  Array.from({ length: Math.min(10, TOTAL - offset) }, (_, index) => {
    const n = offset + index + 1;
    return {
      ...team("Help Desk", HELP_DESK),
      sys_id: `b${n}`,
      number: `INC00${n < 10 ? `0${n}` : n}`,
      short_description: `בקשה ${n}`,
      impact: "low",
      impact_label: "Low",
      date: "2026-10-04T10:13:39Z",
      duration_seconds: 3600 * n,
    };
  });

describe("the records behind a bar", () => {
  function setup() {
    const teams = [{ ...team("Help Desk", HELP_DESK), average_seconds: 42 * 3600, count: 12 }];
    const api = stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/incidents/teams": TEAM_OPTIONS,
      "/analytics/incidents/board": TICKET_BOARD,
      "/analytics/incidents/false-urgent": falseUrgent(),
      "/analytics/incidents/first-response": duration({ teams }),
      "/analytics/incidents/handling-duration": duration({ teams }),
      ...Object.fromEntries(
        Array.from({ length: TOTAL }, (_, index) => {
          const n = index + 1;
          return [
            `/analytics/incidents/record/b${n}`,
            detail(`b${n}`, `INC00${n < 10 ? `0${n}` : n}`),
          ];
        }),
      ),
    });
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = new URL(String(input));
      if (url.pathname.endsWith("/analytics/incidents/bar-records")) {
        const offset = Number(url.searchParams.get("offset") ?? "0");
        return jsonResponse(
          statusRecords({
            status_key: "handling",
            status_label: "Handling time",
            total: TOTAL,
            offset,
            records: recordsOfBar(offset),
          }),
        );
      }
      return base(input, init);
    });
    return api;
  }

  async function openTheList(user: ReturnType<typeof userEvent.setup>) {
    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    await user.click(await card.findByRole("button", { name: /Help Desk: / }, LONG));
    return screen.findByRole("dialog");
  }

  it("steps from the last record of the first page into the second, and back", async () => {
    const user = userEvent.setup();
    setup();
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const list = await openTheList(user);
    await user.click(await within(list).findByText("בקשה 10"));

    let dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText(/הטקסט המלא של INC0010/)).toBeInTheDocument();
    expect(dialog.querySelector(".record-detail__position")?.textContent).toMatch(/10 \/ 12/);

    await user.click(within(dialog).getByRole("button", { name: NEXT }));

    dialog = await screen.findByRole("dialog");
    expect(
      await within(dialog).findByText(/הטקסט המלא של INC0011/, undefined, LONG),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(dialog.querySelector(".record-detail__position")?.textContent).toMatch(/11 \/ 12/),
    );
    expect(document.documentElement).toHaveAttribute("data-record-paging");

    await user.click(within(dialog).getByRole("button", { name: NEXT }));
    await waitFor(() =>
      expect(
        screen.getByRole("dialog").querySelector(".record-detail__position")?.textContent,
      ).toMatch(/12 \/ 12/),
    );
    expect(screen.getByRole("button", { name: NEXT })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: PREVIOUS }));
    await user.click(screen.getByRole("button", { name: PREVIOUS }));
    await waitFor(() =>
      expect(
        screen.getByRole("dialog").querySelector(".record-detail__position")?.textContent,
      ).toMatch(/10 \/ 12/),
    );
    expect(
      await within(screen.getByRole("dialog")).findByText(/הטקסט המלא של INC0010/, undefined, LONG),
    ).toBeInTheDocument();
  });

  it("keeps the way back to the list, on the page the reader has reached", async () => {
    const user = userEvent.setup();
    setup();
    renderWithProviders(<App />, { route: "/statistics/incidents" });
    const list = await openTheList(user);
    await user.click(await within(list).findByText("בקשה 10"));
    await screen.findByText(/הטקסט המלא של INC0010/);
    await user.click(screen.getByRole("button", { name: NEXT }));
    await waitFor(() =>
      expect(
        screen.getByRole("dialog").querySelector(".record-detail__position")?.textContent,
      ).toMatch(/11 \/ 12/),
    );

    await user.click(screen.getByRole("button", { name: "חזרה לרשימה" }));

    const back = await screen.findByRole("dialog");
    expect(await within(back).findByText("בקשה 11", undefined, LONG)).toBeInTheDocument();
    expect(within(back).queryByText("בקשה 3")).toBeNull();
    // The next opened dialog is opened the way every dialog is.
    expect(document.documentElement).not.toHaveAttribute("data-record-paging");
  });

  /** A press and its release on the dim area, beside the dialog: how a person clicks outside it. */
  function pressBesideTheDialog() {
    const overlay = document.querySelector(".modal-overlay") as HTMLElement;
    fireEvent.mouseDown(overlay);
    fireEvent.mouseUp(overlay);
  }

  it("goes back to the list when a press lands beside a record opened from it - and the list makes no entrance", async () => {
    const user = userEvent.setup();
    setup();
    renderWithProviders(<App />, { route: "/statistics/incidents" });
    const list = await openTheList(user);
    // The list, opened afresh, makes its entrance like every dialog.
    expect(document.querySelector(".modal-overlay")).not.toHaveClass("modal-overlay--silent");
    await user.click(await within(list).findByText("בקשה 10"));
    const record = await screen.findByRole("dialog");
    expect(await within(record).findByText(/הטקסט המלא של INC0010/)).toBeInTheDocument();
    // The record has no close button: its way out is the way back.
    expect(within(record).queryByRole("button", { name: "סגירה" })).toBeNull();
    expect(document.querySelector(".modal-overlay")).not.toHaveClass("modal-overlay--silent");

    pressBesideTheDialog();

    const back = await screen.findByRole("dialog");
    expect(await within(back).findByText("בקשה 10", undefined, LONG)).toBeInTheDocument();
    expect(within(back).queryByText(/הטקסט המלא של INC0010/)).toBeNull();
    // It is the list the reader had, put back where it was: nothing about it moves.
    expect(document.querySelector(".modal-overlay")).toHaveClass("modal-overlay--silent");
    expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1);
  });

  it("puts the list back without an entrance when the button back is pressed, too", async () => {
    const user = userEvent.setup();
    setup();
    renderWithProviders(<App />, { route: "/statistics/incidents" });
    const list = await openTheList(user);
    await user.click(await within(list).findByText("בקשה 10"));
    await screen.findByText(/הטקסט המלא של INC0010/);

    await user.click(screen.getByRole("button", { name: "חזרה לרשימה" }));

    await within(await screen.findByRole("dialog")).findByText("בקשה 10", undefined, LONG);
    expect(document.querySelector(".modal-overlay")).toHaveClass("modal-overlay--silent");
  });

  it("opens a record from the returned list with an entrance, as any dialog is opened", async () => {
    const user = userEvent.setup();
    setup();
    renderWithProviders(<App />, { route: "/statistics/incidents" });
    const list = await openTheList(user);
    await user.click(await within(list).findByText("בקשה 10"));
    await screen.findByText(/הטקסט המלא של INC0010/);
    pressBesideTheDialog();
    const back = await screen.findByRole("dialog");
    await within(back).findByText("בקשה 10", undefined, LONG);

    await user.click(within(back).getByText("בקשה 3"));

    const record = await screen.findByRole("dialog");
    expect(await within(record).findByText(/הטקסט המלא של INC0003/, undefined, LONG)).toBeVisible();
    expect(document.querySelector(".modal-overlay")).not.toHaveClass("modal-overlay--silent");
  });

  it("still closes a record opened from the page, which has a close button, by a press beside it", async () => {
    setup();
    renderWithProviders(<App />, { route: "/statistics/incidents?incident=b3" });
    const record = await screen.findByRole("dialog");
    await within(record).findByText(/הטקסט המלא של INC0003/, undefined, LONG);
    expect(within(record).getByRole("button", { name: "סגירה" })).toBeInTheDocument();

    pressBesideTheDialog();

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
