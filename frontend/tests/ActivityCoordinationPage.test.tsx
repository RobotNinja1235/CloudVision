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

import { App } from "@/App";
import { VIEW_LABELS } from "@/features/coordination/selection";
import { NAV_ROUTES } from "@/navigation/routes";
import { ActivityCoordinationPage } from "@/pages/ActivityCoordinationPage";

import { jsonResponse, renderWithProviders } from "./testUtils";

const NOW = new Date("2026-09-03T09:00:00Z");
const SYS = (n: number) => n.toString(16).padStart(32, "0");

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

function detailFor(sysId: string, title: string) {
  return {
    summary: {
      sys_id: sysId,
      number: "CHG0030061",
      title,
      team: "Cloud Platform",
      service: "Cloud Migration",
      planned_start: "2026-09-10T06:00:00+00:00",
      planned_end: "2026-09-10T12:00:00+00:00",
      u_state: -3,
      state_label: "ממתין לביצוע",
      u_type: 0,
      type_label: "תיאום פעילות יחידתי",
      planned_duration_seconds: 21600,
      actual_start: null,
      actual_end: null,
      change_type: null,
    },
    form: {
      state: "loaded",
      sections: [
        {
          caption: "",
          fields: [
            { name: "category", label: "Category", kind: "text", value: "Cloud", display: "Cloud" },
          ],
        },
      ],
      narrative: [
        {
          name: "description",
          label: "תיאור",
          kind: "text",
          value: "Move the workloads",
          display: "Move the workloads",
        },
        {
          name: "backout_plan",
          label: "ביטול (Rollback)",
          kind: "text",
          value: null,
          display: null,
        },
      ],
      risk: { name: "risk", label: "Risk", kind: "number", value: "3", display: "Moderate" },
      impact: null,
      assigned_to: {
        name: "assigned_to",
        label: "Assigned to",
        kind: "reference",
        value: "x",
        display: "Daniel Cohen",
      },
      actual_start: null,
      actual_end: null,
      excluded: [{ name: "work_notes", reason: "activity_stream" }],
      schedule_changed: false,
      fetched_at: null,
    },
    related_sections: [
      ["participants", "u_list_activity_promotions", "full"],
      ["preparations", "u_preliminary_actions_preparations", "full"],
      ["execution", "u_perform_change", "full"],
      ["rollback", "u_roll_back", "full"],
      ["rollback_total", "u_total_roll_back", "narrow"],
      ["risk", "u_risk_management", "wide"],
    ].map(([key, table, layout]) => ({
      key,
      table,
      label: `section ${key}`,
      technical_label: key,
      layout,
    })),
  };
}

function related(key: string, state: string, rows: unknown[] = [], total: number | null = null) {
  return {
    key,
    table: `u_${key}`,
    state,
    reason: state === "unavailable" ? "table_not_found" : null,
    parent_field: state === "loaded" ? "u_change" : null,
    relationship_source: state === "loaded" ? "form_related_list" : null,
    columns: [
      { name: "u_order", label: "Order", kind: "number" },
      { name: "u_subject", label: "Subject", kind: "text" },
    ],
    rows,
    total,
    offset: 0,
    limit: 50,
  };
}

type Responder = (url: string) => Response | Promise<Response>;

let respond: Responder;
let fetchMock: ReturnType<typeof vi.fn>;

function defaultResponder(items: unknown[] = [MONGO, POSTGRES, REDIS, CLOUD]): Responder {
  return (url) => {
    if (url.includes("/ui-config")) {
      return jsonResponse({
        timezone: "Asia/Jerusalem",
        servicenow_base_url: "https://example.service-now.com",
      });
    }
    if (url.includes("/related/")) {
      const key = url.split("/related/")[1]!.split("?")[0]!;
      if (key === "execution") {
        return jsonResponse(
          related(
            key,
            "loaded",
            [
              {
                sys_id: "r1",
                cells: [
                  { name: "u_order", label: "Order", kind: "number", value: "1", display: "1" },
                  {
                    name: "u_subject",
                    label: "Subject",
                    kind: "text",
                    value: "Deploy",
                    display: "Deploy",
                  },
                ],
              },
            ],
            1,
          ),
        );
      }
      if (key === "rollback") return jsonResponse(related(key, "loaded", [], 0));
      if (key === "risk") return jsonResponse(related(key, "forbidden"));
      if (key === "preparations") return jsonResponse({ detail: "boom" }, 500);
      return jsonResponse(related(key, "unavailable"));
    }
    if (url.includes("/activity-coordination/activities/")) {
      const sysId = url.split("/activities/")[1]!.split("?")[0]!;
      return jsonResponse(
        detailFor(sysId, sysId === SYS(4) ? "Cloud Migration - Phase 2" : "Other"),
      );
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

async function renderPage(route = "/coordination") {
  const user = userEvent.setup();
  renderWithProviders(<ActivityCoordinationPage />, { route });
  await screen.findByRole("group", { name: /שבועות לתיאום/ });
  return user;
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

  it("opens a centred modal for the clicked record, with focus inside", async () => {
    const { dialog } = await openCloudMigration();
    expect(
      await within(dialog).findByRole("heading", { name: "Cloud Migration - Phase 2", level: 2 }),
    ).toHaveFocus();
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getByText("Daniel Cohen")).toBeInTheDocument();
    expect(within(dialog).getByText("Moderate")).toBeInTheDocument();
    expect(within(dialog).getByText("Move the workloads")).toBeInTheDocument();
  });

  it("shows all six related sections, each in its own truthful state", async () => {
    const { dialog } = await openCloudMigration();
    const section = (key: string) =>
      within(dialog).getByRole("region", { name: new RegExp(`section ${key}(?![_a-z])`) });
    await waitFor(() =>
      expect(within(section("execution")).getByText("Deploy")).toBeInTheDocument(),
    );
    expect(within(section("execution")).getByRole("table")).toBeInTheDocument();
    expect(within(section("rollback")).getByText("אין רשומות קשורות")).toBeInTheDocument();
    expect(within(section("risk")).getByText("אין הרשאה להצגת המידע")).toBeInTheDocument();
    expect(
      within(section("participants")).getByText("הטבלה אינה קיימת במופע ServiceNow המחובר"),
    ).toBeInTheDocument();
    // A failed section fails alone, with its own retry.
    expect(within(section("preparations")).getByRole("alert")).toHaveTextContent(
      "לא ניתן לטעון כעת",
    );
    expect(
      within(section("preparations")).getByRole("button", { name: "נסה שוב" }),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByRole("region", { name: /section / })).toHaveLength(6);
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
});
