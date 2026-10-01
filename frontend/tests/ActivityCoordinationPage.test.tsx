/**
 * The activity coordination page, rendered.
 *
 * What is pinned is what a person in the coordination meeting can see and do:
 * which buttons are selected, which dates the board asks for, that a team's
 * overlapping activities are all there and all the same colour, that a card
 * opens the record it belongs to, and that every failure says so instead of
 * looking like an empty result.
 *
 * `Date` alone is faked, to 3 September 2026 12:00 in Israel, so "next week" is
 * a known week and nothing else about timers changes.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { QueryClient } from "@tanstack/react-query";

import { App } from "@/App";
import { recordKey } from "@/api/coordination";
import { VIEW_LABELS } from "@/features/coordination/selection";
import { formatDuration } from "@/features/coordination/text";
import { NAV_ROUTES } from "@/navigation/routes";
import { ActivityCoordinationPage } from "@/pages/ActivityCoordinationPage";

import {
  SYS,
  file,
  formFields,
  recordPayload,
  row,
  section,
  sections,
  summary,
} from "./coordinationFixtures";
import { jsonResponse, renderWithProviders } from "./testUtils";

const NOW = new Date("2026-09-03T09:00:00Z");

function activity(n: number, title: string, team: string | null, start: string, end: string) {
  return {
    sys_id: SYS(n),
    number: `CHG00300${String(n).padStart(2, "0")}`,
    title,
    team,
    service: null,
    planned_start: start,
    planned_end: end,
    u_state: -3,
    state_label: "ממתין לביצוע",
    u_type: 0,
    type_label: "תיאום פעילות יחידתי",
    change_type: null,
    updated_at: null,
  };
}

/** Tuesday 8 September 2026, the Database overlap from the specification. */
const MONGO = activity(
  1,
  "MongoDB Upgrade",
  "Databases",
  "2026-09-08T04:00:00+00:00",
  "2026-09-08T16:00:00+00:00",
);
const POSTGRES = activity(
  2,
  "PostgreSQL Upgrade",
  "Databases",
  "2026-09-08T07:00:00+00:00",
  "2026-09-08T13:00:00+00:00",
);
const REDIS = activity(
  3,
  "Redis Maintenance",
  "Databases",
  "2026-09-08T08:30:00+00:00",
  "2026-09-08T11:15:00+00:00",
);
const CLOUD = activity(
  4,
  "Cloud Migration - Phase 2",
  "Cloud Platform",
  "2026-09-08T05:00:00+00:00",
  "2026-09-13T15:00:00+00:00",
);

const TEN_AT_ONCE = Array.from({ length: 10 }, (_, i) =>
  activity(
    20 + i,
    `Parallel ${i}`,
    `Team ${i}`,
    "2026-09-08T06:00:00+00:00",
    "2026-09-08T09:00:00+00:00",
  ),
);

function board(items: unknown[], extra: Record<string, unknown> = {}) {
  return {
    window: {
      start_date: "2026-09-06",
      end_date_exclusive: "2026-09-13",
      timezone: "Asia/Jerusalem",
      start: "2026-09-05T21:00:00+00:00",
      end: "2026-09-12T21:00:00+00:00",
    },
    items,
    total: items.length,
    coverage: "complete",
    excluded_states: [4],
    schedule_issues: [],
    schedule_issue_count: 0,
    as_of: "2026-09-03T08:00:00+00:00",
    ...extra,
  };
}

type Item = ReturnType<typeof activity>;

/** The record the server answers for a board item. */
function recordFor(item: Item, overrides: Record<string, unknown> = {}) {
  return recordPayload(item.sys_id, item.title, {
    summary: summary(item.sys_id, item.title, {
      team: item.team,
      planned_start: item.planned_start,
      planned_end: item.planned_end,
    }),
    ...overrides,
  });
}

/** One page of a section's own endpoint: the rows after the record's first ones. */
function relatedPage(key: string, rows: unknown[], total: number, offset: number) {
  return {
    key,
    table: `u_${key}`,
    state: "loaded",
    reason: null,
    parent_field: "u_change",
    relationship_source: "form_related_list",
    columns: [
      { name: "u_order", label: "Order", kind: "number" },
      { name: "u_subject", label: "Subject", kind: "text" },
    ],
    rows,
    total,
    offset,
    limit: 50,
  };
}

type Responder = (url: string) => Response | Promise<Response>;

let respond: Responder;
let fetchMock: ReturnType<typeof vi.fn>;

function defaultResponder(
  items: Item[] = [MONGO, POSTGRES, REDIS, CLOUD],
  overrides: (item: Item) => Record<string, unknown> = () => ({}),
): Responder {
  const byId = new Map(items.map((item) => [item.sys_id, item]));
  return (url) => {
    if (url.includes("/ui-config")) {
      return jsonResponse({
        timezone: "Asia/Jerusalem",
        servicenow_base_url: "https://example.service-now.com",
      });
    }
    if (url.includes("/activity-coordination/records")) {
      const ids = (new URL(url).searchParams.get("ids") ?? "").split(",");
      return jsonResponse({
        records: ids.flatMap((id) => {
          const item = byId.get(id);
          return item ? [recordFor(item, overrides(item))] : [];
        }),
        unknown: ids.filter((id) => !byId.has(id)),
      });
    }
    if (url.includes("/related/")) {
      const key = url.split("/related/")[1]!.split("?")[0]!;
      return jsonResponse(relatedPage(key, [], 0, 0));
    }
    if (url.includes("/activity-coordination/activities/")) {
      const sysId = url.split("/activities/")[1]!.split("?")[0]!;
      const item = byId.get(sysId);
      return item
        ? jsonResponse(recordFor(item, overrides(item)))
        : jsonResponse({ detail: "Activity not found" }, 404);
    }
    if (url.includes("/activity-coordination/activities")) return jsonResponse(board(items));
    return jsonResponse({}, 404);
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  respond = defaultResponder();
  fetchMock = vi.fn(async (input: unknown) => respond(String(input)));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function boardRequests(): URLSearchParams[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => /\/activity-coordination\/activities\?/.test(url))
    .map((url) => new URL(url).searchParams);
}

function pressed(group: string): string[] {
  const region = screen.getByRole("group", { name: new RegExp(group) });
  return within(region)
    .getAllByRole("button")
    .filter((button) => button.getAttribute("aria-pressed") === "true")
    .map((button) => button.textContent ?? "");
}

async function renderPageWithClient(route = "/coordination") {
  const user = userEvent.setup();
  const { queryClient } = renderWithProviders(<ActivityCoordinationPage />, { route });
  await screen.findByRole("group", { name: /שבועות לתיאום/ });
  return { user, queryClient };
}

async function renderPage(route = "/coordination") {
  return (await renderPageWithClient(route)).user;
}

/** The identity lists of every background request for records, in the order made. */
function recordRequests(): string[][] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => /\/activity-coordination\/records\?/.test(url))
    .map((url) => (new URL(url).searchParams.get("ids") ?? "").split(","));
}

/** Requests for one record on its own - what a click costs when nothing was preloaded. */
function singleReads(sysId: string): string[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => new RegExp(`/activity-coordination/activities/${sysId}(\\?|$)`).test(url));
}

describe("the route", () => {
  it("is a real page in the existing navigation, not a second destination", () => {
    const route = NAV_ROUTES.find((entry) => entry.path === "/coordination");
    expect(route?.implemented).toBe(true);
    expect(route?.usesTimeFilter).toBe(false);
  });

  it("renders inside the shared shell without the dashboard range control", async () => {
    renderWithProviders(<App />, { route: "/coordination" });
    await screen.findByRole("group", { name: /שבועות לתיאום/ });
    expect(screen.queryByRole("combobox", { name: "טווח זמן" })).not.toBeInTheDocument();
  });
});

describe("selecting weeks", () => {
  it("opens on next week only, asking for Sunday 6 to Saturday 12 September", async () => {
    await renderPage();
    expect(pressed("שבועות לתיאום")).toEqual(["שבוע הבא"]);
    expect(pressed("תצוגת לוח שנה")).toEqual([]);
    await waitFor(() => expect(boardRequests()).toHaveLength(1));
    const params = boardRequests()[0]!;
    expect([
      params.get("start_date"),
      params.get("end_date_exclusive"),
      params.get("timezone"),
    ]).toEqual(["2026-09-06", "2026-09-13", "Asia/Jerusalem"]);
    expect(screen.getByText("Sep 6, 2026 – Sep 12, 2026")).toBeInTheDocument();
  });

  it("extends to three consecutive weeks and asks for all 21 dates", async () => {
    const user = await renderPage();
    await user.click(screen.getByRole("button", { name: "שבוע +2" }));
    await user.click(screen.getByRole("button", { name: "שבוע +3" }));
    expect(pressed("שבועות לתיאום")).toEqual(["שבוע הבא", "שבוע +2", "שבוע +3"]);
    await waitFor(() => {
      const last = boardRequests().at(-1)!;
      expect([last.get("start_date"), last.get("end_date_exclusive")]).toEqual([
        "2026-09-06",
        "2026-09-27",
      ]);
    });
  });

  it("current and next, then +3, leaves only +3 - a gap is never filled", async () => {
    const user = await renderPage();
    await user.click(screen.getByRole("button", { name: "השבוע הנוכחי" }));
    expect(pressed("שבועות לתיאום")).toEqual(["השבוע הנוכחי", "שבוע הבא"]);
    await user.click(screen.getByRole("button", { name: "שבוע +3" }));
    expect(pressed("שבועות לתיאום")).toEqual(["שבוע +3"]);
  });

  it("the two families are never highlighted together", async () => {
    const user = await renderPage();
    await user.click(screen.getByRole("button", { name: VIEW_LABELS.day }));
    expect(pressed("שבועות לתיאום")).toEqual([]);
    expect(pressed("תצוגת לוח שנה")).toEqual([VIEW_LABELS.day]);
    // Today, in the application zone - the frozen clock's Thursday.
    expect(screen.getByText("יום חמישי, 3 בספטמבר 2026")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "שבוע +2" }));
    expect(pressed("תצוגת לוח שנה")).toEqual([]);
    expect(pressed("שבועות לתיאום")).toEqual(["שבוע +2"]);
  });

  it("calendar arrows move by the selected period", async () => {
    const user = await renderPage("/coordination?time=calendar&view=day&date=2026-09-08");
    await user.click(screen.getByRole("button", { name: "היום הבא" }));
    expect(screen.getByText("יום רביעי, 9 בספטמבר 2026")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "היום הקודם" }));
    await user.click(screen.getByRole("button", { name: "היום הקודם" }));
    expect(screen.getByText("יום שני, 7 בספטמבר 2026")).toBeInTheDocument();
  });

  it.each([
    ["day", "היום הבא", "היום הקודם"],
    ["week", "השבוע הבא", "השבוע הקודם"],
    ["month", "החודש הבא", "החודש הקודם"],
  ] as const)(
    "%s: lit on the current period, dark after stepping away, lit again on return",
    async (view, next, previous) => {
      const user = await renderPage();
      await user.click(screen.getByRole("button", { name: VIEW_LABELS[view] }));
      expect(pressed("תצוגת לוח שנה")).toEqual([VIEW_LABELS[view]]);
      await user.click(screen.getByRole("button", { name: next }));
      expect(pressed("תצוגת לוח שנה")).toEqual([]);
      expect(pressed("שבועות לתיאום")).toEqual([]);
      await user.click(screen.getByRole("button", { name: previous }));
      expect(pressed("תצוגת לוח שנה")).toEqual([VIEW_LABELS[view]]);
    },
  );

  it("a week header on the board selects that week alone", async () => {
    const user = await renderPage("/coordination?time=presets&from=0&to=3");
    await user.click(screen.getByRole("button", { name: /^השבוע הנוכחי \(/ }));
    expect(pressed("שבועות לתיאום")).toEqual(["השבוע הנוכחי"]);
    expect(pressed("תצוגת לוח שנה")).toEqual([]);
  });

  it("a date header shows that day, and lights nothing unless it is today", async () => {
    const user = await renderPage();
    await user.click(await screen.findByRole("button", { name: "שלישי 8/9" }));
    expect(screen.getByText("יום שלישי, 8 בספטמבר 2026")).toBeInTheDocument();
    expect(pressed("תצוגת לוח שנה")).toEqual([]);
    expect(pressed("שבועות לתיאום")).toEqual([]);
  });

  it("the date header that is today lights היום", async () => {
    const user = await renderPage("/coordination?time=presets&from=0&to=0");
    await user.click(await screen.findByRole("button", { name: "חמישי 3/9" }));
    expect(pressed("תצוגת לוח שנה")).toEqual([VIEW_LABELS.day]);
  });

  it("an impossible address falls back to next week", async () => {
    await renderPage("/coordination?time=presets&from=3&to=0");
    expect(pressed("שבועות לתיאום")).toEqual(["שבוע הבא"]);
  });
});

describe("the board", () => {
  it("shows every overlapping Database activity, each once, all the same colour", async () => {
    await renderPage();
    const band = await screen.findByRole("group", { name: "צוות Databases" });
    const cards = within(band).getAllByRole("button");
    expect(cards.map((card) => card.textContent)).toEqual(
      expect.arrayContaining([
        expect.stringContaining("MongoDB Upgrade"),
        expect.stringContaining("PostgreSQL Upgrade"),
        expect.stringContaining("Redis Maintenance"),
      ]),
    );
    expect(cards).toHaveLength(3);
    expect(new Set(cards.map((card) => card.dataset.palette))).toEqual(new Set(["green"]));
    // Three simultaneous same-team cards take three lanes.
    expect(new Set(cards.map((card) => card.style.gridRow)).size).toBe(3);
    expect(within(band).getByText("07:00 - 19:00")).toBeInTheDocument();
  });

  it("a multi-day activity spans its dates as one card", async () => {
    await renderPage();
    const band = await screen.findByRole("group", { name: "צוות Cloud Platform" });
    const card = within(band).getByRole("button");
    // Tuesday 8 through Sunday 13 - clipped at Saturday, the board's last date.
    expect(card.style.gridColumn).toBe("3 / 8");
    expect(card.getAttribute("aria-label")).toContain("נמשכת אחרי הטווח המוצג");
    expect(within(card).getByText("8/9 08:00 - 13/9 18:00")).toBeInTheDocument();
  });

  it("ten simultaneous activities are ten reachable cards in the day view", async () => {
    respond = defaultResponder(TEN_AT_ONCE);
    await renderPage("/coordination?time=calendar&view=day&date=2026-09-08");
    const day = await screen.findByRole("region", { name: "לוח פעילויות יומי" });
    await waitFor(() => expect(within(day).getAllByRole("button")).toHaveLength(10));
    const lefts = within(day)
      .getAllByRole("button")
      .map((card) => card.style.right);
    expect(new Set(lefts).size).toBe(10);
  });

  it("a month keeps a dense date whole - no '+N more'", async () => {
    respond = defaultResponder(TEN_AT_ONCE);
    await renderPage("/coordination?time=calendar&view=month&date=2026-09-08");
    const month = await screen.findByRole("region", { name: "לוח פעילויות חודשי" });
    await waitFor(() => expect(within(month).getAllByRole("button")).toHaveLength(10));
    expect(within(month).queryByText(/\+\d+ נוספ/)).not.toBeInTheDocument();
  });

  it("an empty window is an empty board, not a failure", async () => {
    respond = defaultResponder([]);
    await renderPage();
    expect(await screen.findByText("אין פעילויות בטווח התאריכים שנבחר")).toBeInTheDocument();
  });

  it("a failed load is an error with a retry, never an empty board", async () => {
    const good = defaultResponder();
    respond = (url) =>
      url.includes("/activity-coordination/activities?")
        ? jsonResponse({ detail: "down" }, 503)
        : good(url);
    const user = await renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("טעינת הפעילויות נכשלה");
    expect(screen.queryByText("אין פעילויות בטווח התאריכים שנבחר")).not.toBeInTheDocument();
    respond = good;
    await user.click(screen.getByRole("button", { name: "נסה שוב" }));
    expect(await screen.findByRole("group", { name: "צוות Databases" })).toBeInTheDocument();
  });

  it("a slow answer for the previous window never paints the new one", async () => {
    let releaseFirst: () => void = () => {};
    const good = defaultResponder();
    let calls = 0;
    respond = (url) => {
      if (url.includes("/activity-coordination/activities?")) {
        calls += 1;
        if (calls === 1) {
          return new Promise<Response>((resolve) => {
            releaseFirst = () => resolve(jsonResponse(board([MONGO])));
          });
        }
        return jsonResponse(board([REDIS]));
      }
      return good(url);
    };
    const user = await renderPage();
    await user.click(screen.getByRole("button", { name: "שבוע +2" }));
    expect(await screen.findByText("Redis Maintenance")).toBeInTheDocument();
    await act(async () => releaseFirst());
    expect(screen.queryByText("MongoDB Upgrade")).not.toBeInTheDocument();
  });

  it("says when some activities have no drawable schedule", async () => {
    const good = defaultResponder();
    respond = (url) =>
      url.includes("/activity-coordination/activities?")
        ? jsonResponse(
            board([], {
              schedule_issue_count: 1,
              schedule_issues: [
                {
                  sys_id: SYS(9),
                  number: "CHG0030099",
                  title: "No end",
                  team: null,
                  problem: "missing",
                  planned_start: "2026-09-08T06:00:00+00:00",
                  planned_end: null,
                },
              ],
            }),
          )
        : good(url);
    await renderPage();
    expect(await screen.findByText("לחלק מהפעילויות חסר תזמון תקין (1)")).toBeInTheDocument();
  });
});

describe("the spotlight", () => {
  const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve(null)));

  // jsdom has no PointerEvent, so without one the pointer's position and type
  // never reach the handler. A MouseEvent carrying `pointerType` is what a
  // browser delivers for the purposes of this layer.
  beforeEach(() => {
    class TestPointerEvent extends MouseEvent {
      readonly pointerType: string;
      constructor(type: string, init: PointerEventInit = {}) {
        super(type, init);
        this.pointerType = init.pointerType ?? "mouse";
      }
    }
    vi.stubGlobal("PointerEvent", TestPointerEvent);
  });

  it("follows a mouse over the board and leaves with it", async () => {
    await renderPage();
    const board = await screen.findByRole("region", { name: "לוח פעילויות לפי צוות" });
    const layer = board.parentElement!;
    expect(layer).toHaveClass("coord-spotlight");

    fireEvent.pointerMove(layer, { clientX: 120, clientY: 80, pointerType: "mouse" });
    await waitFor(() => expect(layer.dataset.spotlight).toBe("on"));
    expect(layer.style.getPropertyValue("--spot-x")).toBe("120px");
    expect(layer.style.getPropertyValue("--spot-y")).toBe("80px");

    fireEvent.pointerLeave(layer);
    expect(layer.dataset.spotlight).toBeUndefined();
  });

  it("ignores touch, where a glow would sit under the finger", async () => {
    await renderPage();
    const board = await screen.findByRole("region", { name: "לוח פעילויות לפי צוות" });
    const layer = board.parentElement!;
    fireEvent.pointerMove(layer, { clientX: 50, clientY: 50, pointerType: "touch" });
    await nextFrame();
    expect(layer.dataset.spotlight).toBeUndefined();
  });

  it("is the same layer in every view", async () => {
    await renderPage("/coordination?time=calendar&view=month&date=2026-09-08");
    const month = await screen.findByRole("region", { name: "לוח פעילויות חודשי" });
    expect(month.parentElement).toHaveClass("coord-spotlight");
  });
});

describe("the record", () => {
  async function openCloudMigration() {
    const user = await renderPage();
    const band = await screen.findByRole("group", { name: "צוות Cloud Platform" });
    const card = within(band).getByRole("button");
    await user.click(card);
    const dialog = await screen.findByRole("dialog");
    return { user, card, dialog };
  }

  const fieldsOf = (dialog: HTMLElement) =>
    within(dialog).getByRole("region", { name: "פרטי הפעילות" });
  const valueOf = (fields: HTMLElement, name: string) =>
    fields.querySelector(`[data-field="${name}"] dd, [data-field="${name}"] p`)?.textContent;

  it("opens a centred modal for the clicked record, with focus inside", async () => {
    const { dialog } = await openCloudMigration();
    expect(
      await within(dialog).findByRole("heading", { name: "Cloud Migration - Phase 2", level: 2 }),
    ).toHaveFocus();
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getByText("Move the workloads")).toBeInTheDocument();
  });

  it("shows the eleven named fields, each under the instance's own label, in form order", async () => {
    const { dialog } = await openCloudMigration();
    const fields = fieldsOf(dialog);

    // The facts in a grid, then the two long texts: form order within each.
    expect(
      [...fields.querySelectorAll("[data-field]")].map((el) => el.getAttribute("data-field")),
    ).toEqual([
      "number",
      "assignment_group",
      "business_service",
      "cmdb_ci",
      "u_state",
      "u_type",
      "start_date",
      "u_duration",
      "end_date",
      "short_description",
      "description",
    ]);
    for (const label of [
      "Number",
      "Assignment group",
      "Service",
      "Configuration item",
      "Short description",
      "Description",
      "סטטוס פעילות",
      "סוג פעילות",
      "Planned start date",
      "משך מתוכנן",
      "Planned end date",
    ]) {
      expect(within(fields).getByText(label)).toBeInTheDocument();
    }
  });

  it("shows each value as a person reads it - dates in the application zone, a duration", async () => {
    const { dialog } = await openCloudMigration();
    const fields = fieldsOf(dialog);

    expect(valueOf(fields, "number")).toBe("CHG0030061");
    expect(valueOf(fields, "assignment_group")).toBe("Cloud Platform");
    expect(valueOf(fields, "business_service")).toBe("Cloud Migration");
    expect(valueOf(fields, "u_state")).toBe("ממתין לביצוע");
    expect(valueOf(fields, "u_type")).toBe("תיאום פעילות יחידתי");
    expect(valueOf(fields, "start_date")).toBe("10.09.2026 09:00");
    expect(valueOf(fields, "u_duration")).toBe(formatDuration(21_600));
    expect(valueOf(fields, "end_date")).toBe("10.09.2026 15:00");
    expect(valueOf(fields, "short_description")).toBe("Cloud Migration - Phase 2");
    expect(valueOf(fields, "description")).toBe("Move the workloads");
  });

  it("says a field the source holds nothing in is empty rather than leaving it blank", async () => {
    const { dialog } = await openCloudMigration();

    expect(valueOf(fieldsOf(dialog), "cmdb_ci")).toBe("לא הוזן");
  });

  it("shows only the fields it was given: one the instance lacks is absent, not empty", async () => {
    respond = defaultResponder(undefined, () => ({
      form: {
        state: "loaded",
        fields: formFields().filter((entry) => entry.name !== "cmdb_ci"),
        schedule_changed: false,
        fetched_at: null,
      },
    }));
    const { dialog } = await openCloudMigration();
    const fields = fieldsOf(dialog);

    expect(fields.querySelector('[data-field="cmdb_ci"]')).toBeNull();
    expect(within(fields).queryByText("Configuration item")).not.toBeInTheDocument();
    expect(fields.querySelectorAll("[data-field]")).toHaveLength(10);
  });

  it("colours the state like the board does, from the value and not the words", async () => {
    const { dialog } = await openCloudMigration();

    expect(fieldsOf(dialog).querySelector('[data-field="u_state"] .coord-state')).toHaveClass(
      "coord-state--waiting",
    );
  });

  it("shows all six related sections, each in its own truthful state", async () => {
    const { dialog } = await openCloudMigration();
    const part = (key: string) =>
      within(dialog).getByRole("region", { name: new RegExp(`section ${key}(?![_a-z])`) });

    expect(within(part("execution")).getByText("Deploy")).toBeInTheDocument();
    expect(within(part("execution")).getByRole("table")).toBeInTheDocument();
    expect(within(part("rollback")).getByText("אין רשומות קשורות")).toBeInTheDocument();
    expect(within(part("risk")).getByText("אין הרשאה להצגת המידע")).toBeInTheDocument();
    expect(
      within(part("participants")).getByText("הטבלה אינה קיימת במופע ServiceNow המחובר"),
    ).toBeInTheDocument();
    // A failed section fails alone, with its own retry.
    expect(within(part("preparations")).getByRole("alert")).toHaveTextContent("לא ניתן לטעון כעת");
    expect(
      within(part("preparations")).getByRole("button", { name: "נסה שוב" }),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByRole("region", { name: /section / })).toHaveLength(6);
  });

  it("a failed section's retry reads the record again, and the section comes back", async () => {
    const good = defaultResponder();
    let retried = false;
    respond = (url) =>
      retried && new RegExp(`/activities/${SYS(4)}(\\?|$)`).test(url)
        ? jsonResponse(
            recordFor(CLOUD, {
              sections: sections({
                preparations: section("preparations", "loaded", [
                  row("p1", 1, "Prepare the network"),
                ]),
              }),
            }),
          )
        : good(url);
    const { user, dialog } = await openCloudMigration();
    const preparations = () => within(dialog).getByRole("region", { name: /section preparations/ });

    retried = true;
    await user.click(within(preparations()).getByRole("button", { name: "נסה שוב" }));

    expect(await within(preparations()).findByText("Prepare the network")).toBeInTheDocument();
    expect(within(preparations()).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("links to the record in ServiceNow by sys_id", async () => {
    const { dialog } = await openCloudMigration();
    const link = within(dialog).getByRole("link", { name: /פתיחת הפעילות ב־ServiceNow/ });
    expect(link).toHaveAttribute(
      "href",
      `https://example.service-now.com/change_request.do?sys_id=${SYS(4)}`,
    );
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("says how fresh the ServiceNow data is, in the application zone", async () => {
    const { dialog } = await openCloudMigration();

    expect(within(dialog).getByText(/נתוני ServiceNow נכון ל-/)).toHaveTextContent(
      "03.09.2026 11:59",
    );
  });

  it("Escape closes it and returns focus to the card", async () => {
    const { user, card } = await openCloudMigration();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(card).toHaveFocus();
  });

  it("the board is inert behind it", async () => {
    const root = document.createElement("div");
    root.id = "root";
    document.body.appendChild(root);
    try {
      await openCloudMigration();
      expect(root.inert).toBe(true);
    } finally {
      root.remove();
    }
  });

  it("opens straight from a shared link", async () => {
    await renderPage(`/coordination?activity=${SYS(4)}`);
    const dialog = await screen.findByRole("dialog");
    expect(
      await within(dialog).findByRole("heading", { name: "Cloud Migration - Phase 2" }),
    ).toBeInTheDocument();
  });

  it("a record with no ServiceNow instance configured says so rather than linking nowhere", async () => {
    const good = defaultResponder();
    respond = (url) =>
      url.includes("/ui-config")
        ? jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null })
        : good(url);
    await renderPage(`/coordination?activity=${SYS(4)}`);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByRole("link")).not.toBeInTheDocument();
    expect(within(dialog).getByText(/קישור ל-ServiceNow אינו זמין/)).toBeInTheDocument();
  });

  it("a record that does not exist says so, with a way to try again", async () => {
    await renderPage(`/coordination?activity=${SYS(99)}`);
    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("הפעילות אינה זמינה עוד");
    expect(within(dialog).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
  });

  describe("when the form cannot be read", () => {
    const unread = (state: string) => ({
      form: { state, fields: [], schedule_changed: false, fetched_at: null },
    });

    it("says so and shows the mirror's copy, under the same labels", async () => {
      respond = defaultResponder(undefined, () => unread("not_configured"));
      const { dialog } = await openCloudMigration();
      const fields = fieldsOf(dialog);

      expect(
        within(dialog).getByText(
          "חיבור ל-ServiceNow לא הוגדר, ולכן מוצג רק הסיכום השמור ב-CloudVision.",
        ),
      ).toBeInTheDocument();
      expect(valueOf(fields, "number")).toBe("CHG0030061");
      expect(valueOf(fields, "assignment_group")).toBe("Cloud Platform");
      expect(valueOf(fields, "u_state")).toBe("ממתין לביצוע");
      // The mirror's own planned start: the board's card for it, in the application zone.
      expect(valueOf(fields, "start_date")).toBe("08.09.2026 08:00");
      expect(within(fields).getByText("Planned start date")).toBeInTheDocument();
    });

    it("does not invent what the mirror does not hold", async () => {
      respond = defaultResponder(undefined, () => unread("forbidden"));
      const { dialog } = await openCloudMigration();
      const fields = fieldsOf(dialog);

      expect(fields.querySelector('[data-field="cmdb_ci"]')).toBeNull();
      expect(fields.querySelector('[data-field="description"]')).toBeNull();
    });

    const note = (dialog: HTMLElement) => dialog.querySelector(".coord-note") as HTMLElement;

    it("offers a retry for a failure, which reads the record again", async () => {
      respond = defaultResponder(undefined, () => unread("error"));
      const { user, dialog } = await openCloudMigration();
      expect(note(dialog)).toHaveAttribute("role", "alert");
      expect(note(dialog)).toHaveTextContent("לא ניתן לטעון כעת את פרטי הטופס מ-ServiceNow");

      respond = defaultResponder();
      await user.click(within(note(dialog)).getByRole("button", { name: "נסה שוב" }));

      await waitFor(() => expect(note(dialog)).toBeNull());
      expect(within(dialog).getByText("Move the workloads")).toBeInTheDocument();
    });

    it("offers none for a refusal: asking again would be refused again", async () => {
      respond = defaultResponder(undefined, () => unread("forbidden"));
      const { dialog } = await openCloudMigration();

      expect(within(note(dialog)).getByText(/אין הרשאה להצגת המידע/)).toBeInTheDocument();
      expect(within(note(dialog)).queryByRole("button")).not.toBeInTheDocument();
    });
  });

  it("says when the activity was rescheduled after the last synchronisation", async () => {
    respond = defaultResponder(undefined, () => ({
      form: { state: "loaded", fields: formFields(), schedule_changed: true, fetched_at: null },
    }));
    const { dialog } = await openCloudMigration();

    expect(within(dialog).getByRole("note")).toHaveTextContent("מועדי הפעילות עודכנו ב-ServiceNow");
  });

  describe("the top of the record", () => {
    it("holds the approval's controls and the field-names choice in one slim row", async () => {
      const { dialog } = await openCloudMigration();
      const bar = dialog.querySelector(".coord-record-bar") as HTMLElement;

      expect(bar).not.toBeNull();
      expect([...bar.children].map((child) => child.className)).toEqual([
        expect.stringContaining("coord-approval"),
        expect.stringContaining("coord-names-toggle"),
      ]);
      // The approval is a button, not a panel with a stamp and a paragraph.
      expect(bar.querySelector(".coord-approval__stamp")).toBeNull();
      expect(within(bar).getAllByRole("button")).toHaveLength(1);
    });
  });
});

describe("show field names", () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => window.localStorage.clear());

  async function open(sysId = CLOUD.sys_id) {
    const user = await renderPage(`/coordination?activity=${sysId}`);
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("region", { name: "פרטי הפעילות" });
    return { user, dialog };
  }

  const toggle = (dialog: HTMLElement) =>
    within(dialog).getByRole("checkbox", { name: /הצג field_name/ });
  const names = (dialog: HTMLElement) =>
    [...dialog.querySelectorAll(".coord-tech")].map((element) => element.textContent);

  it("is off at first: the labels alone", async () => {
    const { dialog } = await open();

    expect(toggle(dialog)).not.toBeChecked();
    expect(names(dialog)).toEqual([]);
  });

  it("shows the real ServiceNow name beside every field and column when it is on", async () => {
    const { user, dialog } = await open();

    await user.click(toggle(dialog));

    expect(toggle(dialog)).toBeChecked();
    expect(names(dialog)).toEqual(
      expect.arrayContaining([
        "number",
        "assignment_group",
        "business_service",
        "cmdb_ci",
        "short_description",
        "description",
        "u_state",
        "u_type",
        "start_date",
        "u_duration",
        "end_date",
        // The columns of a related table that loaded.
        "u_order",
        "u_subject",
      ]),
    );
    // The label is still there: the name is beside it, not instead of it.
    expect(within(fieldsRegion(dialog)).getByText("Assignment group")).toBeInTheDocument();
  });

  const fieldsRegion = (dialog: HTMLElement) =>
    within(dialog).getByRole("region", { name: "פרטי הפעילות" });

  it("shows the technical name of a file column too", async () => {
    respond = defaultResponder(undefined, () => ({
      attachments: {
        state: "loaded",
        groups: [{ field: "u_previous_a", label: "תחקירים קודמים", files: [] }],
      },
    }));
    const { user, dialog } = await open();

    await user.click(toggle(dialog));

    expect(names(dialog)).toContain("u_previous_a");
  });

  it("goes away again when it is switched off", async () => {
    const { user, dialog } = await open();
    await user.click(toggle(dialog));
    await user.click(toggle(dialog));

    expect(toggle(dialog)).not.toBeChecked();
    expect(names(dialog)).toEqual([]);
  });

  it("is kept for the next record, which opens as the last one was left", async () => {
    const { user, dialog } = await open();
    await user.click(toggle(dialog));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(await screen.findByRole("button", { name: /MongoDB Upgrade/ }));
    const next = await screen.findByRole("dialog");
    await within(next).findByRole("region", { name: "פרטי הפעילות" });

    expect(toggle(next)).toBeChecked();
    expect(names(next).length).toBeGreaterThan(0);
  });

  it("still works when the browser will not store it", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const { user, dialog } = await open();

    expect(toggle(dialog)).not.toBeChecked();
    await user.click(toggle(dialog));

    expect(toggle(dialog)).toBeChecked();
    expect(names(dialog).length).toBeGreaterThan(0);
  });
});

describe("a record's files", () => {
  const CHANGE_FILE = SYS(90);
  const PICTURE = SYS(91);
  const LOOSE = SYS(92);

  function withAttachments(attachments: Record<string, unknown>) {
    respond = defaultResponder(undefined, () => ({ attachments }));
  }

  async function open() {
    const user = await renderPage(`/coordination?activity=${CLOUD.sys_id}`);
    const dialog = await screen.findByRole("dialog");
    const files = await within(dialog).findByRole("region", { name: /^קבצים/ });
    return { user, dialog, files };
  }

  const url = (sysId: string, query = "") =>
    new RegExp(`/activity-coordination/attachments/${sysId}/file${query}$`);

  it("lists the file column's file by name, size, uploader and date", async () => {
    withAttachments({
      state: "loaded",
      groups: [
        {
          field: "u_previous_a",
          label: "תחקירים קודמים",
          files: [file(CHANGE_FILE, "perfect.txt")],
        },
        { field: "u_previous_b", label: "תחקירים קודמים 2", files: [] },
      ],
    });
    const { files } = await open();

    expect(within(files).getByText("תחקירים קודמים")).toBeInTheDocument();
    const link = within(files).getByRole("link", { name: "perfect.txt" });
    expect(link.getAttribute("href")).toMatch(url(CHANGE_FILE));
    expect(within(files).getByText("1.5 KB · harel · 02.09.2026 11:15")).toBeInTheDocument();
    expect(files).toHaveTextContent("1 קובץ");
  });

  it("says a column nothing was uploaded to is empty - a statement, not an absence", async () => {
    withAttachments({
      state: "loaded",
      groups: [{ field: "u_previous_b", label: "תחקירים קודמים 2", files: [] }],
    });
    const { files } = await open();

    expect(within(files).getByText("תחקירים קודמים 2")).toBeInTheDocument();
    expect(within(files).getByText("לא הועלה קובץ")).toBeInTheDocument();
  });

  it("downloads an ordinary file and opens only a picture in place", async () => {
    withAttachments({
      state: "loaded",
      groups: [
        {
          field: null,
          label: "קבצים מצורפים",
          files: [
            file(LOOSE, "notes.docx"),
            file(PICTURE, "diagram.png", { content_type: "image/png", is_image: true }),
          ],
        },
      ],
    });
    const { files } = await open();

    // An ordinary file is asked for as it is - no "in place" - and is a download.
    const notes = within(files).getByRole("link", { name: "notes.docx" });
    expect(notes).toHaveAttribute("download");
    expect(notes.getAttribute("href")).toMatch(url(LOOSE));

    // A picture opens in place, from its name and from its preview; its own
    // download button asks for the file as it is.
    for (const name of ["diagram.png", "פתיחת התמונה diagram.png"]) {
      expect(within(files).getByRole("link", { name }).getAttribute("href")).toMatch(
        url(PICTURE, "\\?inline=true"),
      );
    }
    const download = within(files).getByRole("link", { name: "הורדת diagram.png" });
    expect(download.getAttribute("href")).toMatch(url(PICTURE));
    const preview = within(files).getByRole("img", { name: "diagram.png" });
    expect(preview.getAttribute("src")).toMatch(url(PICTURE, "\\?inline=true"));
    expect(preview).toHaveAttribute("loading", "lazy");
  });

  it("opens every file in a tab of its own, so a refused file never replaces the record", async () => {
    withAttachments({
      state: "loaded",
      groups: [
        {
          field: null,
          label: "קבצים מצורפים",
          files: [
            file(LOOSE, "notes.docx"),
            file(PICTURE, "diagram.png", { content_type: "image/png", is_image: true }),
          ],
        },
      ],
    });
    const { files } = await open();

    const links = [...files.querySelectorAll("a")];
    expect(links).toHaveLength(5);
    for (const link of links) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
  });

  it("falls back to an icon when a preview cannot be loaded", async () => {
    withAttachments({
      state: "loaded",
      groups: [
        {
          field: null,
          label: "קבצים מצורפים",
          files: [file(PICTURE, "diagram.png", { content_type: "image/png", is_image: true })],
        },
      ],
    });
    const { files } = await open();

    fireEvent.error(within(files).getByRole("img", { name: "diagram.png" }));

    expect(within(files).queryByRole("img", { name: "diagram.png" })).not.toBeInTheDocument();
    expect(files.querySelector(".coord-file__icon")).not.toBeNull();
    // The name is still a link: the file can be opened without its thumbnail.
    expect(within(files).getAllByRole("link", { name: /diagram\.png/ }).length).toBeGreaterThan(0);
  });

  it("only ever links to this server, never to ServiceNow", async () => {
    withAttachments({
      state: "loaded",
      groups: [
        {
          field: "u_previous_a",
          label: "תחקירים קודמים",
          files: [file(CHANGE_FILE, "perfect.txt"), file(PICTURE, "a.png", { is_image: true })],
        },
      ],
    });
    const { files } = await open();

    const hrefs = [...files.querySelectorAll("a")].map((link) => link.getAttribute("href"));
    expect(hrefs.length).toBeGreaterThan(0);
    for (const href of hrefs) {
      expect(href).toMatch(/\/activity-coordination\/attachments\/[0-9a-f]{32}\/file/);
      expect(href).not.toMatch(/service-now/i);
    }
  });

  it("says plainly when the activity has no files at all", async () => {
    withAttachments({ state: "loaded", groups: [] });
    const { files } = await open();

    expect(within(files).getByText("אין קבצים מצורפים לפעילות")).toBeInTheDocument();
  });

  it("says why the files are missing, and offers a retry only for a failure", async () => {
    withAttachments({ state: "forbidden", groups: [] });
    const first = await open();
    expect(within(first.files).getByText("אין הרשאה להצגת הקבצים")).toBeInTheDocument();
    expect(within(first.files).queryByRole("button", { name: "נסה שוב" })).not.toBeInTheDocument();
  });

  it("a failed file list fails alone: the fields and the tables are whole", async () => {
    withAttachments({ state: "error", groups: [] });
    const { user, dialog, files } = await open();

    expect(within(files).getByRole("alert")).toHaveTextContent("לא ניתן לטעון כעת את הקבצים");
    expect(within(dialog).getByText("Move the workloads")).toBeInTheDocument();
    expect(within(dialog).getByText("Deploy")).toBeInTheDocument();

    withAttachments({
      state: "loaded",
      groups: [{ field: null, label: "קבצים מצורפים", files: [file(LOOSE, "late.txt")] }],
    });
    await user.click(within(files).getByRole("button", { name: "נסה שוב" }));
    expect(await within(dialog).findByRole("link", { name: "late.txt" })).toBeInTheDocument();
  });
});

describe("more rows of a section", () => {
  const FIRST = Array.from({ length: 50 }, (_, i) => row(`r${i + 1}`, i + 1, `Step ${i + 1}`));
  const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) =>
      row(`r${from + i + 1}`, from + i + 1, `Step ${from + i + 1}`),
    );

  function install() {
    const good = defaultResponder(undefined, () => ({
      sections: sections({
        execution: section("execution", "loaded", FIRST, { total: 120, has_more: true }),
      }),
    }));
    respond = (url) => {
      if (url.includes("/related/execution")) {
        const offset = Number(new URL(url).searchParams.get("offset"));
        return jsonResponse(
          relatedPage("execution", page(offset, Math.min(50, 120 - offset)), 120, offset),
        );
      }
      return good(url);
    };
  }

  const relatedRequests = () =>
    fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/related/"));

  async function open() {
    const user = await renderPage(`/coordination?activity=${CLOUD.sys_id}`);
    const dialog = await screen.findByRole("dialog");
    const execution = await within(dialog).findByRole("region", { name: /section execution/ });
    return { user, execution };
  }

  it("says how many exist when the first rows are not all of them", async () => {
    install();
    const { execution } = await open();

    expect(within(execution).getByText("מוצגות 50 מתוך 120 שורות")).toBeInTheDocument();
    expect(within(execution).getByRole("button", { name: "טען עוד" })).toBeInTheDocument();
    // The first rows came with the record: nothing else was asked for them.
    expect(relatedRequests()).toEqual([]);
  });

  it("asks for the rows that follow the first ones, then the next, until there are none", async () => {
    install();
    const { user, execution } = await open();

    await user.click(within(execution).getByRole("button", { name: "טען עוד" }));
    expect(await within(execution).findByText("מוצגות 100 מתוך 120 שורות")).toBeInTheDocument();
    await user.click(within(execution).getByRole("button", { name: "טען עוד" }));
    expect(await within(execution).findByText("120 שורות")).toBeInTheDocument();

    expect(within(execution).queryByRole("button", { name: "טען עוד" })).not.toBeInTheDocument();
    expect(relatedRequests().map((url) => new URL(url).searchParams.get("offset"))).toEqual([
      "50",
      "100",
    ]);
    expect(within(execution).getAllByRole("row")).toHaveLength(121);
  });

  it("shows each row once even if the table shifted under the reader", async () => {
    const good = defaultResponder(undefined, () => ({
      sections: sections({
        execution: section("execution", "loaded", FIRST, { total: 60, has_more: true }),
      }),
    }));
    respond = (url) =>
      url.includes("/related/execution")
        ? // The next page repeats the last two rows: something was inserted above them.
          jsonResponse(relatedPage("execution", page(48, 12), 60, 50))
        : good(url);
    const { user, execution } = await open();

    await user.click(within(execution).getByRole("button", { name: "טען עוד" }));

    expect(await within(execution).findByText("60 שורות")).toBeInTheDocument();
    expect(within(execution).getAllByRole("row")).toHaveLength(61);
  });

  it("says when the rest could not be loaded, and lets the reader ask again", async () => {
    install();
    const good = respond;
    let fail = true;
    respond = (url) =>
      fail && url.includes("/related/execution")
        ? jsonResponse({ detail: "down" }, 503)
        : good(url);
    const { user, execution } = await open();

    await user.click(within(execution).getByRole("button", { name: "טען עוד" }));
    expect(await within(execution).findByRole("alert")).toHaveTextContent("טעינת ההמשך נכשלה");
    expect(within(execution).getByText("מוצגות 50 מתוך 120 שורות")).toBeInTheDocument();

    fail = false;
    await user.click(within(execution).getByRole("button", { name: "טען עוד" }));
    expect(await within(execution).findByText("מוצגות 100 מתוך 120 שורות")).toBeInTheDocument();
  });
});

describe("records loaded behind the board", () => {
  const settled = async (queryClient: QueryClient) =>
    waitFor(() => expect(queryClient.getQueryData(recordKey(CLOUD.sys_id))).toBeDefined());

  it("asks for every activity's record once the board has them, earliest first", async () => {
    await renderPage();

    await waitFor(() => expect(recordRequests()).toHaveLength(1));
    expect(recordRequests()[0]).toEqual([
      MONGO.sys_id,
      CLOUD.sys_id,
      POSTGRES.sys_id,
      REDIS.sys_id,
    ]);
  });

  it("opens a record from what it already fetched, without asking again", async () => {
    const { user, queryClient } = await renderPageWithClient();
    await settled(queryClient);
    const before = singleReads(CLOUD.sys_id).length;

    await user.click(
      within(await screen.findByRole("group", { name: "צוות Cloud Platform" })).getByRole("button"),
    );
    const dialog = await screen.findByRole("dialog");

    // All of it, in the very frame the dialog opens: no skeleton, no waiting.
    expect(within(dialog).getByText("Move the workloads")).toBeInTheDocument();
    expect(within(dialog).getByText("Deploy")).toBeInTheDocument();
    expect(singleReads(CLOUD.sys_id)).toHaveLength(before);
  });

  it("asks for the record on the click when the background has not reached it", async () => {
    const good = defaultResponder();
    respond = (url) =>
      url.includes("/activity-coordination/records") ? new Promise<Response>(() => {}) : good(url);
    const user = await renderPage();

    await user.click(
      within(await screen.findByRole("group", { name: "צוות Cloud Platform" })).getByRole("button"),
    );
    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByText("Move the workloads")).toBeInTheDocument();
    expect(singleReads(CLOUD.sys_id)).toHaveLength(1);
  });

  it("shows a record that has gone stale at once, and refreshes it behind", async () => {
    const { user, queryClient } = await renderPageWithClient();
    await settled(queryClient);
    // Three minutes on: past the two for which a record counts as fresh.
    vi.setSystemTime(new Date(NOW.getTime() + 3 * 60_000));

    await user.click(
      within(await screen.findByRole("group", { name: "צוות Cloud Platform" })).getByRole("button"),
    );
    const dialog = await screen.findByRole("dialog");

    expect(within(dialog).getByText("Move the workloads")).toBeInTheDocument();
    await waitFor(() => expect(singleReads(CLOUD.sys_id)).toHaveLength(1));
  });

  it("is silent when the background load fails, and the click still opens the record", async () => {
    const good = defaultResponder();
    respond = (url) =>
      url.includes("/activity-coordination/records")
        ? jsonResponse({ detail: "down" }, 503)
        : good(url);
    const user = await renderPage();
    await waitFor(() => expect(recordRequests()).toHaveLength(1));

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(
      within(await screen.findByRole("group", { name: "צוות Cloud Platform" })).getByRole("button"),
    );
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Move the workloads")).toBeInTheDocument();
  });

  it("says how far it has got while it runs, and stops saying it when done", async () => {
    const good = defaultResponder();
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    respond = (url) =>
      url.includes("/activity-coordination/records") ? gate.then(() => good(url)) : good(url);
    await renderPage();

    expect(await screen.findByText("· פרטי הפעילויות נטענים ברקע (0/4)")).toBeInTheDocument();

    release();
    await waitFor(() => expect(screen.queryByText(/נטענים ברקע/)).not.toBeInTheDocument());
  });

  it("starts again for the activities of another week, and not for the same ones", async () => {
    const good = defaultResponder([MONGO, POSTGRES, REDIS, CLOUD]);
    let boards = 0;
    respond = (url) => {
      if (/\/activity-coordination\/activities\?/.test(url)) {
        boards += 1;
        // The first board is Mongo alone; the second is Redis alone; the third is Redis again.
        return jsonResponse(board(boards === 1 ? [MONGO] : [REDIS]));
      }
      return good(url);
    };
    const user = await renderPage();
    await waitFor(() => expect(recordRequests()).toEqual([[MONGO.sys_id]]));

    await user.click(screen.getByRole("button", { name: "שבוע +2" }));
    await waitFor(() => expect(recordRequests()).toEqual([[MONGO.sys_id], [REDIS.sys_id]]));

    // Redis again: a new board with the same members is not a new job.
    await user.click(screen.getByRole("button", { name: "שבוע +3" }));
    await waitFor(() => expect(boards).toBe(3));
    expect(recordRequests()).toEqual([[MONGO.sys_id], [REDIS.sys_id]]);
  });
});

/*
 * Approving an activity.
 *
 * The meeting walks the board and stamps each activity it agrees to. What is
 * pinned is what the meeting sees and what the page is allowed to do: the stamp
 * on the card and in the record, the button that gives it and takes it back, the
 * "approved for an earlier schedule" state when the plan has moved, and that a
 * failed save says so and changes nothing. What is *not* the page's to do is
 * decide whether an approval is stale - the server says, and the page shows it.
 */
describe("approving an activity", () => {
  interface Stored {
    approved_at: string;
    planned_start: string | null;
    planned_end: string | null;
    plan_changed: boolean;
  }

  /** The server's approvals, by sys_id: what the endpoints below read and write. */
  let approvals: Map<string, Stored>;
  let writes: { method: string; url: string; body: unknown }[];
  let failWrites = false;
  let gate: Promise<void> | null = null;

  const STAMPED_AT = "2026-09-03T07:30:00+00:00";

  function approvalFor(item: { planned_start: string; planned_end: string }): Stored {
    return {
      approved_at: STAMPED_AT,
      planned_start: item.planned_start,
      planned_end: item.planned_end,
      plan_changed: false,
    };
  }

  function install(items: ReturnType<typeof activity>[] = [MONGO, POSTGRES, REDIS, CLOUD]) {
    approvals = new Map();
    writes = [];
    failWrites = false;
    gate = null;
    const good = defaultResponder(items);
    fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const target = /\/activity-coordination\/activities\/([0-9a-f]{32})\/approval$/.exec(url);
      if (target) {
        writes.push({ method, url, body: init?.body });
        if (gate) await gate;
        if (failWrites) return jsonResponse({ detail: "boom" }, 500);
        const item = items.find((candidate) => candidate.sys_id === target[1]);
        if (!item) return jsonResponse({ detail: "Activity not found" }, 404);
        if (method === "POST") approvals.set(item.sys_id, approvalFor(item));
        if (method === "DELETE") approvals.delete(item.sys_id);
        return jsonResponse({ approval: approvals.get(item.sys_id) ?? null });
      }
      // Everything else is the ordinary responder, with the stored approval added.
      const response = await good(url);
      const answer = await response.clone().json();
      if (/\/activity-coordination\/activities\?/.test(url)) {
        answer.items = answer.items.map((entry: { sys_id: string }) => ({
          ...entry,
          approval: approvals.get(entry.sys_id) ?? null,
        }));
        return jsonResponse(answer);
      }
      if (/\/activity-coordination\/records\?/.test(url)) {
        answer.records = answer.records.map((entry: { summary: { sys_id: string } }) => ({
          ...entry,
          approval: approvals.get(entry.summary.sys_id) ?? null,
        }));
        return jsonResponse(answer);
      }
      const detail = /\/activity-coordination\/activities\/([0-9a-f]{32})(\?|$)/.exec(url);
      if (detail) {
        answer.approval = approvals.get(detail[1] as string) ?? null;
        return jsonResponse(answer);
      }
      return response;
    });
    vi.stubGlobal("fetch", fetchMock);
  }

  const card = (item: { sys_id: string }) =>
    document.querySelector<HTMLElement>(`[data-sys-id="${item.sys_id}"]`) as HTMLElement;

  async function openCloud() {
    const user = await renderPage();
    await screen.findByRole("group", { name: "צוות Cloud Platform" });
    await user.click(card(CLOUD));
    const dialog = await screen.findByRole("dialog");
    const bar = await within(dialog).findByRole("region", { name: "אישור בתיאום" });
    return { user, dialog, bar };
  }

  beforeEach(() => install());

  describe("on the board", () => {
    it("stamps an approved activity's card, and no other", async () => {
      approvals.set(MONGO.sys_id, approvalFor(MONGO));
      await renderPage();
      await screen.findByRole("group", { name: "צוות Databases" });

      expect(card(MONGO).querySelector(".coord-stamp")).not.toBeNull();
      for (const other of [POSTGRES, REDIS, CLOUD]) {
        expect(card(other).querySelector(".coord-stamp")).toBeNull();
      }
    });

    it("says it in the card's name too, where a screen reader will hear it", async () => {
      approvals.set(MONGO.sys_id, approvalFor(MONGO));
      await renderPage();
      await screen.findByRole("group", { name: "צוות Databases" });

      expect(card(MONGO).getAttribute("aria-label")).toMatch(/, מאושר$/);
      expect(card(POSTGRES).getAttribute("aria-label")).not.toMatch(/מאושר/);
    });

    it("never recolours a card: the colour is the team's, the stamp is a mark", async () => {
      approvals.set(MONGO.sys_id, approvalFor(MONGO));
      await renderPage();
      await screen.findByRole("group", { name: "צוות Databases" });

      // Same team, one approved and one not: the same colour.
      expect(card(MONGO).getAttribute("data-palette")).toBe(
        card(POSTGRES).getAttribute("data-palette"),
      );
    });

    it("marks an approval for an earlier schedule as its own state, as the server says", async () => {
      approvals.set(MONGO.sys_id, { ...approvalFor(MONGO), plan_changed: true });
      await renderPage();
      await screen.findByRole("group", { name: "צוות Databases" });

      expect(card(MONGO).querySelector(".coord-stamp--stale")).not.toBeNull();
      expect(card(MONGO).getAttribute("aria-label")).toMatch(/, אושרה לתזמון קודם$/);
    });

    it("does not work out for itself whether an approval is stale", async () => {
      // The approval was given for a different window than the card shows, and
      // the server says the plan is unchanged: the page believes the server.
      approvals.set(MONGO.sys_id, {
        approved_at: STAMPED_AT,
        planned_start: "2026-01-01T00:00:00+00:00",
        planned_end: "2026-01-02T00:00:00+00:00",
        plan_changed: false,
      });
      await renderPage();
      await screen.findByRole("group", { name: "צוות Databases" });

      expect(card(MONGO).querySelector(".coord-stamp--stale")).toBeNull();
      expect(card(MONGO).querySelector(".coord-stamp")).not.toBeNull();
    });
  });

  describe("how far the meeting has got", () => {
    it("counts what is approved out of what the board shows", async () => {
      approvals.set(MONGO.sys_id, approvalFor(MONGO));
      approvals.set(REDIS.sys_id, approvalFor(REDIS));
      await renderPage();

      expect(await screen.findByText("אושרו 2 מתוך 4 פעילויות")).toBeInTheDocument();
    });

    it("says none are approved rather than saying nothing", async () => {
      await renderPage();

      expect(await screen.findByText("אושרו 0 מתוך 4 פעילויות")).toBeInTheDocument();
    });

    it("counts an approval for an earlier schedule apart, not as approved", async () => {
      approvals.set(MONGO.sys_id, approvalFor(MONGO));
      approvals.set(REDIS.sys_id, { ...approvalFor(REDIS), plan_changed: true });
      await renderPage();

      expect(await screen.findByText("אושרו 1 מתוך 4 פעילויות")).toBeInTheDocument();
      expect(screen.getByText("· פעילות אחת אושרה לתזמון קודם")).toBeInTheDocument();
    });

    it("uses the plural for several earlier-schedule approvals", async () => {
      approvals.set(MONGO.sys_id, { ...approvalFor(MONGO), plan_changed: true });
      approvals.set(REDIS.sys_id, { ...approvalFor(REDIS), plan_changed: true });
      await renderPage();

      expect(await screen.findByText("· 2 פעילויות אושרו לתזמון קודם")).toBeInTheDocument();
    });

    it("is not shown for an empty board", async () => {
      install([]);
      await renderPage();
      await waitFor(() => expect(boardRequests().length).toBeGreaterThan(0));

      expect(screen.queryByText(/אושרו \d+ מתוך/)).not.toBeInTheDocument();
    });
  });

  describe("in the record", () => {
    it("offers the button, and says the activity has not been approved", async () => {
      const { bar } = await openCloud();

      expect(within(bar).getByText("הפעילות טרם אושרה בתיאום")).toBeInTheDocument();
      expect(within(bar).getByRole("button", { name: "מאושר" })).toBeEnabled();
      expect(within(bar).queryByRole("button", { name: "ביטול אישור" })).not.toBeInTheDocument();
    });

    it("stamps the activity when the button is pressed, and the board follows", async () => {
      const { user, dialog, bar } = await openCloud();

      await user.click(within(bar).getByRole("button", { name: "מאושר" }));

      // The chip in the header, the time it was given in the application zone, and
      // the way back.
      const header = dialog.querySelector(".coord-dialog__header") as HTMLElement;
      await waitFor(() => expect(within(header).getByText("מאושר")).toBeInTheDocument());
      expect(within(dialog).getByText(/אושרה בתיאום ב-/)).toHaveTextContent("03.09.2026 10:30");
      expect(within(dialog).getByRole("button", { name: "ביטול אישור" })).toBeInTheDocument();
      expect(within(dialog).queryByRole("button", { name: "מאושר" })).not.toBeInTheDocument();
      // The card under the dialog and the count above it were refetched.
      await waitFor(() => expect(card(CLOUD).querySelector(".coord-stamp")).not.toBeNull());
      expect(await screen.findByText("אושרו 1 מתוך 4 פעילויות")).toBeInTheDocument();
    });

    it("keeps keyboard focus in the bar when the pressed button gives way to the other", async () => {
      const { user, dialog, bar } = await openCloud();
      const approve = within(bar).getByRole("button", { name: "מאושר" });
      approve.focus();

      await user.keyboard("{Enter}");

      const withdraw = await within(dialog).findByRole("button", { name: "ביטול אישור" });
      await waitFor(() => expect(withdraw).toHaveFocus());
      // And back again: the same, in the other direction.
      await user.keyboard("{Enter}");
      const again = await within(dialog).findByRole("button", { name: "מאושר" });
      await waitFor(() => expect(again).toHaveFocus());
    });

    it("shows the status in the record's header as well", async () => {
      approvals.set(CLOUD.sys_id, approvalFor(CLOUD));
      const { dialog } = await openCloud();

      const header = dialog.querySelector(".coord-dialog__header") as HTMLElement;
      expect(within(header).getByText("מאושר")).toBeInTheDocument();
    });

    it("sends the activity's identity and nothing else", async () => {
      const { user, bar } = await openCloud();

      await user.click(within(bar).getByRole("button", { name: "מאושר" }));
      await waitFor(() => expect(writes).toHaveLength(1));

      const [write] = writes as [(typeof writes)[number]];
      expect(write.method).toBe("POST");
      expect(write.url).toMatch(
        new RegExp(`/activity-coordination/activities/${CLOUD.sys_id}/approval$`),
      );
      // No body: the plan an approval is given for is the server's, never sent.
      expect(write.body).toBeUndefined();
    });

    it("re-reads neither the record nor its related sections from ServiceNow", async () => {
      // An approval changes nothing the live form or the related tables hold, so
      // pressing the button must not cost a round of live reads. The record is
      // set from the server's answer, and only the board - CloudVision's own
      // tables - is asked again.
      const { user, dialog, bar } = await openCloud();
      await within(dialog).findByText("Move the workloads");
      // The background load makes its one request; after that the count below is
      // only what the button costs.
      await waitFor(() => expect(recordRequests()).toHaveLength(1));
      const live = () =>
        fetchMock.mock.calls
          .map(([url]) => String(url))
          .filter((url) => /\/related\/|\/records\?|\/activities\/[0-9a-f]{32}(\?|$)/.test(url))
          .length;
      const before = live();
      const boards = boardRequests().length;

      await user.click(within(bar).getByRole("button", { name: "מאושר" }));
      await waitFor(() => expect(boardRequests().length).toBeGreaterThan(boards));
      await within(dialog).findByRole("button", { name: "ביטול אישור" });

      expect(live()).toBe(before);
    });

    it("never talks to ServiceNow, only to CloudVision", async () => {
      const { user, bar } = await openCloud();

      await user.click(within(bar).getByRole("button", { name: "מאושר" }));
      await waitFor(() => expect(writes).toHaveLength(1));

      for (const call of fetchMock.mock.calls) {
        expect(String(call[0])).not.toMatch(/service-now/i);
      }
    });

    it("takes the approval back, and the card and the count follow", async () => {
      approvals.set(CLOUD.sys_id, approvalFor(CLOUD));
      const { user, dialog, bar } = await openCloud();

      await user.click(within(bar).getByRole("button", { name: "ביטול אישור" }));

      await waitFor(() =>
        expect(within(dialog).getByText("הפעילות טרם אושרה בתיאום")).toBeInTheDocument(),
      );
      expect(writes.map((write) => write.method)).toEqual(["DELETE"]);
      await waitFor(() => expect(card(CLOUD).querySelector(".coord-stamp")).toBeNull());
      expect(await screen.findByText("אושרו 0 מתוך 4 פעילויות")).toBeInTheDocument();
    });

    it("can be approved again after being withdrawn", async () => {
      approvals.set(CLOUD.sys_id, approvalFor(CLOUD));
      const { user, dialog, bar } = await openCloud();
      await user.click(within(bar).getByRole("button", { name: "ביטול אישור" }));
      await within(dialog).findByText("הפעילות טרם אושרה בתיאום");

      await user.click(within(dialog).getByRole("button", { name: "מאושר" }));

      await waitFor(() =>
        expect(within(dialog).getByRole("button", { name: "ביטול אישור" })).toBeInTheDocument(),
      );
      expect(writes.map((write) => write.method)).toEqual(["DELETE", "POST"]);
    });

    it("tells an approval for an earlier schedule apart, and offers to approve again", async () => {
      approvals.set(CLOUD.sys_id, {
        approved_at: STAMPED_AT,
        planned_start: "2026-09-07T06:00:00+00:00",
        planned_end: "2026-09-07T09:00:00+00:00",
        plan_changed: true,
      });
      const { dialog, bar } = await openCloud();

      const header = dialog.querySelector(".coord-dialog__header") as HTMLElement;
      expect(within(header).getByText("אושרה לתזמון קודם")).toBeInTheDocument();
      // What the meeting agreed to, so it can be compared with what the activity is now.
      expect(within(bar).getByText(/התזמון של הפעילות השתנה מאז האישור/)).toHaveTextContent(
        "07.09.2026 09:00 - 07.09.2026 12:00",
      );
      expect(within(bar).getByRole("button", { name: "אישור מחדש" })).toBeEnabled();
      expect(within(bar).getByRole("button", { name: "ביטול אישור" })).toBeEnabled();
      expect(within(bar).queryByRole("button", { name: "מאושר" })).not.toBeInTheDocument();
    });

    it("approving again stamps the new plan, and the warning goes", async () => {
      approvals.set(CLOUD.sys_id, { ...approvalFor(CLOUD), plan_changed: true });
      const { user, dialog, bar } = await openCloud();

      await user.click(within(bar).getByRole("button", { name: "אישור מחדש" }));

      await waitFor(() =>
        expect(within(dialog).queryByText(/התזמון של הפעילות השתנה/)).not.toBeInTheDocument(),
      );
      expect(within(dialog).getByRole("button", { name: "ביטול אישור" })).toBeInTheDocument();
      await waitFor(() => expect(card(CLOUD).querySelector(".coord-stamp--stale")).toBeNull());
    });
  });

  describe("when saving fails", () => {
    it("says so, changes nothing, and lets the button be pressed again", async () => {
      const { user, dialog, bar } = await openCloud();
      failWrites = true;

      await user.click(within(bar).getByRole("button", { name: "מאושר" }));

      expect(await within(bar).findByRole("alert")).toHaveTextContent("שמירת האישור נכשלה");
      // Still not approved: a stamp the server never saved would be a lie.
      expect(within(dialog).getByText("הפעילות טרם אושרה בתיאום")).toBeInTheDocument();
      expect(card(CLOUD).querySelector(".coord-stamp")).toBeNull();
      const retry = within(dialog).getByRole("button", { name: "מאושר" });
      expect(retry).toBeEnabled();

      failWrites = false;
      await user.click(retry);

      await waitFor(() => expect(within(bar).queryByRole("alert")).not.toBeInTheDocument());
      expect(within(dialog).getByRole("button", { name: "ביטול אישור" })).toBeInTheDocument();
    });

    it("keeps an approval in place when taking it back fails", async () => {
      approvals.set(CLOUD.sys_id, approvalFor(CLOUD));
      const { user, dialog, bar } = await openCloud();
      failWrites = true;

      await user.click(within(bar).getByRole("button", { name: "ביטול אישור" }));

      expect(await within(bar).findByRole("alert")).toHaveTextContent("שמירת האישור נכשלה");
      expect(within(dialog).getByRole("button", { name: "ביטול אישור" })).toBeEnabled();
      expect(card(CLOUD).querySelector(".coord-stamp")).not.toBeNull();
    });

    it("clears an old failure when the next press succeeds", async () => {
      const { user, dialog, bar } = await openCloud();
      failWrites = true;
      await user.click(within(bar).getByRole("button", { name: "מאושר" }));
      await within(bar).findByRole("alert");

      failWrites = false;
      await user.click(within(dialog).getByRole("button", { name: "מאושר" }));
      await within(dialog).findByRole("button", { name: "ביטול אישור" });
      failWrites = true;
      await user.click(within(dialog).getByRole("button", { name: "ביטול אישור" }));
      await within(bar).findByRole("alert");

      // One failure, said once - not the first one stacked under the second.
      expect(within(bar).getAllByRole("alert")).toHaveLength(1);
    });

    it("treats an activity the server no longer knows as a failure, not a stamp", async () => {
      const { user, dialog, bar } = await openCloud();
      install([MONGO, POSTGRES, REDIS]); // the server has lost the activity
      failWrites = false;
      await user.click(within(bar).getByRole("button", { name: "מאושר" }));

      expect(await within(bar).findByRole("alert")).toBeInTheDocument();
      expect(within(dialog).queryByRole("button", { name: "ביטול אישור" })).not.toBeInTheDocument();
    });
  });

  describe("while saving", () => {
    it("holds both buttons, so one press is one request", async () => {
      approvals.set(CLOUD.sys_id, { ...approvalFor(CLOUD), plan_changed: true });
      const { user, dialog, bar } = await openCloud();
      let release = () => {};
      gate = new Promise<void>((resolve) => {
        release = resolve;
      });

      await user.click(within(bar).getByRole("button", { name: "אישור מחדש" }));

      const saving = await within(dialog).findByRole("button", { name: "שומר…" });
      expect(saving).toBeDisabled();
      expect(within(dialog).getByRole("button", { name: "ביטול אישור" })).toBeDisabled();
      await user.click(saving);
      expect(writes).toHaveLength(1);

      release();
      await waitFor(() =>
        expect(within(dialog).queryByRole("button", { name: "שומר…" })).toBeNull(),
      );
    });
  });

  describe("the stamp that lands", () => {
    it("is announced to a screen reader when it changes", async () => {
      const { user, dialog, bar } = await openCloud();

      await user.click(within(bar).getByRole("button", { name: "מאושר" }));

      const status = await within(dialog).findByText(/אושרה בתיאום ב-/);
      expect(status.closest("[role=status]")).not.toBeNull();
    });
  });
});
