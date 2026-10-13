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
  params,
  stubApi,
} from "./dashboardKit";
import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/incidents";

function routes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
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
    expect(
      screen.getByText("ניתוח ומעקב אחר טיקטים, זמני תגובה וטיפול בצוותי הענן"),
    ).toBeInTheDocument();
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
    expect(within(range).getByRole("option", { name: "30 הימים האחרונים" })).toBeInTheDocument();
    expect(await screen.findByLabelText("שם צוות")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "רמות Impact שנבחרו" })).toBeInTheDocument();
  });

  it("offers the three levels the instance has and no Urgent", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const chips = within(screen.getByRole("list", { name: "רמות Impact שנבחרו" }));
    expect(chips.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Low",
      "Normal",
      "High",
    ]);
    expect(screen.queryByText("Urgent")).not.toBeInTheDocument();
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

  it("writes each arrow's share of the classified tickets, and leaves the circle a plain total", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    const shares = Array.from(strip.querySelectorAll(".lifecycle__stage")).map(
      (stage) => stage.querySelector(".lifecycle__percent")?.textContent ?? null,
    );
    // 3, 5, 8 and 4 of 20.
    expect(shares).toEqual(["(15%)", "(25%)", "(40%)", null]);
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
      await screen.findByRole("table", { name: "טיקטים עם משך הטיפול הארוך ביותר" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "נסה שוב" }));

    expect((await rail()).querySelector(".lifecycle__count")?.textContent).toBe("3");
  });

  it("rejects a rail whose stages do not add up rather than draw it", async () => {
    const wrong = { ...TICKET_BOARD, total: 99 };
    stubApi(routes({ "/analytics/incidents/board": wrong }));
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא ניתן לטעון את מצב הטיקטים.")).toBeInTheDocument();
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
      "משך טיפול ממוצע לפי צוות",
      "זמן תגובה ראשון ממוצע לפי צוות",
    ]);
  });

  it("holds the chart and its table in the same card", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    for (const title of ["משך טיפול ממוצע לפי צוות", "זמן תגובה ראשון ממוצע לפי צוות"]) {
      const card = screen.getByRole("region", { name: title });
      expect(card.querySelector(".chart")).not.toBeNull();
      expect(card.querySelector(".top-panel")).not.toBeNull();
    }
  });

  it("writes the first response in minutes when the longest is short, and says so under the plot", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(
      await screen.findByRole("region", { name: "זמן תגובה ראשון ממוצע לפי צוות" }),
    );

    expect(await card.findByText("זמן תגובה ראשון ממוצע (דקות)")).toBeInTheDocument();
    expect(card.getByRole("table", { name: "זמן תגובה ראשון ממוצע" })).toHaveTextContent("110 דק'");
  });

  it("writes the handling time in hours when that is the scale", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "משך טיפול ממוצע לפי צוות" }));

    expect(await card.findByText("משך טיפול ממוצע (שעות)")).toBeInTheDocument();
    expect(card.getByRole("table", { name: "משך טיפול ממוצע" })).toHaveTextContent("42 שעות");
  });

  it("states the population every figure rests on", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("2 מתוך 4 הטיקטים שנפתחו בטווח נמדדו.")).toBeInTheDocument();
    expect(screen.getByText("2 מתוך 4 הטיקטים הסגורים שנפתחו בטווח נמדדו.")).toBeInTheDocument();
  });

  it("lists the records behind a figure, each with a link into its ServiceNow form", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "משך טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם משך הטיפול הארוך ביותר" });

    const link = within(table).getByRole("link", { name: "INC0010186" });
    expect(link).toHaveAttribute("href", "https://example.service-now.com/incident.do?sys_id=r1");
    expect(within(table).getByText("High")).toBeInTheDocument();
    expect(within(table).getByText("4 שעות 32 דק'")).toBeInTheDocument();
    // A ticket with no subject and no impact is shown as such, not as something invented.
    expect(within(table).getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });

  it("writes a date in the application's timezone", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "משך טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם משך הטיפול הארוך ביותר" });

    // 10:13:39Z on 4 October is 13:13 in Jerusalem (UTC+3).
    expect(within(table).getByText("04/10/2026 13:13")).toBeInTheDocument();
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
      await screen.findByText("לא נמצאה תגובה ראשונה באף אחד מ-12 הטיקטים שנפתחו בטווח."),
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

    const failed = await screen.findByRole("region", { name: "זמן תגובה ראשון ממוצע לפי צוות" });
    expect(await within(failed).findByRole("alert")).toBeInTheDocument();

    const fine = screen.getByRole("region", { name: "משך טיפול ממוצע לפי צוות" });
    expect(await within(fine).findByText("משך טיפול ממוצע (שעות)")).toBeInTheDocument();
  });
});

describe("False Urgent", () => {
  it("is unavailable, and says why, because no rule for it exists", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "False Urgent לפי צוות" }));

    expect(card.getByRole("note")).toHaveTextContent("הנתון אינו זמין");
    expect(card.getByRole("note")).toHaveTextContent("אינו מנחש");
    expect(card.queryByRole("table")).not.toBeInTheDocument();
  });

  it("asks the server for nothing", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    expect(api.asked.some((url) => /false/i.test(url))).toBe(false);
  });
});

describe("the filters", () => {
  it("sends the same range, team and impact with every panel's request", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?team=${"n".repeat(32)}&impact=low,high` });
    await rail();

    for (const panel of ["board", "first-response", "handling-duration"]) {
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
      for (const panel of ["board", "first-response", "handling-duration"]) {
        const [url] = api.to(`/analytics/incidents/${panel}`).slice(-1);
        expect(params(url as string).getAll("impact"), panel).toEqual(["low", "normal"]);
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

    await user.click(screen.getByRole("button", { name: "Impact" }));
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
    renderWithProviders(<App />, { route: `${ROUTE}?impact=urgent,nonsense` });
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
