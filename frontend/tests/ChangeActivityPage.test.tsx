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

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import { jsonResponse, renderWithProviders } from "./testUtils";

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

const TOP_DELAY = {
  applied_range: APPLIED,
  axis_field: "db_actual_end_date",
  completed_only: true,
  completed_u_state: 3,
  team: null,
  activities: [
    {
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
    },
  ],
};

const TOP_OVERRUN = { ...TOP_DELAY };

const TYPES = {
  applied_range: APPLIED,
  axis_field: "db_actual_end_date",
  completed_only: true,
  completed_u_state: 3,
  team: null,
  labels: ["תחזוקה", "לא סווג"],
  teams: [
    { team: "Software", counts: { תחזוקה: 3, "לא סווג": 1 }, total: 4 },
    { team: "Network", counts: { תחזוקה: 2, "לא סווג": 0 }, total: 2 },
  ],
};

const TEAMS = { teams: ["Network", "Software"] };

/** Every request the dashboard makes, so a test can inspect what it asked. */
const requested: string[] = [];

function route(url: string): unknown {
  if (url.includes("/ui-config")) return UI_CONFIG;
  if (url.includes("/changes/teams")) return TEAMS;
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
    open("/statistics/changes/today");

    const selector = await screen.findByLabelText("טווח זמן");
    expect(selector).toHaveValue("today");
  });

  it("restores a different preset from its own route", async () => {
    open("/statistics/changes/last-month");

    expect(await screen.findByLabelText("טווח זמן")).toHaveValue("last_month");
  });

  it("restores a custom range from the query string", async () => {
    open("/statistics/changes/custom?from=2026-09-01&to=2026-09-03");

    expect(await screen.findByLabelText("טווח זמן")).toHaveValue("custom");
    // The dates are shown exactly as written, not shifted by a zone
    // conversion: they are calendar days, not instants.
    expect(await screen.findByLabelText("מתאריך")).toHaveValue("2026-09-01");
    expect(await screen.findByLabelText("עד תאריך")).toHaveValue("2026-09-03");
  });

  it("restores the selected team from the query string", async () => {
    open("/statistics/changes/today?team=Software");

    const select = await screen.findByLabelText("שם צוות");
    // The option list arrives from /changes/teams; a select cannot hold a
    // value whose option has not rendered yet.
    await within(select).findByRole("option", { name: "Software" });
    expect(select).toHaveValue("Software");
  });

  it("sends the selected team to every dashboard query", async () => {
    open("/statistics/changes/today?team=Software");

    await waitFor(() =>
      expect(requested.some((url) => url.includes("delay-by-team"))).toBe(true),
    );
    const dashboard = requested.filter((url) => url.includes("/analytics/changes/"));
    const filtered = dashboard.filter((url) => !url.includes("/changes/teams"));
    expect(filtered.length).toBeGreaterThan(0);
    for (const url of filtered) {
      expect(url).toContain("team=Software");
    }
  });

  it("puts a team choice into the URL", async () => {
    const user = userEvent.setup();
    open("/statistics/changes/today");

    const select = await screen.findByLabelText("שם צוות");
    await within(select).findByRole("option", { name: "Software" });
    await user.selectOptions(select, "Software");

    await waitFor(() =>
      expect(requested.some((url) => url.includes("team=Software"))).toBe(true),
    );
  });

  it("defaults the team selector to every team", async () => {
    open("/statistics/changes/today");

    const select = await screen.findByLabelText("שם צוות");
    expect(select).toHaveValue("");
    expect(within(select).getByRole("option", { name: "כל הצוותים" })).toBeInTheDocument();
  });

  it("offers the team names the API returned", async () => {
    open("/statistics/changes/today");

    const select = await screen.findByLabelText("שם צוות");
    // "Software", not "צוות לא ממופה": the stored display value is the name.
    expect(await within(select).findByRole("option", { name: "Software" })).toBeInTheDocument();
    expect(within(select).queryByRole("option", { name: "צוות לא ממופה" })).toBeNull();
  });
});

describe("Change lifecycle strip", () => {
  it("maps every status to its own count", async () => {
    open("/statistics/changes/today");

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
    open("/statistics/changes/today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    expect(strip.querySelector('[data-u-state="4"]')).toBeNull();
  });

  it("shows the CEO note as copy beside the new count", async () => {
    open("/statistics/changes/today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    const first = strip.querySelector('[data-u-state="-5"]');
    // Phase 15.6 binds both: the gloss is forbidden, the footnote singular.
    expect(first).not.toHaveTextContent("(חדשות)");
    expect(first).toHaveTextContent("לא הועבר למנכ״ל");
  });

  it("links each status into ServiceNow with its own u_state", async () => {
    open("/statistics/changes/today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    // The links appear once both the counts and the instance base URL have
    // arrived; asserting before that would test the loading frame.
    await waitFor(() => expect(strip.querySelector("a[data-u-state]")).not.toBeNull());
    const closed = strip.querySelector('a[data-u-state="3"]') as HTMLAnchorElement;
    expect(closed).not.toBeNull();
    expect(decodeURIComponent(closed.href)).toContain("u_state=3");
    expect(closed.target).toBe("_blank");
    // Without `noopener` the opened tab can navigate this one.
    expect(closed.rel).toContain("noopener");
    expect(closed.rel).toContain("noreferrer");
  });

  it("carries the selected team into the ServiceNow link", async () => {
    open("/statistics/changes/today?team=Software");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    // The links appear once both the counts and the instance base URL have
    // arrived; asserting before that would test the loading frame.
    await waitFor(() => expect(strip.querySelector("a[data-u-state]")).not.toBeNull());
    const link = strip.querySelector('a[data-u-state="-5"]') as HTMLAnchorElement;
    // By display value: CloudVision stores the name, and inventing a sys_id
    // would produce a list that silently matched nothing.
    expect(decodeURIComponent(link.href)).toContain("assignment_group.name=Software");
  });

  it("carries the selected window into the ServiceNow link", async () => {
    open("/statistics/changes/today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    // The links appear once both the counts and the instance base URL have
    // arrived; asserting before that would test the loading frame.
    await waitFor(() => expect(strip.querySelector("a[data-u-state]")).not.toBeNull());
    const link = strip.querySelector('a[data-u-state="-5"]') as HTMLAnchorElement;
    const query = decodeURIComponent(link.href);
    // The same field the count was filtered on, so the list and the number
    // describe the same activities.
    expect(query).toContain("start_date>=");
    expect(query).toContain("start_date<");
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
    open("/statistics/changes/today");

    const strip = await screen.findByLabelText("מצב הפעילויות");
    await waitFor(() => expect(strip.querySelector('[data-u-state="3"]')).not.toBeNull());
    // A link to nowhere is worse than no link: it looks like it should work.
    expect(strip.querySelector('a[data-u-state="3"]')).toBeNull();
  });
});

describe("Change dashboard charts", () => {
  it("shows the delay chart with its team names", async () => {
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(
      within(panel).getByText("הצוותים שסיימו את הפעילויות הכי הרבה זמן אחרי השעה שתוכננה."),
    ).toBeVisible();
  });

  it("shows the overrun chart", async () => {
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    expect(
      within(panel).getByText("הצוותים שהפעילויות שלהם נמשכו הכי הרבה מהזמן המתוכנן."),
    ).toBeVisible();
  });

  it("names the type chart as an AI derivation", async () => {
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("סוגי הפעילויות לפי צוות");
    expect(
      within(panel).getByText("סוג הפעילות מחושב באמצעות מודל AI ולא נמצא ב-ServiceNow."),
    ).toBeVisible();
  });

  it("asks the completed-only endpoints, not the general ones", async () => {
    open("/statistics/changes/today");

    await waitFor(() =>
      expect(requested.some((url) => url.includes("completed/delay-by-team"))).toBe(true),
    );
    expect(requested.some((url) => url.includes("completed/overrun-by-team"))).toBe(true);
    expect(requested.some((url) => url.includes("completed/types-by-team"))).toBe(true);
    // The superseded panels are gone, not merely hidden.
    expect(requested.some((url) => url.includes("/changes/summary"))).toBe(false);
    expect(requested.some((url) => url.includes("/changes/trend"))).toBe(false);
  });

  it("expands the top-delay table on request", async () => {
    const user = userEvent.setup();
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    const toggle = await within(panel).findByRole("button", { name: "הצג נתונים" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(await within(panel).findByText("CHG0030162")).toBeVisible();
    expect(within(panel).getByText("Software")).toBeVisible();
  });

  it("expands the top-overrun table on request", async () => {
    const user = userEvent.setup();
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    await user.click(await within(panel).findByRole("button", { name: "הצג נתונים" }));

    expect(await within(panel).findByText("66.67%")).toBeVisible();
  });

  it("keeps an unclassified activity out of the seven categories", async () => {
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("סוגי הפעילויות לפי צוות");
    // The label the backend sent, rendered as itself. Never folded into a
    // model output the classifier did not produce.
    await waitFor(() => expect(panel).toHaveTextContent("לא סווג"));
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
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "לא הצלחתי לטעון את הנתונים",
    );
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
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    expect(await within(panel).findByText("אין נתונים בטווח שנבחר.")).toBeVisible();
    // The distinction is the point: a 200 with no rows is not an outage.
    expect(within(panel).queryByRole("alert")).toBeNull();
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

  /** The expanded region, so a panel-level alert is never mistaken for this one. */
  function disclosure(panel: HTMLElement): HTMLElement {
    const body = panel.querySelector(".panel__disclosure-body");
    expect(body, "the disclosure is not expanded").not.toBeNull();
    return body as HTMLElement;
  }

  async function expand(panel: HTMLElement) {
    const user = userEvent.setup();
    await user.click(await within(panel).findByRole("button", { name: "הצג נתונים" }));
  }

  it("shows a failed top-delay request as an error, not as an empty table", async () => {
    failOnly("completed/top-delay");
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    await expand(panel);

    const body = disclosure(panel);
    expect(await within(body).findByRole("alert")).toHaveTextContent(
      "לא הצלחתי לטעון את רשימת הפעילויות",
    );
    // The sentence that used to be shown. It is a statement about the range,
    // and nothing was successfully read about the range.
    expect(within(body).queryByText("אין פעילויות שהסתיימו בטווח שנבחר.")).toBeNull();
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
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    await expand(panel);

    const body = disclosure(panel);
    // A 200 with no rows is a real answer: the range was quiet.
    expect(await within(body).findByText("אין פעילויות שהסתיימו בטווח שנבחר.")).toBeVisible();
    expect(within(body).queryByRole("alert")).toBeNull();
  });

  it("shows a failed top-overrun request as an error in its own panel only", async () => {
    failOnly("completed/top-overrun");
    open("/statistics/changes/today");

    const overrun = await screen.findByLabelText("חריגה ממוצעת מהזמן לפי צוות");
    await expand(overrun);
    expect(await within(disclosure(overrun)).findByRole("alert")).toBeVisible();

    // The other panel reads a different endpoint and is unaffected. Two
    // failures reported for one is the same class of lie as none for one.
    const delay = await screen.findByLabelText("איחור ממוצע לפי צוות");
    await expand(delay);
    expect(await within(disclosure(delay)).findByText("CHG0030162")).toBeVisible();
    expect(within(disclosure(delay)).queryByRole("alert")).toBeNull();
  });

  it("keeps a working top table usable when the chart above it fails", async () => {
    failOnly("completed/delay-by-team");
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    // The chart says what happened to the chart.
    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "לא הצלחתי לטעון את הנתונים",
    );

    await expand(panel);
    const body = disclosure(panel);
    // And the table, whose own request succeeded, still shows its rows rather
    // than inheriting the chart's failure.
    expect(await within(body).findByText("CHG0030162")).toBeVisible();
    expect(within(body).queryByRole("alert")).toBeNull();
  });

  it("does not announce a top failure before the table is expanded", async () => {
    failOnly("completed/top-delay");
    open("/statistics/changes/today");

    const panel = await screen.findByLabelText("איחור ממוצע לפי צוות");
    // The chart itself succeeded, so the panel is drawn and carries no alert:
    // the disclosure is still closed and its contents are not mounted.
    const toggle = await within(panel).findByRole("button", { name: "הצג נתונים" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(panel.querySelector(".panel__disclosure-body")).toBeNull();
    expect(within(panel).queryByRole("alert")).toBeNull();

    await expand(panel);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(await within(disclosure(panel)).findByRole("alert")).toBeVisible();
  });
});
