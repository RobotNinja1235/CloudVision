/**
 * The Tickets dashboard.
 *
 * What these pin is what a screenshot cannot: that every panel describes the same population and
 * carries the same filter, that a status the rail does not know is said and not hidden, that the
 * figures the instance cannot give are *absent* rather than zero, and that the one panel with no
 * authoritative rule says so instead of drawing a number.
 *
 * Chart internals are never asserted. Recharts renders into an SVG that jsdom does not lay out, so
 * every value goes through the table each chart ships for screen readers - the representation that
 * matters anyway.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import {
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  board,
  duration,
  falseUrgent,
  manyRecords,
  params,
  statusRecords,
  stubApi,
} from "./dashboardKit";
import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/incidents";

function routes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/false-urgent": falseUrgent(),
    "/analytics/incidents/first-response": duration(),
    "/analytics/incidents/handling-duration": duration({
      teams: [
        {
          team_id: "h".repeat(32),
          team_name: "Help Desk",
          mapping_status: "mapped",
          average_seconds: 42 * 3600,
          count: 4,
        },
      ],
    }),
    ...overrides,
  };
}

beforeEach(() => {
  stubApi(routes());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** The rail, once its counts have arrived: while they are on their way every stage says "…". */
async function rail() {
  const region = await screen.findByRole("region", { name: "מצב הטיקטים" });
  await waitFor(() => expect(region.querySelector(".lifecycle__count")?.textContent).not.toBe("…"));
  return region;
}

describe("the header", () => {
  it("names the page and says what it is for", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByRole("heading", { level: 1, name: /טיקטים/ })).toBeInTheDocument();
    expect(      screen.getByText("ניתוח ומעקב אחר טיקטים, זמני תגובה וטיפול בצוותי הענן"),).toBeInTheDocument();
  });

  it("links the title mark to the whole incident list in ServiceNow", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const link = await screen.findByRole("link", { name: "פתח את כל הטיקטים ב-ServiceNow" });

    expect(link).toHaveAttribute("href", "https://example.service-now.com/incident_list.do");
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
  });

  it("draws no link at all when no instance is configured", async () => {
    stubApi(routes({ "/ui-config": { timezone: "Asia/Jerusalem", servicenow_base_url: null } }));
    renderWithProviders(<App />, { route: ROUTE });

    await rail();

    expect(screen.queryByRole("link", { name: /פתח את כל הטיקטים/ })).not.toBeInTheDocument();
  });

  it("offers a range, a team and an Impact filter, and says the rolling month as the design does", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const range = screen.getByLabelText("טווח זמן");
    expect(within(range).getByRole("option", { name: "חודש אחרון" })).toBeInTheDocument();
    expect(await screen.findByLabelText("שם צוות")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "רמות Impact שנבחרו" })).toBeInTheDocument();
  });

  it("offers four levels, Urgent among them, each in a colour of its own", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const chips = within(screen.getByRole("list", { name: "רמות Impact שנבחרו" }));
    const items = chips.getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual(["Low", "Normal", "High", "Urgent"]);
    expect(items.map((item) => item.getAttribute("data-level"))).toEqual([
      "low",
      "normal",
      "high",
      "urgent",
    ]);
  });

  it("makes every field of the filter card one width", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    // The width itself is the stylesheet's; what the page must do is put all of its fields in the
    // one grid that sets it, and say that the Impact field is the four-chip one.
    const card = screen.getByTestId("stats-filters");
    expect(card.querySelectorAll(".stats-filters__field, .time-range__presets")).toHaveLength(3);
    expect(card.querySelector(".ops-impact--four")).not.toBeNull();
  });

  it("reveals the custom dates when the range is custom", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");

    expect(screen.getByLabelText("מתאריך")).toBeInTheDocument();
    expect(screen.getByLabelText("עד תאריך")).toBeInTheDocument();
  });
});

describe("the status rail", () => {
  it("draws the four statuses right to left with the closed one as the circle", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = within(await rail());
    const stages = strip.getAllByRole("listitem");

    expect(stages.map((stage) => stage.querySelector(".lifecycle__label")?.textContent)).toEqual([
      "חדש",
      "ממתין לפונה",
      "בטיפול",
      'סה"כ נסגרו',
    ]);
    expect(stages.map((stage) => stage.querySelector(".lifecycle__count")?.textContent)).toEqual([
      "3",
      "5",
      "8",
      "4",
    ]);
    expect(stages[3]).toHaveClass("lifecycle__stage--terminal");
    expect(stages[3]?.querySelector(".lifecycle__shape--circle")).not.toBeNull();
  });

  it("gives each stage its colour as a tone, red yellow blue green", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    const tones = Array.from(strip.querySelectorAll(".lifecycle__shape")).map((shape) =>
      shape.getAttribute("data-tone"),
    );
    expect(tones).toEqual(["red", "yellow", "blue", "green"]);
  });

  it("draws no share on the arrows, and leaves the circle a plain total", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    expect(strip.querySelectorAll(".lifecycle__percent")).toHaveLength(0);
  });

  it("counts the closed circle from closed tickets only", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = within(await rail());

    expect(strip.getByText('סה"כ נסגרו').closest("li")).toHaveTextContent("4");
  });

  it("says how many tickets are outside the rail, and why, when there are any", async () => {
    stubApi(
      routes({
        "/analytics/incidents/board": board(
          [
            ["new", "חדש", 3],
            ["awaiting_caller", "ממתין לפונה", 5],
            ["in_progress", "בטיפול", 8],
            ["closed", "נסגר", 4],
          ],
          { unclassified: 106, unsupported: 2 },
        ),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText(
        "106 רשומות ללא סטטוס חדש ו-2 רשומות עם סטטוס לא נתמך אינן מוצגות בציר.",
      ),
    ).toBeInTheDocument();
  });

  it("says nothing about records outside the rail when there are none", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    expect(screen.queryByText(/אינן מוצגות בציר/)).not.toBeInTheDocument();
  });

  it("says the rail failed and offers a retry, without taking the other panels down", async () => {
    const user = userEvent.setup();
    let attempts = 0;
    stubApi(
      routes({
        "/analytics/incidents/board": () => {
          attempts += 1;
          return attempts === 1
            ? jsonResponse({ detail: "boom" }, 500)
            : jsonResponse(TICKET_BOARD);
        },
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא ניתן לטעון את מצב הטיקטים.")).toBeInTheDocument();
    expect(
      await screen.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "נסה שוב" }));

    expect((await rail()).querySelector(".lifecycle__count")?.textContent).toBe("3");
  });

  it("opens the list of the tickets in a stage, ten to a page, when its shape is clicked", async () => {
    const user = userEvent.setup();
    const api = stubApi(
      routes({
        "/analytics/incidents/status-records": statusRecords({
          total: 8,
          records: manyRecords(8),
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const strip = within(await rail());
    await user.click(strip.getByRole("button", { name: /בטיפול: 8 רשומות/ }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading")).toHaveTextContent("בטיפול");
    expect(within(dialog).getByRole("heading")).toHaveTextContent("(8)");
    expect(await within(dialog).findByText("INC0000001")).toBeInTheDocument();
    expect(within(dialog).getAllByRole("row")).toHaveLength(9);
    // One page: no "shown 1-8 of 8", no arrows, no "page 1 of 1".
    expect(within(dialog).queryByText(/מוצגות/)).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("navigation")).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/עמוד 1 מתוך 1/)).not.toBeInTheDocument();

    const asked = params(api.to("/analytics/incidents/status-records").slice(-1)[0] as string);
    expect(asked.get("status")).toBe("in_progress");
    expect(asked.get("offset")).toBe("0");
    expect(asked.get("limit")).toBe("10");
  });

  it("asks for the list with the filters the rail was counted with", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?team=${"n".repeat(32)}&impact=low,high` });

    await user.click(within(await rail()).getByRole("button", { name: /חדש: 3 רשומות/ }));
    await screen.findByRole("dialog");

    await waitFor(() => expect(api.to("/analytics/incidents/status-records")).not.toHaveLength(0));
    const asked = params(api.to("/analytics/incidents/status-records").slice(-1)[0] as string);
    expect(asked.get("team")).toBe("n".repeat(32));
    expect(asked.getAll("impact")).toEqual(["low", "high"]);
    expect(asked.get("status")).toBe("new");
    expect(asked.get("timezone")).toBe("Asia/Jerusalem");
  });

  it("pages through the list with the arrows, a page of ten at a time", async () => {
    const user = userEvent.setup();
    const api = stubApi(
      routes({
        "/analytics/incidents/status-records": () => jsonResponse(statusRecords()),
      }),
    );
    // The server answers by the offset it is asked for.
    vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
      const url = String(input);
      api.asked.push(url);
      const path = new URL(url).pathname;
      if (path.endsWith("/status-records")) {
        const offset = Number(params(url).get("offset"));
        return jsonResponse(
          statusRecords({
            total: 23,
            offset,
            records: manyRecords(offset === 20 ? 3 : 10, offset + 1),
          }),
        );
      }
      const known = routes() as Record<string, unknown>;
      for (const [suffix, body] of Object.entries(known)) {
        if (path.endsWith(suffix)) return jsonResponse(body);
      }
      return jsonResponse({});
    });
    renderWithProviders(<App />, { route: ROUTE });

    await user.click(within(await rail()).getByRole("button", { name: /בטיפול: 8 רשומות/ }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("עמוד 1 מתוך 3")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "העמוד הקודם" })).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: "העמוד הבא" }));
    expect(await within(dialog).findByText("עמוד 2 מתוך 3")).toBeInTheDocument();
    expect(await within(dialog).findByText("INC0000011")).toBeInTheDocument();
    expect(within(dialog).getByText("מוצגות 11–20 מתוך 23 טיקטים")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "העמוד הבא" }));
    expect(await within(dialog).findByText("מוצגות 21–23 מתוך 23 טיקטים")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "העמוד הבא" })).toBeDisabled();
  });

  it("keeps the page it is leaving on screen while the next one loads", async () => {
    const user = userEvent.setup();
    let release: (response: Response) => void = () => undefined;
    stubApi(routes({ "/analytics/incidents/status-records": statusRecords({ total: 23 }) }));
    vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
      const url = String(input);
      const path = new URL(url).pathname;
      if (path.endsWith("/status-records")) {
        const offset = Number(params(url).get("offset"));
        if (offset === 0) {
          return jsonResponse(statusRecords({ total: 23, records: manyRecords(10) }));
        }
        return new Promise<Response>((resolve) => {
          release = resolve;
        });
      }
      const known = routes() as Record<string, unknown>;
      for (const [suffix, body] of Object.entries(known)) {
        if (path.endsWith(suffix)) return jsonResponse(body);
      }
      return jsonResponse({});
    });
    renderWithProviders(<App />, { route: ROUTE });

    await user.click(within(await rail()).getByRole("button", { name: /בטיפול: 8 רשומות/ }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("INC0000001");
    await user.click(within(dialog).getByRole("button", { name: "העמוד הבא" }));

    // The server has not answered: the ten rows are still there, and the arrows wait.
    expect(within(dialog).getAllByRole("row")).toHaveLength(11);
    expect(within(dialog).getByRole("button", { name: "העמוד הבא" })).toBeDisabled();

    release(jsonResponse(statusRecords({ total: 23, offset: 10, records: manyRecords(10, 11) })));
    expect(await within(dialog).findByText("INC0000011")).toBeInTheDocument();
  });

  it("will not open a list from a stage that counts none", async () => {
    stubApi(
      routes({
        "/analytics/incidents/board": board([
          ["new", "חדש", 0],
          ["awaiting_caller", "ממתין לפונה", 5],
          ["in_progress", "בטיפול", 8],
          ["closed", "נסגר", 4],
        ]),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const strip = within(await rail());

    expect(strip.queryByRole("button", { name: /חדש:/ })).not.toBeInTheDocument();
    expect(strip.getByRole("button", { name: /בטיפול: 8 רשומות/ })).toBeInTheDocument();
  });

  it("asks for no list until a shape is clicked", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    expect(api.to("/analytics/incidents/status-records")).toHaveLength(0);
  });

  it("closes the list with the close button and gives the page back", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: ROUTE });

    await user.click(within(await rail()).getByRole("button", { name: /בטיפול: 8 רשומות/ }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "סגירה" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("rejects a rail whose stages do not add up rather than draw it", async () => {
    const wrong = { ...TICKET_BOARD, total: 99 };
    stubApi(routes({ "/analytics/incidents/board": wrong }));
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא ניתן לטעון את מצב הטיקטים.")).toBeInTheDocument();
  });
});

describe("the corners of a card", () => {
  const card = async (name: string) => await screen.findByRole("region", { name });

  it("says closed, in green, in the handling card: a handling time is a closed ticket's", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const handling = await card("זמן טיפול ממוצע לפי צוות");

    const chip = handling.querySelector<HTMLElement>(".panel__status");
    expect(chip).toHaveTextContent("נסגרו");
    expect(chip).toHaveAttribute("data-tone", "green");
    expect(handling.querySelector(".panel__header")).toContainElement(chip);
  });

  it("says all statuses, in grey, in the first-response card and in False Urgent", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    for (const name of ["זמן תגובה ראשוני ממוצע לפי צוות", "כמות False Urgent לפי צוות"]) {
      const chip = (await card(name)).querySelector<HTMLElement>(".panel__status");
      expect(chip, name).toHaveTextContent("כל הסטטוסים");
      expect(chip, name).toHaveAttribute("data-tone", "gray");
    }
  });

  it("has no total in any chart's bottom corner: only Requests says it (owner, 2026-10-27)", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    for (const name of [
      "זמן טיפול ממוצע לפי צוות",
      "זמן תגובה ראשוני ממוצע לפי צוות",
      "כמות False Urgent לפי צוות",
    ]) {
      const panel = await card(name);
      // Once the chart has its figures: a card that is still loading has no total either.
      await waitFor(() => expect(within(panel).queryByText("טוען…"), name).toBeNull());
      expect(panel.querySelector(".panel__total"), name).toBeNull();
      expect(panel.querySelector(".panel__frame"), name).toBeNull();
    }
  });

  it("keeps its status on a False Urgent card that cannot be computed", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          status: "unavailable",
          reason: "sla_definition_not_found",
          teams: [],
          total: 0,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const urgent = await card("כמות False Urgent לפי צוות");
    await within(urgent).findByRole("note");

    expect(urgent.querySelector(".panel__total")).toBeNull();
    expect(urgent.querySelector(".panel__status")).toHaveTextContent("כל הסטטוסים");
  });
});

describe("the two cards", () => {
  it("puts handling time in the right-hand card and the first response in the left-hand one", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const cards = screen
      .getAllByRole("region")
      .filter((region) => region.classList.contains("panel") && region.closest(".ops-grid"));
    // First in the document is the right-hand card on an RTL page.
    expect(cards.map((card) => card.getAttribute("aria-label"))).toEqual([
      "זמן טיפול ממוצע לפי צוות",
      "זמן תגובה ראשוני ממוצע לפי צוות",
    ]);
  });

  it("holds the chart and its table in the same card", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    for (const title of ["זמן טיפול ממוצע לפי צוות", "זמן תגובה ראשוני ממוצע לפי צוות"]) {
      const card = screen.getByRole("region", { name: title });
      expect(card.querySelector(".chart")).not.toBeNull();
      expect(card.querySelector(".top-panel")).not.toBeNull();
    }
  });

  it("writes the first response in minutes when the longest is short, and says so under the plot", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(
      await screen.findByRole("region", { name: "זמן תגובה ראשוני ממוצע לפי צוות" }),
    );

    expect(await card.findByText("זמן תגובה ראשוני ממוצע (דקות)")).toBeInTheDocument();
    expect(card.getByRole("table", { name: "זמן תגובה ראשוני ממוצע" })).toHaveTextContent(
      "דק׳ 110",
    );
  });

  it("writes the handling time in hours when that is the scale", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));

    expect(await card.findByText("זמן טיפול ממוצע (שעות)")).toBeInTheDocument();
    expect(card.getByRole("table", { name: "זמן טיפול ממוצע" })).toHaveTextContent("ש׳ 42");
  });

  it("states the population every figure rests on", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("2 מתוך 4 הטיקטים שנפתחו בטווח נמדדו.")).toBeInTheDocument();
    expect(screen.getByText("2 מתוך 4 הטיקטים הסגורים שנפתחו בטווח נמדדו.")).toBeInTheDocument();
  });

  it("lists the records behind a figure, each with a link into its ServiceNow form", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" });

    const link = within(table).getByRole("link", { name: "INC0010186" });
    expect(link).toHaveAttribute("href", "https://example.service-now.com/incident.do?sys_id=r1");
    expect(within(table).getByText("High")).toBeInTheDocument();
    // As the Activities tables write a duration: 4 hours 32 minutes.
    expect(within(table).getByText("4 ש׳ 32 דק׳")).toBeInTheDocument();
    // A ticket with no subject and no impact is shown as such, not as something invented.
    expect(within(table).getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });

  it("writes a date in the application's timezone", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" });

    // 10:13:39Z on 4 October is 13:13 in Jerusalem (UTC+3), and the year is left off.
    expect(within(table).getByText("04/10 13:13")).toBeInTheDocument();
  });

  it("says the one ticket in the range has no support reply, not that none of 1 has", async () => {
    stubApi(
      routes({
        "/analytics/incidents/first-response": duration({
          teams: [],
          records: [],
          measured_count: 0,
          population_count: 1,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("לא נמצאה תגובת תומך בטיקט היחיד שנפתח בטווח."),
    ).toBeInTheDocument();
  });

  it("says why a card is empty instead of drawing nothing", async () => {
    stubApi(
      routes({
        "/analytics/incidents/first-response": duration({
          teams: [],
          records: [],
          measured_count: 0,
          population_count: 12,
        }),
        "/analytics/incidents/handling-duration": duration({
          teams: [],
          records: [],
          measured_count: 0,
          population_count: 3,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("לא נמצאה תגובת תומך באף אחד מ12 הטיקטים שנפתחו בטווח."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("ל-3 הטיקטים הסגורים אין מועד סגירה במקור, ולכן אין משך טיפול למדוד."),
    ).toBeInTheDocument();
  });

  it("says a quiet period is quiet", async () => {
    stubApi(
      routes({
        "/analytics/incidents/first-response": duration({
          teams: [],
          records: [],
          measured_count: 0,
          population_count: 0,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא נפתחו טיקטים בטווח שנבחר.")).toBeInTheDocument();
  });

  it("fails one card alone", async () => {
    stubApi(
      routes({
        "/analytics/incidents/first-response": () => jsonResponse({ detail: "boom" }, 500),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const failed = await screen.findByRole("region", { name: "זמן תגובה ראשוני ממוצע לפי צוות" });
    expect(await within(failed).findByRole("alert")).toBeInTheDocument();

    const fine = screen.getByRole("region", { name: "זמן טיפול ממוצע לפי צוות" });
    expect(await within(fine).findByText("זמן טיפול ממוצע (שעות)")).toBeInTheDocument();
  });
});

describe("False Urgent", () => {
  const card = async () =>
    within(await screen.findByRole("region", { name: "כמות False Urgent לפי צוות" }));

  it("says in its subtitle which SLA it counts and that the Impact is not Urgent", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      (await card()).getByText("טיקטים שדווחו בהתחלה כUrgent ולבסוף התחברר שאינם."),
    ).toBeInTheDocument();
  });

  it("draws one bar per team with the exact count, from the list the server sent", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const table = await (await card()).findByRole("table", { name: "False Urgent" });

    expect(await within(table).findByText("Help Desk")).toBeInTheDocument();
    expect(table).toHaveTextContent("5");
    expect(table).toHaveTextContent("Network");
    // No total tile in the corner: only Requests says one (owner, 2026-10-27).
    expect(screen.queryByText(/סה"כ 7 טיקטים/)).not.toBeInTheDocument();
  });

  it("is unavailable, and says why, when the SLA definition is not in ServiceNow", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          status: "unavailable",
          reason: "sla_definition_not_found",
          teams: [],
          total: 0,
          population_count: 0,
          checked_count: 0,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const note = await (await card()).findByRole("note");

    expect(note).toHaveTextContent("הנתון אינו זמין");
    expect(note).toHaveTextContent('בשם "Priority Critical - Iron Swords"');
    expect((await card()).queryByRole("table")).not.toBeInTheDocument();
  });

  it.each([
    ["sla_data_not_read", "הגדרות ה-SLA עדיין לא נקראו"],
    ["sla_definition_not_found", 'לא נמצאה ב-ServiceNow הגדרת SLA בשם "Priority Critical - Iron Swords"'],
    ["sla_definition_ambiguous", "נמצאו 2 הגדרות SLA בשם"],
    ["sla_read_failed", "הקריאה של הגדרות ה-SLA מ-ServiceNow נכשלה"],
    ["sla_read_forbidden", "אין הרשאת קריאה לטבלאות ה-SLA"],
  ])("says why it cannot be computed: %s", async (reason, words) => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          status: "unavailable",
          reason,
          teams: [],
          total: 0,
          definition_count: 2,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await (await card()).findByRole("note")).toHaveTextContent(words);
  });

  it("names the exact id when it was told one, and when that is not found", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          status: "unavailable",
          reason: "sla_definition_not_found",
          teams: [],
          total: 0,
          sla_sys_id: "9dff9923c3bb8f94d3819a2ed4013180",
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await (await card()).findByRole("note")).toHaveTextContent(
      "הגדרת SLA עם המזהה 9dff9923c3bb8f94d3819a2ed4013180",
    );
  });

  it("lists definitions with similar names for diagnosis, and says it chose none of them", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          status: "unavailable",
          reason: "sla_definition_not_found",
          teams: [],
          total: 0,
          similar_definitions: [
            { sys_id: "a".repeat(32), name: "Priority Critical - Iron Swords (old)" },
            { sys_id: "b".repeat(32), name: "Priority Critical - Iron Swords" },
          ],
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const notes = await (await card()).findAllByRole("note");
    const text = notes.map((note) => note.textContent).join(" ");

    expect(text).toContain("לא נבחרו אוטומטית");
    expect(text).toContain("Priority Critical - Iron Swords (old)");
    expect(text).toContain("Priority Critical - Iron Swords");
    expect(screen.queryByRole("table", { name: "False Urgent" })).not.toBeInTheDocument();
  });

  it("says the figure is partial, and how partial, when some SLAs have not been read", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          status: "partial",
          reason: "sla_data_incomplete",
          population_count: 40,
          checked_count: 12,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText(/הנתון חלקי: ה-SLA של 12 מתוך 40 הטיקטים/)).toBeInTheDocument();
  });

  it("says zero only when every ticket was read and none matched", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          teams: [],
          total: 0,
          population_count: 9,
          checked_count: 9,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("9 הטיקטים נבדקו ואף אחד לא False Urgent.")).toBeInTheDocument();
  });

  it("says it in the singular when the one ticket in the range was checked", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          teams: [],
          total: 0,
          population_count: 1,
          checked_count: 1,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("הטיקט היחיד שקיים בטווח נבדק והוא לא False Urgent."),
    ).toBeInTheDocument();
  });

  it("says nothing was created in the range when the population is empty", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": falseUrgent({
          teams: [],
          total: 0,
          population_count: 0,
          checked_count: 0,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא נוצרו בטווח שנבחר טיקטים מסוג Urgent.")).toBeInTheDocument();
  });

  it("fails alone, with a retry, when the request fails", async () => {
    stubApi(
      routes({
        "/analytics/incidents/false-urgent": () => jsonResponse({ detail: "boom" }, 500),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await (await card()).findByRole("alert")).toBeInTheDocument();
    expect(await rail()).toBeInTheDocument();
  });
});

describe("the filters", () => {
  it("sends the same range, team and impact with every panel's request", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?team=${"n".repeat(32)}&impact=low,high` });
    await rail();

    for (const panel of ["board", "first-response", "handling-duration", "false-urgent"]) {
      const [url] = api.to(`/analytics/incidents/${panel}`).slice(-1);
      expect(url, panel).toBeDefined();
      const query = params(url as string);
      expect(query.get("team"), panel).toBe("n".repeat(32));
      expect(query.getAll("impact"), panel).toEqual(["low", "high"]);
      expect(query.get("timezone"), panel).toBe("Asia/Jerusalem");
      expect(query.get("from"), panel).toBeTruthy();
    }
    void user;
  });

  it("asks for no restriction at all when every level is selected", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const [url] = api.to("/analytics/incidents/board").slice(-1);
    expect(params(url as string).has("impact")).toBe(false);
    expect(params(url as string).has("team")).toBe(false);
  });

  it("narrows every panel when a level is removed", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    await user.click(screen.getByRole("button", { name: "הסר High" }));

    await waitFor(() => {
      for (const panel of ["board", "first-response", "handling-duration", "false-urgent"]) {
        const [url] = api.to(`/analytics/incidents/${panel}`).slice(-1);
        expect(params(url as string).getAll("impact"), panel).toEqual(["low", "normal", "urgent"]);
      }
    });
  });

  it("refuses to remove the last level", async () => {
    renderWithProviders(<App />, { route: `${ROUTE}?impact=normal` });
    await rail();

    expect(screen.getByRole("button", { name: "הסר Normal" })).toBeDisabled();
  });

  it("lets a level be added back from the list", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?impact=low` });
    await rail();

    await user.click(screen.getByRole("button", { name: "SLA" }));
    await user.click(screen.getByRole("option", { name: /Normal/ }));

    await waitFor(() => {
      const [url] = api.to("/analytics/incidents/board").slice(-1);
      expect(params(url as string).getAll("impact")).toEqual(["low", "normal"]);
    });
  });

  it("narrows to one team when one is chosen", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const select = await screen.findByLabelText("שם צוות");
    await waitFor(() => expect(within(select).getAllByRole("option").length).toBeGreaterThan(1));
    await user.selectOptions(select, "Network");

    await waitFor(() => {
      const [url] = api.to("/analytics/incidents/board").slice(-1);
      expect(params(url as string).get("team")).toBe(TEAM_OPTIONS.teams[1]?.team_id);
    });
  });

  it("is not narrowed by a mangled Impact in the address", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?impact=critical,nonsense` });
    await rail();

    const [url] = api.to("/analytics/incidents/board").slice(-1);
    expect(params(url as string).has("impact")).toBe(false);
  });
});

describe("the page", () => {
  it("keeps the header when the range does not resolve", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
    await user.clear(screen.getByLabelText("מתאריך"));

    expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("region", { name: "מצב הטיקטים" })).toBeNull());
  });

  it("never asks about a window the user has not described", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    // Custom dates open on today, which is a window; the board is asked about it.
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
    await waitFor(() => expect(api.to("/analytics/incidents/board").length).toBeGreaterThan(1));
    const before = api.to("/analytics/incidents/board").length;

    // Emptying the start leaves no window at all, and nothing more is asked.
    await user.clear(screen.getByLabelText("מתאריך"));
    await new Promise((resolve) => setTimeout(resolve, 80));

    expect(api.to("/analytics/incidents/board")).toHaveLength(before);
  });
});
