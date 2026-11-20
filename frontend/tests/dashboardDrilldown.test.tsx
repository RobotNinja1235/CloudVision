/**
 * Clicking through: a table row opens the record in full, a coloured bar opens the records behind it.
 *
 * What these pin is the contract between a number and the list behind it: the bar's click carries
 * the bar's *identity* (the team's or project's id, never its name) and the page's own filters to
 * the one endpoint that answers, and a row's click asks for that one record. The charting library's
 * container is given a size here so the bars are drawn for real.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { cloneElement, type ReactElement } from "react";
import type * as Recharts from "recharts";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import {
  NATURE,
  PROBLEM_BOARD,
  REQUEST_BOARD,
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  duration,
  falseUrgent,
  params,
  resource,
  statusRecords,
  stubApi,
  team,
} from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

vi.mock("recharts", async (original) => {
  const library = await original<typeof Recharts>();
  return {
    ...library,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children, { width: 640, height: 320 } as object),
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/**
 * The charts draw themselves in, replacing each bar as they go, and a click on a bar that is about
 * to be replaced is a click on nothing. A person waits for the picture; the test turns the entrance
 * off, so what it clicks is the finished picture on a loaded machine too.
 */
vi.mock("@/features/analytics/motion", () => ({
  CHART_ANIMATION_MS: 0,
  chartMotion: () => ({
    isAnimationActive: false,
    animationDuration: 0,
    animationEasing: "ease-out",
  }),
}));

const DRAWN = 50;
const drawn = () => new Promise((resolve) => setTimeout(resolve, DRAWN));
/** Under a full run the machine is busy; finding what was drawn may take longer than a second. */
const LONG = { timeout: 5000 };

const HELP_DESK = "h".repeat(32);

function detail(overrides: Record<string, unknown> = {}) {
  return {
    ...team("Network"),
    kind: "incident",
    sys_id: "r1",
    number: "INC0010186",
    short_description: "שגיאות גישה לשירות API Gateway",
    description: "הטקסט המלא של הטיקט",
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
    first_response_at: "2026-10-04T10:33:39Z",
    first_response_minutes: 20,
    resources: [],
    created_at: "2026-10-04T10:13:39Z",
    updated_at: "2026-10-05T10:13:39Z",
    ...overrides,
  };
}

const TEAMS_ONE = [
  { ...team("Help Desk", HELP_DESK), average_seconds: 42 * 3600, count: 4 },
  { ...team("Network"), average_seconds: 6 * 3600, count: 2 },
];

function ticketRoutes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/false-urgent": falseUrgent(),
    "/analytics/incidents/first-response": duration({ teams: TEAMS_ONE }),
    "/analytics/incidents/handling-duration": duration({ teams: TEAMS_ONE }),
    ...overrides,
  };
}

describe("Tickets: a row opens the record", () => {
  it("asks for that one record and shows what the instance holds about it", async () => {
    const user = userEvent.setup();
    const api = stubApi(ticketRoutes({ "/analytics/incidents/record/r1": detail() }));
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" });
    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("הטקסט המלא של הטיקט")).toBeInTheDocument();
    expect(within(dialog).getByText("PostgreSQL")).toBeInTheDocument();
    expect(within(dialog).getByText("Atlas")).toBeInTheDocument();
    expect(within(dialog).getByText(/20 דק'/)).toBeInTheDocument();
    expect(api.to("/analytics/incidents/record/r1")).toHaveLength(1);
  });

  it("is not opened by following the number's link to ServiceNow", async () => {
    const user = userEvent.setup();
    const api = stubApi(ticketRoutes({ "/analytics/incidents/record/r1": detail() }));
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" });
    await user.click(within(table).getByRole("link", { name: "INC0010186" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.to("/analytics/incidents/record/r1")).toHaveLength(0);
  });

  it("says a time nobody recorded is not recorded, and never invents one", async () => {
    const user = userEvent.setup();
    stubApi(
      ticketRoutes({
        "/analytics/incidents/record/r1": detail({
          first_response_at: null,
          first_response_minutes: null,
          closed_at: null,
          service: null,
          project: null,
        }),
      }),
    );
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" });
    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));

    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("הטקסט המלא של הטיקט");
    expect(within(dialog).getAllByText("לא נרשם").length).toBeGreaterThanOrEqual(2);
  });
});

describe("Tickets: a bar opens its tickets", () => {
  it("sends the team's identity, the panel and the page's own filters", async () => {
    const user = userEvent.setup();
    const api = stubApi(
      ticketRoutes({
        "/analytics/incidents/bar-records": statusRecords({
          status_key: "handling",
          status_label: "Handling time",
          total: 4,
          records: [
            {
              ...team("Help Desk", HELP_DESK),
              sys_id: "b1",
              number: "INC0000777",
              short_description: "בקשה",
              impact: "low",
              impact_label: "Low",
              date: "2026-10-04T10:13:39Z",
              duration_seconds: 3 * 86400 + 4 * 3600,
            },
          ],
        }),
      }),
    );
    renderWithProviders(<App />, { route: "/statistics/incidents?impact=low,high" });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    await user.click(await card.findByRole("button", { name: /Help Desk: / }, LONG));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("INC0000777")).toBeInTheDocument();
    // What the bar measured, as days and hours.
    expect(within(dialog).getByText("3 ימים 4 ש׳")).toBeInTheDocument();
    const asked = params(api.to("/analytics/incidents/bar-records").slice(-1)[0] as string);
    expect(asked.get("panel")).toBe("handling");
    expect(asked.get("group")).toBe(HELP_DESK);
    expect(asked.getAll("impact")).toEqual(["low", "high"]);
    expect(asked.get("limit")).toBe("10");
  });

  it("opens the first-response bar on its own panel", async () => {
    const user = userEvent.setup();
    const api = stubApi(ticketRoutes({ "/analytics/incidents/bar-records": statusRecords() }));
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const card = within(
      await screen.findByRole("region", { name: "זמן תגובה ראשוני ממוצע לפי צוות" }),
    );
    await user.click(await card.findByRole("button", { name: /Network: / }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/analytics/incidents/bar-records")).not.toHaveLength(0));
    const asked = params(api.to("/analytics/incidents/bar-records").slice(-1)[0] as string);
    expect(asked.get("panel")).toBe("first_response");
  });

  it("writes the bar's value in the short unit, as the other charts do", async () => {
    stubApi(ticketRoutes());
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const chart = await card.findByRole("table", { name: "זמן טיפול ממוצע" });

    expect(chart).toHaveTextContent("ש׳ 42");
    expect(chart).not.toHaveTextContent("שעות");
  });
});

describe("Requests: a bar opens its requests", () => {
  const routes = (extra: Record<string, unknown> = {}) => ({
    "/ui-config": UI_CONFIG,
    "/analytics/requests/teams": TEAM_OPTIONS,
    "/analytics/requests/board": REQUEST_BOARD,
    "/analytics/requests/resources/object_storage": resource("object_storage", "TB"),
    "/analytics/requests/resources/block_storage": resource("block_storage", "TB"),
    "/analytics/requests/resources/memory": resource("memory", "GB"),
    "/analytics/requests/resources/cpu": resource("cpu", "GB"),
    ...extra,
  });

  it("sends the project's identity - and the resource - not its name", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes({ "/analytics/requests/bar-records": statusRecords() }));
    renderWithProviders(<App />, { route: "/statistics/requests?requester=supporters" });

    const card = within(await screen.findByRole("region", { name: /Object Storage הגבוה/ }));
    await card.findByRole("button", { name: /Data Lake:/ });
    await drawn();
    await user.click(await card.findByRole("button", { name: /Data Lake:/ }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/analytics/requests/bar-records")).not.toHaveLength(0));
    const asked = params(api.to("/analytics/requests/bar-records").slice(-1)[0] as string);
    expect(asked.get("resource")).toBe("object_storage");
    expect(asked.get("project")).toBe("p1");
    expect(asked.get("requester")).toBe("supporters");
  });

  it("opens the no-project bar as `none`", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes({ "/analytics/requests/bar-records": statusRecords() }));
    renderWithProviders(<App />, { route: "/statistics/requests" });

    const card = within(await screen.findByRole("region", { name: /Object Storage הגבוה/ }));
    await card.findByRole("button", { name: /ללא פרויקט:/ });
    await drawn();
    await user.click(await card.findByRole("button", { name: /ללא פרויקט:/ }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/analytics/requests/bar-records")).not.toHaveLength(0));
    expect(
      params(api.to("/analytics/requests/bar-records").slice(-1)[0] as string).get("project"),
    ).toBe("none");
  });

  it("opens a request in full from its row, with unknown told from no", async () => {
    const user = userEvent.setup();
    stubApi(
      routes({
        "/analytics/requests/record/q1": detail({
          kind: "request",
          sys_id: "q1",
          number: "RITM0010081",
          urgent: null,
          service: null,
          resources: [
            { key: "cpu", unit: "GB", value: 0 },
            { key: "memory", unit: "GB", value: null },
            { key: "object_storage", unit: "TB", value: 10 },
            { key: "block_storage", unit: "TB", value: null },
          ],
        }),
      }),
    );
    renderWithProviders(<App />, { route: "/statistics/requests" });

    const card = within(await screen.findByRole("region", { name: /Object Storage הגבוה/ }));
    const table = await card.findByRole("table", {
      name: "הבקשות הגדולות ביותר להגדלת הObject Storage",
    });
    // The request's name is not a column of these tables; the row opens from its project.
    await user.click(within(table).getByText("Data Lake"));

    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("הטקסט המלא של הטיקט");
    // The urgent answer is the SLA's, not a field of its own: the dialog does not draw it.
    expect(within(dialog).queryByText("קריאה דחופה לפרודקשן")).not.toBeInTheDocument();
    // Zero is zero; a resource nobody asked for says so; and neither is the other.
    expect(within(dialog).getByText("CPU").nextSibling).toHaveTextContent("0 GB");
    expect(within(dialog).getByText("Memory").nextSibling).toHaveTextContent("לא התבקש");
  });
});

describe("Problems: a nature segment opens that nature for that team", () => {
  it("sends the team, the panel and the nature's key", async () => {
    const user = userEvent.setup();
    const api = stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/problems/teams": TEAM_OPTIONS,
      "/analytics/problems/board": PROBLEM_BOARD,
      "/analytics/problems/resolution-duration": duration(),
      "/analytics/problems/investigation-duration": duration(),
      "/analytics/problems/nature": NATURE,
      "/analytics/problems/bar-records": statusRecords(),
    });
    renderWithProviders(<App />, { route: "/statistics/problems" });

    const card = within(await screen.findByRole("region", { name: "מהות התקלה לפי צוות" }));
    await drawn();
    await user.click(await card.findByRole("button", { name: /Network: כשל תשתית/ }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/analytics/problems/bar-records")).not.toHaveLength(0));
    const asked = params(api.to("/analytics/problems/bar-records").slice(-1)[0] as string);
    expect(asked.get("panel")).toBe("nature");
    expect(asked.get("nature")).toBe("infrastructure");
    expect(asked.get("group")).toBe(NATURE.teams[0]?.team_id);
  });
});

describe("Activities: a bar opens the completed activities behind it", () => {
  const APPLIED = {
    start: "2026-08-01T00:00:00+03:00",
    end: "2026-09-01T00:00:00+03:00",
    timezone: "Asia/Jerusalem",
  };
  const DELAY = {
    applied_range: APPLIED,
    axis_field: "db_actual_end_date",
    completed_only: true,
    completed_u_state: 3,
    team: null,
    unit: "seconds",
    teams: [
      { team: "Software", value: 7200, contributing_count: 4 },
      { team: "Network", value: 1800, contributing_count: 2 },
    ],
  };
  const TYPES = {
    applied_range: APPLIED,
    axis_field: "db_actual_end_date",
    completed_only: true,
    completed_u_state: 3,
    team: null,
    labels: ["שדרוג", "תחזוקה"],
    teams: [{ team: "Software", counts: { שדרוג: 1, תחזוקה: 3 }, total: 4 }],
  };
  const routes = () => ({
    "/ui-config": UI_CONFIG,
    "/changes/teams": { teams: ["Network", "Software"] },
    "/changes/lifecycle": {
      applied_range: APPLIED,
      axis_field: "start_date",
      team: null,
      statuses: [],
    },
    "/completed/delay-by-team": DELAY,
    "/completed/overrun-by-team": { ...DELAY, unit: "percent" },
    "/completed/top-delay": { ...DELAY, activities: [] },
    "/completed/top-overrun": { ...DELAY, activities: [] },
    "/completed/types-by-team": TYPES,
    "/completed/bar-records": statusRecords({ status_key: "delay", date_kind: "completed" }),
  });

  it("sends the team's stored name and the measure", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: "/statistics/changes/last-month?team=Network" });

    const card = within(await screen.findByRole("region", { name: "איחור ממוצע לפי צוות" }));
    await card.findByRole("button", { name: /Software:/ });
    await drawn();
    await user.click(await card.findByRole("button", { name: /Software:/ }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/completed/bar-records")).not.toHaveLength(0));
    const asked = params(api.to("/completed/bar-records").slice(-1)[0] as string);
    expect(asked.get("measure")).toBe("delay");
    expect(asked.get("group")).toBe("Software");
    expect(asked.get("team")).toBe("Network");
  });

  it("opens a type segment on that type", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: "/statistics/changes/last-month" });

    const card = within(await screen.findByRole("region", { name: "מהות הפעילות לפי צוות" }));
    await drawn();
    await user.click(await card.findByRole("button", { name: /Software: תחזוקה/ }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/completed/bar-records")).not.toHaveLength(0));
    const asked = params(api.to("/completed/bar-records").slice(-1)[0] as string);
    expect(asked.get("measure")).toBe("nature");
    expect(asked.get("change_type")).toBe("תחזוקה");
    expect(asked.get("group")).toBe("Software");
  });
});

describe("a name on a chart axis opens what its bar opens", () => {
  it("sends the same team, panel and filters from the Tickets axis label", async () => {
    const user = userEvent.setup();
    const api = stubApi(ticketRoutes({ "/analytics/incidents/bar-records": statusRecords() }));
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    await drawn();
    await user.click(await card.findByRole("button", { name: "Help Desk. פתיחת הרשומות" }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/analytics/incidents/bar-records")).not.toHaveLength(0));
    const asked = params(api.to("/analytics/incidents/bar-records").slice(-1)[0] as string);
    expect(asked.get("panel")).toBe("handling");
    expect(asked.get("group")).toBe(HELP_DESK);
  });

  it("opens a project whole list from its name on the Requests axis", async () => {
    const user = userEvent.setup();
    const api = stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/requests/teams": TEAM_OPTIONS,
      "/analytics/requests/board": REQUEST_BOARD,
      "/analytics/requests/resources/object_storage": resource("object_storage", "TB"),
      "/analytics/requests/resources/block_storage": resource("block_storage", "TB"),
      "/analytics/requests/resources/memory": resource("memory", "GB"),
      "/analytics/requests/resources/cpu": resource("cpu", "GB"),
      "/analytics/requests/bar-records": statusRecords(),
    });
    renderWithProviders(<App />, { route: "/statistics/requests" });

    const card = within(await screen.findByRole("region", { name: /Object Storage הגבוה/ }));
    await drawn();
    await user.click(await card.findByRole("button", { name: "Data Lake. פתיחת הרשומות" }, LONG));

    await screen.findByRole("dialog");
    await waitFor(() => expect(api.to("/analytics/requests/bar-records")).not.toHaveLength(0));
    expect(
      params(api.to("/analytics/requests/bar-records").slice(-1)[0] as string).get("project"),
    ).toBe("p1");
  });
});

describe("the SLA hint beside the filter", () => {
  it("shows every SLA yellow and red time on Tickets, on hover or focus", async () => {
    stubApi(ticketRoutes());
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const hint = await screen.findByRole("note", { name: "זמני תגובה ראשונה לפי SLA" });
    const table = within(hint.querySelector("table") as HTMLElement);

    for (const level of ["Low", "Normal", "High", "Urgent"]) {
      expect(table.getByRole("rowheader", { name: level })).toBeInTheDocument();
    }
    // Low turns yellow after 24 hours and Normal turns red after 24: the figure appears twice.
    expect(table.getAllByText("24 שעות")).toHaveLength(2);
    expect(table.getByText("48 שעות")).toBeInTheDocument();
    expect(table.getByText("15 דקות")).toBeInTheDocument();
    expect(table.getByText("30 דקות")).toBeInTheDocument();
  });

  it("lists only Normal and Urgent on Requests, with the same times", async () => {
    stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/requests/teams": TEAM_OPTIONS,
      "/analytics/requests/board": REQUEST_BOARD,
    });
    renderWithProviders(<App />, { route: "/statistics/requests" });

    const hint = await screen.findByRole("note", { name: "זמני תגובה ראשונה לפי SLA" });
    const table = within(hint.querySelector("table") as HTMLElement);

    expect(table.getByRole("rowheader", { name: "Normal" })).toBeInTheDocument();
    expect(table.getByRole("rowheader", { name: "Urgent" })).toBeInTheDocument();
    expect(table.queryByRole("rowheader", { name: "Low" })).not.toBeInTheDocument();
    expect(table.getByText("12 שעות")).toBeInTheDocument();
  });
});

describe("a first answer is coloured by what its SLA allows", () => {
  it("marks each ticket green, yellow or red in the first-response table", async () => {
    const base = duration().records[0] as Record<string, unknown>;
    stubApi(
      ticketRoutes({
        "/analytics/incidents/first-response": duration({
          teams: TEAMS_ONE,
          records: [
            { ...base, sys_id: "a1", number: "INC1", sla_state: "ok" },
            { ...base, sys_id: "a2", number: "INC2", sla_state: "warn" },
            { ...base, sys_id: "a3", number: "INC3", sla_state: "late" },
            { ...base, sys_id: "a4", number: "INC4", sla_state: null },
          ],
        }),
      }),
    );
    renderWithProviders(<App />, { route: "/statistics/incidents" });

    const table = await screen.findByRole("table", {
      name: "טיקטים עם זמן תגובה ראשוני הארוך ביותר",
    });

    const states = Array.from(table.querySelectorAll<HTMLElement>("tbody .ops-sla-value")).map(
      (cell) => cell.dataset.state,
    );
    expect(states).toEqual(["ok", "warn", "late", "none"]);
    // The column is called SLA, not Impact.
    expect(within(table).getByRole("columnheader", { name: "SLA" })).toBeInTheDocument();
  });
});

describe("a problem dialog", () => {
  it("shows its nature beside the AI mark, and neither created nor updated", async () => {
    const user = userEvent.setup();
    stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/problems/teams": TEAM_OPTIONS,
      "/analytics/problems/board": PROBLEM_BOARD,
      "/analytics/problems/resolution-duration": duration(),
      "/analytics/problems/investigation-duration": duration(),
      "/analytics/problems/nature": NATURE,
      "/analytics/problems/record/r1": detail({
        kind: "problem",
        nature_label: "כשל תשתית",
        service: "DNS",
      }),
    });
    renderWithProviders(<App />, { route: "/statistics/problems" });

    const card = within(await screen.findByRole("region", { name: "זמן ממוצע עד פתרון לפי צוות" }));
    const table = await card.findByRole("table", { name: /התקלות עם משך הטיפול הארוך ביותר/ });
    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));

    const dialog = await screen.findByRole("dialog");
    const section = await within(dialog).findByRole("region", { name: "מהות התקלה" });
    const field = section.querySelector<HTMLElement>('[data-field="problem_nature"]')!;
    expect(within(field).getByText("כשל תשתית")).toBeInTheDocument();
    expect(field.querySelector(".coord-ai")).not.toBeNull();
    expect(within(dialog).queryByText("נוצר")).not.toBeInTheDocument();
    expect(within(dialog).queryByText("עודכן")).not.toBeInTheDocument();
  });
});

describe("a segment's list wears the segment's colour", () => {
  const badge = () => document.querySelector<HTMLElement>(".ops-records__badge");

  it("colours the Problems nature list in that nature's colour, and a team's list not at all", async () => {
    const user = userEvent.setup();
    stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/problems/teams": TEAM_OPTIONS,
      "/analytics/problems/board": PROBLEM_BOARD,
      "/analytics/problems/resolution-duration": duration(),
      "/analytics/problems/investigation-duration": duration(),
      "/analytics/problems/nature": NATURE,
      "/analytics/problems/bar-records": statusRecords(),
    });
    renderWithProviders(<App />, { route: "/statistics/problems" });

    const card = within(await screen.findByRole("region", { name: "מהות התקלה לפי צוות" }));
    await drawn();
    await user.click(await card.findByRole("button", { name: /Network: כשל תשתית/ }, LONG));

    await screen.findByRole("dialog");
    // The infrastructure nature's own cyan (the one the activities' chart gives a type), with ink
    // dark enough to read on it.
    expect(badge()?.style.getPropertyValue("--badge")).toBe("#1dd5d2");
    expect(badge()?.style.getPropertyValue("--badge-ink")).toBe("#10203f");
  });
});
