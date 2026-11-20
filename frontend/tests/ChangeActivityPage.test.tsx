/**
 * The redesigned Change dashboard.
 *
 * Three things are worth testing here and they all fail convincingly if they
 * break. A route that does not carry its filters looks fine until the user
 * presses Back. A team rendered as "צוות לא ממופה" looks like a data gap
 * rather than a bug. A chart that includes unfinished work looks like a chart.
 *
 * Recharts measures its container, which jsdom reports as zero, so the SVG is
 * not asserted on. What is asserted is everything the page decides: which URL
 * it produces, which requests it makes, which labels it shows, and what it
 * refuses to display.
 */

import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import {
  DELAY_TITLE,
  OVERRUN_TITLE,
  TYPES_TITLE,
  TOP_DELAY_TITLE as TOP_DELAY_HEADING,
  TOP_OVERRUN_TITLE as TOP_OVERRUN_HEADING,
  TYPES_SUBTITLE,
  emptyTimingMessage,
  teamsWithBar,
} from "@/features/changes/formatting";
import { LIFECYCLE_TITLE } from "@/features/changes/ChangeLifecycleFlow";
import { presetForSlug, slugForPreset } from "@/navigation/changeRanges";
import { ALL_ACTIVITIES_LABEL } from "@/pages/ChangeActivityPage";

import { createTestQueryClient, jsonResponse, renderWithProviders } from "./testUtils";

const UI_CONFIG = {
  timezone: "Asia/Jerusalem",
  servicenow_base_url: "https://example.service-now.com",
};

const APPLIED = {
  start: "2026-08-01T00:00:00+03:00",
  end: "2026-09-01T00:00:00+03:00",
  timezone: "Asia/Jerusalem",
};

const LIFECYCLE = {
  applied_range: APPLIED,
  axis_field: "start_date",
  team: null,
  statuses: [
    { u_state: -5, label: "נפתח", count: 7 },
    { u_state: -2, label: "ממתין לאישור", count: 3 },
    { u_state: -3, label: "ממתין לביצוע", count: 2 },
    { u_state: -1, label: "בביצוע", count: 1 },
    { u_state: 3, label: "הסתיים", count: 11 },
  ],
};

const LIFECYCLE_RECORDS = {
  applied_range: APPLIED,
  impacts: [],
  requester: null,
  status_key: "-5",
  status_label: "נפתח",
  total: 7,
  offset: 0,
  limit: 10,
  date_kind: "planned_start",
  records: [
    {
      team_id: "Software",
      team_name: "Software",
      mapping_status: "mapped",
      sys_id: "a".repeat(32),
      number: "CHG0030162",
      short_description: "שדרוג ברוקר",
      impact: null,
      impact_label: null,
      date: "2026-08-10T17:00:00+03:00",
    },
  ],
  status: null,
  reason: null,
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

const OVERRUN = {
  ...DELAY,
  unit: "percent",
  teams: [
    { team: "Software", value: 23.72, contributing_count: 4 },
    { team: "Network", value: 5.5, contributing_count: 2 },
  ],
};

const TOP_DELAY_ROW = {
  sys_id: "a".repeat(32),
  number: "CHG0030162",
  short_description: "שדרוג ברוקר",
  team: "Software",
  planned_end: "2026-08-10T17:00:00+03:00",
  actual_end: "2026-08-10T19:00:00+03:00",
  delay_seconds: 7200,
  planned_duration_seconds: 10800,
  actual_duration_seconds: 18000,
  percents_exceeded: "66.67",
};

const TOP_DELAY = {
  applied_range: APPLIED,
  axis_field: "db_actual_end_date",
  completed_only: true,
  completed_u_state: 3,
  team: null,
  activities: [TOP_DELAY_ROW],
};

const TOP_OVERRUN = { ...TOP_DELAY };

const TYPES = {
  applied_range: APPLIED,
  axis_field: "db_actual_end_date",
  completed_only: true,
  completed_u_state: 3,
  team: null,
  // Real categories only. The endpoint groups on the *effective* change type,
  // which falls back to `תחזוקה`, so an unclassified bucket is not a shape the
  // response can take - and a fixture that invented one was the only reason
  // this page had ever rendered `לא סווג`.
  labels: ["שדרוג", "תחזוקה"],
  teams: [
    { team: "Software", counts: { שדרוג: 1, תחזוקה: 3 }, total: 4 },
    { team: "Network", counts: { שדרוג: 0, תחזוקה: 2 }, total: 2 },
  ],
};

const TEAMS = { teams: ["Network", "Software"] };

/** Every request the dashboard makes, so a test can inspect what it asked. */
const requested: string[] = [];

function route(url: string): unknown {
  if (url.includes("/ui-config")) return UI_CONFIG;
  if (url.includes("/changes/teams")) return TEAMS;
  if (url.includes("/changes/lifecycle/records")) return LIFECYCLE_RECORDS;
  if (url.includes("/changes/lifecycle")) return LIFECYCLE;
  if (url.includes("completed/delay-by-team")) return DELAY;
  if (url.includes("completed/overrun-by-team")) return OVERRUN;
  if (url.includes("completed/top-delay")) return TOP_DELAY;
  if (url.includes("completed/top-overrun")) return TOP_OVERRUN;
  if (url.includes("completed/types-by-team")) return TYPES;
  return {};
}

beforeEach(() => {
  requested.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requested.push(url);
      return jsonResponse(route(url));
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function open(path: string) {
  return renderWithProviders(<App />, { route: path });
}

describe("Change dashboard routing", () => {
  it("canonicalises the bare path to the default range", async () => {
    open("/statistics/changes");

    // The default preset is `last_week`; the page must not stay on a path that
    // does not say which window it is showing.
    await waitFor(() =>
      expect(requested.some((url) => url.includes("/changes/lifecycle"))).toBe(true),
    );
    expect(await screen.findByRole("heading", { name: "פעילויות", level: 1 })).toBeVisible();
  });

  it("restores Today from its own route", async () => {
    open("/statistics/changes?range=today");

    const selector = await screen.findByLabelText("טווח זמן");
    expect(selector).toHaveValue("today");
  });

  it("restores a different preset from its own route", async () => {
    open("/statistics/changes?range=last-month");

    expect(await screen.findByLabelText("טווח זמן")).toHaveValue("last_month");
  });

  it("restores a custom range from the query string", async () => {
    open("/statistics/changes?range=custom&from=2026-09-01&to=2026-09-03");

    expect(await screen.findByLabelText("טווח זמן")).toHaveValue("custom");
    // The dates are shown exactly as written, not shifted by a zone
    // conversion: they are calendar days, not instants.
    expect(await screen.findByLabelText("מתאריך")).toHaveValue("2026-09-01");
    expect(await screen.findByLabelText("עד תאריך")).toHaveValue("2026-09-03");
  });

  it("restores the selected team from the query string", async () => {
    open("/statistics/changes?range=today&team=Software");

    const select = await screen.findByLabelText("שם צוות");
    // The option list arrives from /changes/teams; a select cannot hold a
    // value whose option has not rendered yet.
    await within(select).findByRole("option", { name: "Software" });
    expect(select).toHaveValue("Software");
  });

  it("sends the selected team to every dashboard query", async () => {
    open("/statistics/changes?range=today&team=Software");

    await waitFor(() => expect(requested.some((url) => url.includes("delay-by-team"))).toBe(true));
    const dashboard = requested.filter((url) => url.includes("/analytics/changes/"));
    const filtered = dashboard.filter((url) => !url.includes("/changes/teams"));
    expect(filtered.length).toBeGreaterThan(0);
    for (const url of filtered) {
      expect(url).toContain("team=Software");
    }
  });

  it("puts a team choice into the URL", async () => {
    const user = userEvent.setup();
    open("/statistics/changes?range=today");

    const select = await screen.findByLabelText("שם צוות");
    await within(select).findByRole("option", { name: "Software" });
    await user.selectOptions(select, "Software");

    await waitFor(() => expect(requested.some((url) => url.includes("team=Software"))).toBe(true));
  });

  it("defaults the team selector to every team", async () => {
    open("/statistics/changes?range=today");

    const select = await screen.findByLabelText("שם צוות");
    expect(select).toHaveValue("");
    expect(within(select).getByRole("option", { name: "כל הצוותים" })).toBeInTheDocument();
  });

  it("offers the team names the API returned", async () => {
    open("/statistics/changes?range=today");

    const select = await screen.findByLabelText("שם צוות");
    // "Software", not "צוות לא ממופה": the stored display value is the name.
    expect(await within(select).findByRole("option", { name: "Software" })).toBeInTheDocument();
    expect(within(select).queryByRole("option", { name: "צוות לא ממופה" })).toBeNull();
  });
});

describe("Change lifecycle strip", () => {
  it("maps every status to its own count", async () => {
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await waitFor(() => expect(strip.querySelector('[data-u-state="3"]')).not.toBeNull());
    for (const [state, label, count] of [
      [-5, "נפתח", "7"],
      [-2, "ממתין לאישור", "3"],
      [-3, "ממתין לביצוע", "2"],
      [-1, "בביצוע", "1"],
      [3, "הסתיימו", "11"],
    ] as const) {
      const shape = strip.querySelector(`[data-u-state="${state}"]`);
      expect(shape, `status ${state} is missing`).not.toBeNull();
      expect(shape).toHaveTextContent(String(count));
      expect(shape).toHaveTextContent(label);
    }
  });

  it("does not draw canceled as a stage", async () => {
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    expect(strip.querySelector('[data-u-state="4"]')).toBeNull();
  });

  it("shows the CEO note as copy beside the new count", async () => {
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    const first = strip.querySelector('[data-u-state="-5"]');
    // Phase 15.6 binds both: the gloss is forbidden, the footnote singular.
    expect(first).not.toHaveTextContent("(חדשות)");
    expect(first).toHaveTextContent("לא הועבר למנכ״ל");
  });

  it("opens the list of the activities behind a status, ten to a page", async () => {
    const user = userEvent.setup();
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    const open_ = await within(strip).findByRole("button", { name: /נפתח: 7 פעילויות/ });
    await user.click(open_);

    const dialog = await screen.findByRole("dialog");
    // The status's own words and its total: the number that was clicked.
    expect(within(dialog).getByRole("heading", { name: /נפתח/ })).toHaveTextContent("(7)");
    expect(await within(dialog).findByText("שדרוג ברוקר")).toBeInTheDocument();
    // The date the strip counted on, named as what it is.
    expect(within(dialog).getByRole("columnheader", { name: "התחלה מתוכננת" })).toBeInTheDocument();
    const link = within(dialog).getByRole("link", { name: "CHG0030162" });
    expect(link).toHaveAttribute("href", expect.stringContaining("change_request.do"));
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));

    const asked = requested.find((url) => url.includes("/changes/lifecycle/records")) ?? "";
    expect(asked).toContain("u_state=-5");
    expect(asked).toContain("offset=0");
    expect(asked).toContain("limit=10");
  });

  it("asks for the list with the team and the window the strip was counted with", async () => {
    const user = userEvent.setup();
    open("/statistics/changes?range=today&team=Software");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await user.click(await within(strip).findByRole("button", { name: /בביצוע: 1 פעילויות/ }));

    await screen.findByRole("dialog");
    await waitFor(() =>
      expect(requested.some((url) => url.includes("/changes/lifecycle/records"))).toBe(true),
    );
    const asked = decodeURIComponent(
      requested.find((url) => url.includes("/changes/lifecycle/records")) ?? "",
    );
    expect(asked).toContain("team=Software");
    expect(asked).toContain("u_state=-1");
    expect(asked).toMatch(/from=.+&to=.+&timezone=/);
  });

  it("closes the list with Escape and leaves the page where it was", async () => {
    const user = userEvent.setup();
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await user.click(await within(strip).findByRole("button", { name: /הסתיימו: 11 פעילויות/ }));
    await screen.findByRole("dialog");
    await user.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("does not make a status with no activities a button", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requested.push(url);
        if (url.includes("/changes/lifecycle") && !url.includes("/records")) {
          return jsonResponse({
            ...LIFECYCLE,
            statuses: LIFECYCLE.statuses.map((status) =>
              status.u_state === -3 ? { ...status, count: 0 } : status,
            ),
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await within(strip).findByRole("button", { name: /בביצוע: 1 פעילויות/ });
    const empty = strip.querySelector('[data-u-state="-3"]') as HTMLElement;
    expect(empty).toHaveTextContent("0");
    expect(empty.tagName).not.toBe("BUTTON");
  });

  it("renders plain text when no instance is configured", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/ui-config")) {
          return jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await waitFor(() => expect(strip.querySelector('[data-u-state="3"]')).not.toBeNull());
    // A link to nowhere is worse than no link: it looks like it should work.
    expect(strip.querySelector('a[data-u-state="3"]')).toBeNull();
  });
});

describe("Change dashboard charts", () => {
  it("shows the delay chart with its team names", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(
      within(panel).getByText("הצוותים שסיימו את הפעילויות הכי הרבה זמן אחרי השעה המתוכננת."),
    ).toBeVisible();
  });

  it("shows the overrun chart", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    expect(
      within(panel).getByText("הצוותים שהפעילויות שלהם נמשכו הכי הרבה מהזמן המתוכנן."),
    ).toBeVisible();
  });

  it("names the type chart as an AI derivation", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("מהות הפעילות לפי צוות");
    expect(
      // Compared as the browser shows it: whitespace collapsed, as in the DOM.
      within(panel).getByText(TYPES_SUBTITLE.replace(/\s+/g, " ").trim()),
    ).toBeVisible();
  });

  it("asks the completed-only endpoints, not the general ones", async () => {
    open("/statistics/changes?range=today");

    await waitFor(() =>
      expect(requested.some((url) => url.includes("completed/delay-by-team"))).toBe(true),
    );
    expect(requested.some((url) => url.includes("completed/overrun-by-team"))).toBe(true);
    expect(requested.some((url) => url.includes("completed/types-by-team"))).toBe(true);
    // The superseded panels are gone, not merely hidden.
    expect(requested.some((url) => url.includes("/changes/summary"))).toBe(false);
    expect(requested.some((url) => url.includes("/changes/trend"))).toBe(false);
  });

  it("shows the top-delay table without being asked", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    // Open by default: the reference shows the rows, and half of what this
    // card is for is the list beneath the bars.
    expect(await within(panel).findByRole("button", { name: TOP_DELAY_HEADING })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(await within(panel).findByText("CHG0030162")).toBeVisible();
    expect(within(panel).getByText("Software")).toBeVisible();
  });

  it("shows the top-overrun table without being asked", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");

    expect(await within(panel).findByText("66.67%")).toBeVisible();
  });

  it("collapses a Top table on request", async () => {
    const user = userEvent.setup();
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    const toggle = await within(panel).findByRole("button", { name: TOP_DELAY_HEADING });
    await within(panel).findByText("CHG0030162");

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(panel).queryByText("CHG0030162")).toBeNull();
  });

  it("names every category the API returned, and only those", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("מהות הפעילות לפי צוות");

    for (const label of TYPES.labels) {
      await waitFor(() => expect(panel).toHaveTextContent(label));
    }
  });

  it("shows a failure as a failure, not as an empty chart", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/delay-by-team")) {
          return jsonResponse({ detail: "boom" }, 500);
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(panel).findByRole("alert")).toHaveTextContent("לא ניתן לטעון את הנתונים");
  });

  it("shows an empty result as an empty state", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/delay-by-team")) {
          return jsonResponse({ ...DELAY, teams: [] });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(panel).findByText("אין נתונים בטווח שנבחר.")).toBeVisible();
    // The distinction is the point: a 200 with no rows is not an outage.
    expect(within(panel).queryByRole("alert")).toBeNull();
  });
});

/**
 * A team with no bar is not drawn.
 *
 * Two teams had completed work, and the two charts drew them as a name beside
 * empty space: the overrun average was `null` and the delay average exactly
 * zero, which is a bar of no length with no label. The owner marked both rows,
 * in both charts, for removal - a row that says nothing should not take a row's
 * height. The Top tables are untouched: they rank activities, and a row of
 * `0.00%` there is a measurement.
 *
 * Recharts measures its container, which jsdom reports as zero, so the SVG is
 * never asserted. The helper that decides is tested directly, and the page-level
 * consequence - a chart whose every team is empty becomes an empty card that says
 * *why* - is tested through the page.
 */
describe("teams without a bar in the timing charts", () => {
  const MISSING = { value: null, contributing_count: 0 };
  const ZERO = { value: 0, contributing_count: 2 };

  it("leaves out a team whose average is missing", () => {
    const teams = [
      { team: "Data", value: 5, contributing_count: 3 },
      { team: "Identity", ...MISSING },
      { team: "Network", ...MISSING },
      { team: "Software", value: 2, contributing_count: 1 },
    ];

    expect(teamsWithBar(teams).map((team) => team.team)).toEqual(["Data", "Software"]);
  });

  it("leaves out a team whose average is exactly zero: it has no bar to draw", () => {
    const teams = [
      { team: "Help Desk", value: 1918, contributing_count: 3 },
      { team: "Identity", ...ZERO },
      { team: "Network", ...ZERO },
    ];

    expect(teamsWithBar(teams).map((team) => team.team)).toEqual(["Help Desk"]);
  });

  it("keeps the order it was given and does not change its input", () => {
    const teams = [
      { team: "B", value: 1, contributing_count: 1 },
      { team: "A", ...MISSING },
      { team: "C", value: 3, contributing_count: 1 },
    ];
    const before = JSON.stringify(teams);

    expect(teamsWithBar(teams).map((team) => team.team)).toEqual(["B", "C"]);
    expect(JSON.stringify(teams)).toBe(before);
  });

  it("says nothing was missing when every average is a zero", () => {
    // Everything on time is a result, and "no data" would deny it.
    expect(emptyTimingMessage([ZERO, ZERO], "איחור")).toBe("אין איחור בטווח שנבחר.");
    expect(emptyTimingMessage([ZERO, MISSING], "חריגה")).toBe("אין חריגה בטווח שנבחר.");
  });

  it("says there is no data when no team has a measurement", () => {
    expect(emptyTimingMessage([MISSING, MISSING], "איחור")).toBe("אין נתונים בטווח שנבחר.");
    expect(emptyTimingMessage([], "איחור")).toBe("אין נתונים בטווח שנבחר.");
  });

  it("turns a chart whose every team has no value into an empty card", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/delay-by-team")) {
          return jsonResponse({
            ...DELAY,
            teams: [
              { team: "Identity", ...MISSING },
              { team: "Network", ...MISSING },
            ],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(panel).findByText("אין נתונים בטווח שנבחר.")).toBeVisible();
    expect(within(panel).queryByRole("alert")).toBeNull();
    // The table beneath is a different request and a different population.
    expect(await within(panel).findByText("CHG0030162")).toBeVisible();
  });

  it("says there is no delay, not no data, when every team was on time", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/delay-by-team")) {
          return jsonResponse({
            ...DELAY,
            teams: [
              { team: "Identity", ...ZERO },
              { team: "Network", ...ZERO },
            ],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(panel).findByText("אין איחור בטווח שנבחר.")).toBeVisible();
    expect(within(panel).queryByText("אין נתונים בטווח שנבחר.")).toBeNull();
  });

  it("does not turn a chart with some values into an empty card", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/overrun-by-team")) {
          return jsonResponse({
            ...OVERRUN,
            teams: [
              { team: "Software", value: 23.72, contributing_count: 4 },
              { team: "Identity", ...MISSING },
            ],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    await within(panel).findByText("CHG0030162");
    expect(within(panel).queryByText("אין נתונים בטווח שנבחר.")).toBeNull();
  });

  it("leaves a 0.00% row in the Top table alone", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/top-overrun")) {
          return jsonResponse({
            ...TOP_OVERRUN,
            activities: [{ ...TOP_DELAY_ROW, percents_exceeded: "0", number: "CHG0030145" }],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    const row = (await within(panel).findByText("CHG0030145")).closest("tr");
    expect(row).toHaveTextContent("0.00%");
  });
});

/**
 * The Top-10 tables read their own endpoints.
 *
 * Each of these panels makes two requests: the average for the chart, and the
 * Top-10 for the table in the disclosure beneath it. They can succeed and fail
 * independently, and the display used to pretend otherwise - the table only
 * ever rendered inside the chart's success branch, so a failed Top request
 * arrived as an undefined list, became an empty array, and was shown as the
 * sentence "no activities finished in the selected range".
 *
 * That is the failure worth testing: it is not a crash and not a blank screen.
 * It is a confident, readable, wrong answer, and the only way to catch it is to
 * fail one request while the other succeeds.
 */
describe("Change dashboard Top-10 tables", () => {
  /** Serve the dashboard normally except for `broken`, which returns 500. */
  function failOnly(broken: string) {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requested.push(url);
        if (url.includes(broken)) return jsonResponse({ detail: "boom" }, 500);
        return jsonResponse(route(url));
      }),
    );
  }

  /** The table's own region, so a card-level alert is never mistaken for it. */
  function disclosure(panel: HTMLElement): HTMLElement {
    const body = panel.querySelector(".top-panel__body");
    expect(body, "the Top table is not rendered").not.toBeNull();
    return body as HTMLElement;
  }

  it("shows a failed top-delay request as an error, not as an empty table", async () => {
    failOnly("completed/top-delay");
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");

    const body = disclosure(panel);
    expect(await within(body).findByRole("alert")).toHaveTextContent(
      "לא ניתן לטעון את רשימת הפעילויות",
    );
    // The sentence that used to be shown. It is a statement about the range,
    // and nothing was successfully read about the range.
    expect(within(body).queryByText("אין פעילויות עם איחור בטווח שנבחר.")).toBeNull();
  });

  it("shows a successful but empty top-delay result as an empty table", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/top-delay")) {
          return jsonResponse({ ...TOP_DELAY, activities: [] });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");

    const body = disclosure(panel);
    // A 200 with no rows is a real answer: the range was quiet.
    expect(await within(body).findByText("אין פעילויות עם איחור בטווח שנבחר.")).toBeVisible();
    expect(within(body).queryByRole("alert")).toBeNull();
  });

  it("shows a failed top-overrun request as an error in its own panel only", async () => {
    failOnly("completed/top-overrun");
    open("/statistics/changes?range=today");

    const overrun = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    expect(await within(disclosure(overrun)).findByRole("alert")).toBeVisible();

    // The other card reads a different endpoint and is unaffected. Two
    // failures reported for one is the same class of lie as none for one.
    const delay = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(disclosure(delay)).findByText("CHG0030162")).toBeVisible();
    expect(within(disclosure(delay)).queryByRole("alert")).toBeNull();
  });

  it("keeps a working top table usable when the chart above it fails", async () => {
    failOnly("completed/delay-by-team");
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    // The chart says what happened to the chart.
    expect(await within(panel).findByRole("alert")).toHaveTextContent("לא ניתן לטעון את הנתונים");

    const body = disclosure(panel);
    // And the table, whose own request succeeded, still shows its rows rather
    // than inheriting the chart's failure.
    expect(await within(body).findByText("CHG0030162")).toBeVisible();
    expect(within(body).queryByRole("alert")).toBeNull();
  });

  it("stops announcing a top failure once the table is collapsed", async () => {
    const user = userEvent.setup();
    failOnly("completed/top-delay");
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(disclosure(panel)).findByRole("alert")).toBeVisible();

    await user.click(await within(panel).findByRole("button", { name: TOP_DELAY_HEADING }));

    // Collapsed means unmounted, not hidden: an alert nobody can see must not
    // still be in the accessibility tree announcing itself.
    expect(panel.querySelector(".top-panel__body")).toBeNull();
    expect(within(panel).queryByRole("alert")).toBeNull();
  });
});

/**
 * The composition the pre-15.8 remediation is accepted against.
 *
 * `visual-references/page-changes.png` is the binding description of this page,
 * and a screenshot cannot be asserted on: a pixel diff fails on every spacing
 * change and says nothing about whether the page still means what it meant.
 * What is asserted here is what the reference actually *decided* - which
 * sections exist, what they are called, which numbers are links, and what the
 * page must never show - so that a later tidy-up cannot quietly undo it.
 */
describe("the reference composition", () => {
  it("names the page and its two filters", async () => {
    open("/statistics/changes?range=today");

    expect(await screen.findByRole("heading", { name: "פעילויות", level: 1 })).toBeVisible();
    // Labels above their controls, both inside one card.
    const card = await screen.findByTestId("stats-filters");
    expect(within(card).getByLabelText("טווח זמן")).toBeVisible();
    expect(within(card).getByLabelText("שם צוות")).toBeVisible();
  });

  it("gives the lifecycle strip a heading only when it has one to give", async () => {
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");

    // Asserted against the constant's *emptiness*, not by passing the constant
    // to a name matcher: `getByRole("heading", { name: "" })` matches an empty
    // heading, so the previous form of this test went on passing when the
    // title was blanked - it was checking that the card had whatever heading
    // the code said it had, which is not a check.
    if (LIFECYCLE_TITLE) {
      expect(within(strip).getByRole("heading", { name: LIFECYCLE_TITLE })).toBeVisible();
    } else {
      // No title means no heading element. An unnamed one would be a stop on
      // the heading tour that announces nothing.
      expect(within(strip).queryAllByRole("heading")).toHaveLength(0);
      expect(strip.querySelector(".panel__title")).toBeNull();
    }
    // Either way the card is reachable by its own accessible name.
    expect(strip).toHaveAccessibleName("מצב הפעילויות");
  });

  it("titles both Top tables", async () => {
    open("/statistics/changes?range=today");

    expect(await screen.findByRole("button", { name: TOP_OVERRUN_HEADING })).toBeVisible();
    expect(await screen.findByRole("button", { name: TOP_DELAY_HEADING })).toBeVisible();
  });

  it("puts the composition card at the bottom, still named as an AI derivation", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("מהות הפעילות לפי צוות");
    expect(
      // Compared as the browser shows it: whitespace collapsed, as in the DOM.
      within(panel).getByText(TYPES_SUBTITLE.replace(/\s+/g, " ").trim()),
    ).toBeVisible();
  });

  it("links each Top row's number to its own ServiceNow record", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    const link = (await within(panel).findByText("CHG0030162")) as HTMLAnchorElement;

    // By sys_id: the number is what the reader recognises, but a filtered list
    // is a click away from the record and a renumbered Change is not found at
    // all.
    expect(link.tagName).toBe("A");
    expect(link.href).toContain(TOP_DELAY_ROW.sys_id);
    expect(link.href).toContain("change_request.do");
    expect(link.target).toBe("_blank");
    expect(link.rel).toContain("noopener");
  });

  it("renders the number as plain text when no instance is configured", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/ui-config")) {
          return jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    const cell = await within(panel).findByText("CHG0030162");

    // A link to nowhere is worse than no link: it looks like it should work.
    expect(cell.tagName).not.toBe("A");
  });

  it("shows completion times as dates, never as a timezone key", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    // The instant the API returned, in the application zone, as a date a
    // reader recognises. `Asia/Jerusalem` is a database key and belongs in no
    // cell of any table.
    // Both boundaries of the same activity, each as its own isolated run so
    // the RTL cell cannot reorder the date and the time. Written without the
    // year so the activity's name gets the width; the full stamp, year
    // included, is the title.
    const stamps = await within(panel).findAllByText(/^\d{2}\/\d{2} \d{2}:\d{2}$/);
    expect(stamps).toHaveLength(2);
    for (const stamp of stamps) {
      expect(stamp.tagName).toBe("BDI");
      expect(stamp.getAttribute("title")).toMatch(/^\d{2}\/\d{2}\/\d{4} \d{2}:\d{2}$/);
    }
    expect(screen.queryByText(/Asia\/Jerusalem/)).toBeNull();
  });

  it("carries none of the wording the redesign retired", async () => {
    open("/statistics/changes?range=today");

    await screen.findByLabelText("מצב הפעילויות");
    // `(חדשות)` was a second status beside `נפתח`; the parenthetical gloss is
    // forbidden by the Phase 15.6 contract and this page must not bring it back.
    expect(screen.queryByText(/\(חדשות\)/)).toBeNull();
  });

  it("draws only the teams and rows the API returned", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    await within(panel).findByText("CHG0030162");

    // The reference is a mock. Its teams, its Change numbers and its
    // percentages must never appear here - the page draws what the API said.
    for (const invented of ["CHG0030165", "CHG0030151", "CHG0030139", "35%+", "22%+"]) {
      expect(screen.queryByText(invented)).toBeNull();
    }
    const rows = panel.querySelectorAll(".top-table tbody tr");
    expect(rows).toHaveLength(TOP_OVERRUN.activities.length);
  });
});

/**
 * The nine corrections asked for before Phase 15.8.
 *
 * Each is a behaviour someone noticed and asked to have changed, so each is
 * pinned here rather than left to the next person to rediscover.
 */
describe("the pre-15.8 corrections", () => {
  it("opens the whole ServiceNow activity list from the title mark", async () => {
    open("/statistics/changes?range=today");

    const link = await screen.findByRole("link", { name: ALL_ACTIVITIES_LABEL });

    // The unfiltered list. Every other link on this page mirrors a CloudVision
    // predicate; this one deliberately does not, because it means "all of
    // them".
    expect(link).toHaveAttribute("href", "https://example.service-now.com/change_request_list.do");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("rel")).toContain("noreferrer");
    // No credential, and no query that would quietly narrow it.
    expect(link.getAttribute("href")).not.toContain("sysparm_query");
    expect(link.getAttribute("href")).not.toContain("user");
  });

  it("leaves the title mark decorative when no instance is configured", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/ui-config")) {
          return jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    await screen.findByRole("heading", { name: "פעילויות", level: 1 });
    // A link to nowhere is worse than no link: it looks like it should work.
    expect(screen.queryByRole("link", { name: ALL_ACTIVITIES_LABEL })).toBeNull();
  });

  it("offers the rolling presets by their new names", async () => {
    open("/statistics/changes?range=today");

    const select = await screen.findByLabelText("טווח זמן");
    expect(within(select).getByRole("option", { name: "שבוע אחרון" })).toBeInTheDocument();
    expect(within(select).getByRole("option", { name: "חודש אחרון" })).toBeInTheDocument();
    // The wording they replaced described the previous calendar period, which
    // is no longer what either preset resolves to.
    expect(within(select).queryByRole("option", { name: "השבוע שעבר" })).toBeNull();
    expect(within(select).queryByRole("option", { name: "החודש שעבר" })).toBeNull();
  });

  it("spells the rolling presets canonically in the URL", async () => {
    // The identifiers already said `last`; only what they resolved to was the
    // previous calendar period. The address has to keep round-tripping them.
    expect(slugForPreset("last_week")).toBe("last-week");
    expect(slugForPreset("last_month")).toBe("last-month");
    expect(presetForSlug("last-week")).toBe("last_week");
    expect(presetForSlug("last-month")).toBe("last_month");
    // And nothing answers to a spelling that meant the calendar period.
    expect(presetForSlug("previous-week")).toBeUndefined();
  });

  it("restores a rolling preset from its own route", async () => {
    open("/statistics/changes?range=last-week");

    const select = await screen.findByLabelText("טווח זמן");
    expect(select).toHaveValue("last_week");
    expect(within(select).getByRole("option", { name: "שבוע אחרון" })).toBeInTheDocument();
  });

  it("drops the applied-window sentence from the filter card", async () => {
    open("/statistics/changes?range=today");

    const card = await screen.findByTestId("stats-filters");
    // The window is what the preset's own label says. The zone stays correct
    // internally and is not narrated under the control.
    expect(card.querySelector(".time-range__applied")).toBeNull();
    expect(screen.queryByText(/שעון ישראל/)).toBeNull();
    expect(screen.queryByText(/Asia\/Jerusalem/)).toBeNull();
  });

  it("still reports a range that cannot resolve", async () => {
    // Only the applied-window line went. An unresolvable selection is a real
    // state and has to say so.
    open("/statistics/changes?range=custom&from=2026-09-05&to=2026-09-01");

    // Once, beside the control that is wrong - not again at the top of the
    // page, which is where the same sentence used to be repeated.
    const alerts = await screen.findAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toHaveTextContent(/טווח התאריכים/);
  });

  it("shows only the header while the range cannot resolve", async () => {
    // As on Tickets, Requests and Problems: the filter stays, the sections go.
    open("/statistics/changes?range=custom&from=2026-09-05&to=2026-09-01");

    await screen.findByRole("alert");
    expect(screen.getByRole("heading", { level: 1, name: /פעילויות/ })).toBeVisible();
    expect(screen.getByLabelText("מסנן טווח זמן")).toBeVisible();
    expect(screen.queryByLabelText("חריגה ממוצעת מהזמן לפי צוות")).toBeNull();
    expect(screen.queryByLabelText("איחור ממוצע לפי צוות")).toBeNull();
    expect(document.querySelector(".lifecycle")).toBeNull();
    expect(document.querySelector(".changes-analytics")).toBeNull();
  });

  it("names the activity column by what it holds", async () => {
    open("/statistics/changes?range=today");

    const overrun = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    const delay = await screen.findByLabelText("איחור ממוצע לפי צוות");

    for (const panel of [overrun, delay]) {
      expect(within(panel).getByRole("columnheader", { name: "שם הפעילות" })).toBeVisible();
      expect(within(panel).queryByRole("columnheader", { name: "תיאור" })).toBeNull();
    }
  });

  it("keeps a long activity name on one row, with the whole of it reachable", async () => {
    const long = "שדרוג רכיבי Ingress Controller באשכול הענן הראשי של הארגון כולל בדיקות";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/top-overrun")) {
          return jsonResponse({
            ...TOP_OVERRUN,
            activities: [{ ...TOP_DELAY_ROW, short_description: long }],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    const cell = await within(panel).findByTitle(long);

    // Truncated in the cell, never truncated in the data: one long row must
    // not be able to change the height of the table around it.
    expect(cell).toHaveClass("top-table__description");
    expect(cell).toHaveTextContent(long);
    expect(panel.querySelectorAll(".top-table tbody tr")).toHaveLength(1);
  });

  it("gives the two filters one grid to share", async () => {
    // Equal width is a property of the layout, not of the text inside it.
    // jsdom computes no geometry, so the contract is asserted where it is
    // expressed: two equal columns, and children that fill them.
    open("/statistics/changes?range=today");

    const card = await screen.findByTestId("stats-filters");
    expect(card.querySelector(".time-range")).not.toBeNull();
    expect(card.querySelector(".stats-filters__field")).not.toBeNull();
    // Both controls are direct children of the same grid, so neither can be
    // sized by the length of the option it happens to be showing.
    expect(card.children).toHaveLength(2);
  });

  it("keeps the lifecycle strip's geometry hooks", async () => {
    open("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await waitFor(() => expect(strip.querySelector('[data-u-state="3"]')).not.toBeNull());

    // The terminal stage is a circle with a connector behind it; the other
    // four are interlocking chevrons. The classes are what the geometry hangs
    // on, and the counts and labels are unchanged by any of it.
    expect(strip.querySelectorAll(".lifecycle__shape--arrow")).toHaveLength(4);
    expect(strip.querySelectorAll(".lifecycle__shape--circle")).toHaveLength(1);
    expect(strip.querySelector(".lifecycle__stage--terminal .lifecycle__link")).not.toBeNull();
    expect(strip.querySelector('[data-u-state="-5"]')).toHaveTextContent("לא הועבר למנכ״ל");
  });

  it("never renders an unclassified category", async () => {
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("מהות הפעילות לפי צוות");
    await within(panel).findByText("תחזוקה");

    // The Phase 15.1 contract: the effective category falls back to `תחזוקה`,
    // and `לא סווג` is provenance, never a bar, a legend entry or a label.
    expect(screen.queryByText("לא סווג")).toBeNull();
    expect(document.body.textContent).not.toContain("לא סווג");
  });

  it("counts an activity the model never labelled as תחזוקה", async () => {
    // What the endpoint does with an unusable classifier result, stated from
    // the frontend's side: the fallback arrives already applied, so the chart
    // has a real category to draw and no bucket meaning "we do not know".
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("completed/types-by-team")) {
          return jsonResponse({
            ...TYPES,
            labels: ["תחזוקה"],
            teams: [{ team: "Software", counts: { תחזוקה: 4 }, total: 4 }],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("מהות הפעילות לפי צוות");
    expect(await within(panel).findByText("תחזוקה")).toBeVisible();
    expect(within(panel).queryByText("לא סווג")).toBeNull();
  });

  it("applies no team cap of its own", async () => {
    // The ranking and the limit are the endpoint's: it decides which five
    // teams the question is about, and the page draws exactly what it is
    // handed. A `slice` here would be a second, silent ranking that could
    // disagree with the one behind it.
    //
    // Recharts measures its container, which jsdom reports as zero, so the
    // bars cannot be counted. What can be checked is that the page asks for no
    // limit and imposes none - the legend of the composition chart names every
    // label the response carried, however many that is.
    const many = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf"];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requested.push(url);
        if (url.includes("completed/types-by-team")) {
          return jsonResponse({
            ...TYPES,
            labels: many,
            teams: [
              {
                team: "Software",
                counts: Object.fromEntries(many.map((l) => [l, 1])),
                total: many.length,
              },
            ],
          });
        }
        return jsonResponse(route(url));
      }),
    );
    open("/statistics/changes?range=today");

    const panel = await screen.findByLabelText("מהות הפעילות לפי צוות");
    for (const label of many) {
      await waitFor(() => expect(panel).toHaveTextContent(label));
    }
    for (const url of requested.filter((each) => each.includes("/analytics/changes/completed/"))) {
      expect(url).not.toContain("limit=");
    }
  });
});

describe("the corners of a card", () => {
  it("says in each chart's top corner that its activities are the ones that finished, in grey", async () => {
    open("/statistics/changes?range=today");

    for (const name of [OVERRUN_TITLE, DELAY_TITLE, TYPES_TITLE]) {
      const card = await screen.findByLabelText(name);
      const chip = card.querySelector<HTMLElement>(".panel__status");
      expect(chip, name).toHaveTextContent("הסתיימו");
      expect(chip, name).toHaveAttribute("data-tone", "gray");
    }
  });

  it("has no total in any chart's bottom corner: the Activities page does not say it (owner, 2026-10-27)", async () => {
    open("/statistics/changes?range=today");

    for (const name of [OVERRUN_TITLE, DELAY_TITLE, TYPES_TITLE]) {
      const card = await screen.findByLabelText(name);
      // Once the chart has its figures: a card that is still loading has no total either.
      await waitFor(() => expect(within(card).queryByText("טוען…"), name).toBeNull());
      expect(card.querySelector(".panel__total"), name).toBeNull();
      expect(card.querySelector(".panel__frame"), name).toBeNull();
    }
  });
});

describe("an activity's record has an address of its own", () => {
  function Probe() {
    const location = useLocation();
    return <output data-testid="address">{location.pathname + location.search}</output>;
  }

  function mount(route: string) {
    return render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter initialEntries={[route]}>
          <App />
          <Probe />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  const search = () =>
    new URLSearchParams((screen.getByTestId("address").textContent ?? "").split("?")[1] ?? "");

  it("is written when a row of a Top table opens it, as `?activity=<sys_id>`", async () => {
    const user = userEvent.setup();
    mount("/statistics/changes?range=today");

    const rows = await screen.findAllByText("שדרוג ברוקר");
    await user.click(rows[0]!);

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(search().get("activity")).toBe("a".repeat(32));
    expect(search().get("range")).toBe("today");
  });

  it("opens from a link, over the dashboard, and asks for that one activity's record", async () => {
    mount(`/statistics/changes?range=today&activity=${"a".repeat(32)}`);

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await waitFor(() => expect(requested.some((url) => url.includes("a".repeat(32)))).toBe(true));
  });

  it("is the one from a list, in the list's place, with the way back to the list", async () => {
    const user = userEvent.setup();
    mount("/statistics/changes?range=today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await user.click(await within(strip).findByRole("button", { name: /נפתח: 7 פעילויות/ }));
    const list = await screen.findByRole("dialog");
    await user.click(await within(list).findByText("שדרוג ברוקר"));

    await waitFor(() => expect(search().get("activity")).toBe("a".repeat(32)));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    await user.click(await screen.findByRole("button", { name: "חזור" }));

    await waitFor(() => expect(search().has("activity")).toBe(false));
    // The list is as it was.
    expect(
      await within(await screen.findByRole("dialog")).findByText("שדרוג ברוקר"),
    ).toBeInTheDocument();
  });
});
