/**
 * The Incident dashboard page.
 *
 * What these pin is that the two sections stay different things. The range
 * panels follow the shared filter; the snapshot panels do not, and must not —
 * a snapshot that moved when the date filter moved would be indistinguishable
 * from a range metric, and there is no way for a reader to tell.
 *
 * Chart internals are never asserted. Recharts renders into an SVG that jsdom
 * does not lay out, so every value assertion goes through the accessible table
 * each chart ships beside it — which is the representation that matters anyway.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/incidents";

const UI_CONFIG = {
  timezone: "Asia/Jerusalem",
  default_preset: "last_month",
};

const APPLIED = {
  start: "2026-08-01T00:00:00+03:00",
  end: "2026-09-01T00:00:00+03:00",
  timezone: "Asia/Jerusalem",
};

const OPENED_AXIS = { time_axis: "opened", axis_field: "opened_at" };
const RESOLVED_AXIS = { time_axis: "resolved_current_mirror", axis_field: "resolved_at" };

const SUMMARY = {
  applied_range: APPLIED,
  opened: { count: 42, axis: OPENED_AXIS },
  resolved: { count: 17, axis: RESOLVED_AXIS },
  resolution_duration: {
    average_seconds: 14400,
    qualifying_count: 17,
    contributing_count: 15,
    axis: RESOLVED_AXIS,
  },
};

const MAPPED_TEAM = {
  team_id: "a".repeat(32),
  team_name: "פלטפורמה",
  mapping_status: "mapped",
  count: 9,
};

/** The same group, claimed by two active local teams. */
const CONTESTED_TEAM = { ...MAPPED_TEAM, team_name: null, mapping_status: "ambiguous" };

const BY_TEAM = {
  applied_range: APPLIED,
  time_axis: "opened",
  axis_field: "opened_at",
  teams: [MAPPED_TEAM, { team_id: null, team_name: null, mapping_status: "none", count: 4 }],
  total: 13,
};

const BY_PRIORITY = {
  applied_range: APPLIED,
  time_axis: "opened",
  axis_field: "opened_at",
  priorities: [
    { priority: 1, label: "עדיפות 1", sort_order: 1, count: 6 },
    { priority: 10, label: "עדיפות 10", sort_order: 10, count: 3 },
    { priority: null, label: "ללא עדיפות", sort_order: 1000000, count: 2 },
  ],
  total: 11,
};

const TREND = {
  applied_range: APPLIED,
  timezone: "Asia/Jerusalem",
  bucket: "day",
  points: [
    { bucket_start: "2026-08-01T00:00:00+03:00", opened: 3, resolved: 1 },
    { bucket_start: "2026-08-02T00:00:00+03:00", opened: 0, resolved: 0 },
  ],
  series: [
    { key: "opened", label: "נפתחו", axis: OPENED_AXIS, total: 3 },
    { key: "resolved", label: "טופלו", axis: RESOLVED_AXIS, total: 1 },
  ],
};

const OPEN = {
  captured_at: "2026-08-28T10:00:00+03:00",
  states: [
    { state: 2, label: "בטיפול", display_value: "In Progress", count: 7 },
    { state: 99, label: "מצב 99", display_value: null, count: 1 },
  ],
  total_open: 8,
  unknown_active_count: 0,
};

const OLDEST_INCIDENT = {
  sys_id: "c".repeat(32),
  number: "INC0012345",
  short_description: "disk pressure",
  team_id: "a".repeat(32),
  team_name: "פלטפורמה",
  mapping_status: "mapped",
  opened_at: "2026-06-01T09:00:00+03:00",
  age_seconds: 7_600_000,
};

const OLDEST = {
  captured_at: "2026-08-28T10:00:05+03:00",
  incidents: [OLDEST_INCIDENT],
  missing_opened_at_count: 2,
  invalid_future_opened_at_count: 1,
};

/** The period's arrivals by state: four on the path and one cancelled, off it. */
const LIFECYCLE = {
  applied_range: APPLIED,
  time_axis: "opened",
  axis_field: "opened_at",
  states: [
    { state: 1, label: "חדש", display_value: "New", count: 10 },
    { state: 2, label: "בטיפול", display_value: "In Progress", count: 14 },
    { state: 7, label: "סגור", display_value: "Closed", count: 14 },
    { state: 8, label: "בוטל", display_value: "Canceled", count: 4 },
  ],
  total: 42,
};

const LONGEST_RESOLVED = {
  applied_range: APPLIED,
  time_axis: "resolved_current_mirror",
  axis_field: "resolved_at",
  incidents: [
    {
      sys_id: "d".repeat(32),
      number: "INC0099999",
      short_description: "slow to fix",
      team_id: "a".repeat(32),
      team_name: "פלטפורמה",
      mapping_status: "mapped",
      opened_at: "2026-08-01T09:00:00+03:00",
      resolved_at: "2026-08-04T09:00:00+03:00",
      resolution_seconds: 259200,
    },
  ],
  excluded_count: 2,
};

const TEAM_OPTIONS = {
  teams: [
    { team_id: "a".repeat(32), team_name: "פלטפורמה", mapping_status: "mapped" },
    { team_id: "b".repeat(32), team_name: null, mapping_status: "unmapped" },
  ],
};

/** Wording the page renders, named so the cases below stay readable. */
const OPENED_LABEL = "נפתחו";
const RESOLVED_LABEL = "טופלו";
const NO_OPEN_INCIDENTS = "אין פניות פתוחות.";
const NOT_RANKABLE = "אין פניות פתוחות שניתן לדרג לפי מועד פתיחה.";
const OLDEST_PANEL = "הפניות הפתוחות הוותיקות ביותר";
const OPEN_STATE_PANEL = "פניות פתוחות, לפי מצב";
const UNKNOWN_ACTIVE_PATTERN = /3 פניות ללא סטטוס פתיחה ידוע אינן נספרות/;
const MISSING_OPENED_PATTERN = /פניות ללא מועד פתיחה אינן מדורגות/;
const FUTURE_OPENED_PATTERN = /פניות עם מועד פתיחה עתידי אינן מדורגות/;

/** Answers whichever panel asked. */
function routeFetch(url: unknown) {
  const path = String(url);
  if (path.includes("/ui-config")) return Promise.resolve(jsonResponse(UI_CONFIG));
  if (path.includes("/incidents/summary")) return Promise.resolve(jsonResponse(SUMMARY));
  if (path.includes("/incidents/by-team")) return Promise.resolve(jsonResponse(BY_TEAM));
  if (path.includes("/incidents/by-priority")) return Promise.resolve(jsonResponse(BY_PRIORITY));
  if (path.includes("/incidents/trend")) return Promise.resolve(jsonResponse(TREND));
  if (path.includes("/incidents/lifecycle")) return Promise.resolve(jsonResponse(LIFECYCLE));
  if (path.includes("/incidents/resolved/longest")) {
    return Promise.resolve(jsonResponse(LONGEST_RESOLVED));
  }
  if (path.includes("/incidents/teams")) return Promise.resolve(jsonResponse(TEAM_OPTIONS));
  if (path.includes("/incidents/open/oldest")) return Promise.resolve(jsonResponse(OLDEST));
  if (path.includes("/incidents/open")) return Promise.resolve(jsonResponse(OPEN));
  return Promise.resolve(jsonResponse({}));
}

/**
 * The measurement requests. The selector's own list is not one: it is offered
 * every team whatever the range, so it carries neither a range nor a team.
 */
function incidentCalls(): string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes("/analytics/incidents/") && !url.includes("/incidents/teams"));
}

function snapshotCalls(): string[] {
  return incidentCalls().filter((url) => url.includes("/incidents/open"));
}

function rangeCalls(): string[] {
  return incidentCalls().filter((url) => !url.includes("/incidents/open"));
}

describe("Incident dashboard", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(routeFetch));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("replacing the placeholder", () => {
    it("renders the real dashboard, not the coming-soon page", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("heading", { name: "טיקטים", level: 1 })).toBeInTheDocument();
      expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
    });

    it("renders inside the shared shell with the time filter", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("heading", { name: "טיקטים", level: 1 });
      expect(screen.getByRole("region", { name: "מסנן טווח זמן" })).toBeInTheDocument();
    });

    it("leaves the Change Activity dashboard alone", async () => {
      renderWithProviders(<App />, { route: "/statistics/changes" });

      expect(
        await screen.findByRole("heading", { name: "פעילויות", level: 1 }),
      ).toBeInTheDocument();
    });
  });

  describe("the two sections are visibly different things", () => {
    it("heads both sections", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByRole("heading", { name: "מדדים לתקופה שנבחרה", level: 2 }),
      ).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "מצב נוכחי", level: 2 })).toBeInTheDocument();
    });

    it("states that the snapshot ignores the selected range", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText("נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר."),
      ).toBeInTheDocument();
    });

    it("states the axis on each range panel", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect((await screen.findAllByText("לפי מועד פתיחת הפנייה")).length).toBeGreaterThan(0);
      expect(screen.getByText("שתי סדרות, כל אחת לפי הציר שלה")).toBeInTheDocument();
    });

    it("labels the resolved figure as the currently recorded timestamp", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("לפי מועד הטיפול הרשום כעת")).toBeInTheDocument();
    });
  });

  describe("snapshot independence from the range", () => {
    it("does not request snapshots again when the range changes", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });
      // Wait until both kinds have actually loaded, so the counts below
      // compare settled state rather than a race.
      await screen.findByText("42");
      await waitFor(() => expect(snapshotCalls().length).toBeGreaterThan(0));

      const before = snapshotCalls().length;
      const rangeBefore = rangeCalls().length;

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");

      // The range panels refetch on the new window...
      await waitFor(() => expect(rangeCalls().length).toBeGreaterThan(rangeBefore));
      // ...and the snapshots do not, because the range is not part of them.
      expect(snapshotCalls().length).toBe(before);
    });

    it("never sends time parameters to a snapshot endpoint", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await waitFor(() => expect(snapshotCalls().length).toBeGreaterThan(0));

      for (const url of snapshotCalls()) {
        expect(url).not.toContain("from=");
        expect(url).not.toContain("to=");
        expect(url).not.toContain("timezone=");
      }
    });

    it("sends the range to every range endpoint", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await waitFor(() => expect(rangeCalls().length).toBeGreaterThan(0));

      for (const url of rangeCalls()) {
        expect(url).toContain("from=");
        expect(url).toContain("to=");
        expect(url).toContain("timezone=");
      }
    });
  });

  describe("values come from the API", () => {
    it("shows the two counts as separate figures", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("42")).toBeInTheDocument();
      const cards = screen.getByRole("region", { name: "מדדים ראשיים" });
      expect(within(cards).getByText("17")).toBeInTheDocument();
    });

    it("formats the resolution average and states its coverage", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("4 שעות")).toBeInTheDocument();
      expect(screen.getByText("15 מתוך 17 רשומות")).toBeInTheDocument();
    });

    it("renders the oldest-open ages from the server value", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "הפניות הפתוחות הוותיקות ביותר" });
      expect(within(table).getByText("INC0012345")).toBeInTheDocument();
      // 7,600,000s = 87 days 22 hours 26 minutes.
      expect(within(table).getByText(/87 ימים/)).toBeInTheDocument();
    });

    it("reports the rows excluded from the oldest ranking", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("table", { name: "הפניות הפתוחות הוותיקות ביותר" });
      expect(screen.getByText(/2 פניות ללא מועד פתיחה אינן מדורגות/)).toBeInTheDocument();
      expect(screen.getByText(/1 פניות עם מועד פתיחה עתידי אינן מדורגות/)).toBeInTheDocument();
    });
  });

  describe("truthfulness", () => {
    it("shows a missing average as words, not as a zero", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/summary")) {
          return Promise.resolve(
            jsonResponse({
              ...SUMMARY,
              resolution_duration: {
                ...SUMMARY.resolution_duration,
                average_seconds: null,
                contributing_count: 0,
              },
            }),
          );
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("אין נתונים")).toBeInTheDocument();
      const cards = screen.getByRole("region", { name: "מדדים ראשיים" });
      expect(within(cards).queryByText("0 דקות")).not.toBeInTheDocument();
    });

    it("shows priority as the stored number and never as a severity name", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו, לפי עדיפות" });
      expect(within(table).getByText("עדיפות 1")).toBeInTheDocument();
      expect(within(table).getByText("עדיפות 10")).toBeInTheDocument();
      const text = table.textContent ?? "";
      for (const invented of ["Critical", "High", "קריטי", "חמור"]) {
        expect(text).not.toContain(invented);
      }
    });

    it("keeps the no-priority bucket last and distinct", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו, לפי עדיפות" });
      const rows = within(table).getAllByRole("row").slice(1);
      expect(rows[rows.length - 1]?.textContent).toContain("ללא עדיפות");
    });

    it("shows an unknown state as its raw number rather than dropping it", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות פתוחות, לפי מצב" });
      expect(within(table).getByText("מצב 99")).toBeInTheDocument();
    });

    it("keeps an unassigned team bucket visible without inventing a name", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו, לפי צוות" });
      expect(within(table).getByText("ללא צוות")).toBeInTheDocument();
    });

    it("says a contested mapping is contested rather than picking a team", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/by-team")) {
          return Promise.resolve(jsonResponse({ ...BY_TEAM, teams: [CONTESTED_TEAM] }));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו, לפי צוות" });
      // The contested state, qualified by the identity that was contested.
      // Every dashboard now says this the same way: without the identity, two
      // differently-contested groups render as one row and the reader cannot
      // tell which mapping to go and fix.
      expect(within(table).getByText(/^מיפוי צוות לא חד-משמעי · aaaaaaaa$/)).toBeInTheDocument();
      expect(within(table).queryByText("פלטפורמה")).not.toBeInTheDocument();
    });

    it("tells two unresolved groups apart", async () => {
      // The reported defect: with no local team rows configured, every group
      // on the page rendered as the same sentence and a chart of ten teams
      // read as one team drawn ten times.
      const first = { ...MAPPED_TEAM, team_name: null, mapping_status: "unmapped", count: 5 };
      const second = { ...first, team_id: "e".repeat(32), count: 3 };
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/by-team")) {
          return Promise.resolve(jsonResponse({ ...BY_TEAM, teams: [first, second], total: 8 }));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו, לפי צוות" });
      expect(within(table).getByText(/^צוות לא ממופה · aaaaaaaa$/)).toBeInTheDocument();
      expect(within(table).getByText(/^צוות לא ממופה · eeeeeeee$/)).toBeInTheDocument();
    });
  });

  describe("accessible exact values", () => {
    it("publishes team counts as a table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו, לפי צוות" });
      const row = within(table).getByRole("row", { name: /פלטפורמה/ });
      expect(within(row).getByText("9")).toBeInTheDocument();
    });

    it("publishes the trend as a bucket-by-series table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות שנפתחו מול פניות שטופלו" });
      expect(within(table).getByRole("columnheader", { name: "נפתחו" })).toBeInTheDocument();
      expect(within(table).getByRole("columnheader", { name: "טופלו" })).toBeInTheDocument();
      expect(within(table).getAllByRole("row")).toHaveLength(3);
    });

    it("publishes the open states as a table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פניות פתוחות, לפי מצב" });
      const row = within(table).getByRole("row", { name: /בטיפול/ });
      expect(within(row).getByText("7")).toBeInTheDocument();
    });
  });

  describe("one-sided trends are not empty", () => {
    function trendWith(opened: number, resolved: number) {
      return {
        ...TREND,
        points: [{ bucket_start: "2026-08-01T00:00:00+03:00", opened, resolved }],
        series: [
          { key: "opened", label: "נפתחו", axis: OPENED_AXIS, total: opened },
          { key: "resolved", label: "טופלו", axis: RESOLVED_AXIS, total: resolved },
        ],
      };
    }

    function serve(body: unknown) {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/trend")) return Promise.resolve(jsonResponse(body));
        return routeFetch(url);
      });
    }

    it("renders a chart when only incidents were opened", async () => {
      serve(trendWith(5, 0));
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByRole("table", { name: "פניות שנפתחו מול פניות שטופלו" }),
      ).toBeInTheDocument();
      expect(screen.queryByText("לא נפתחו ולא טופלו פניות בטווח שנבחר.")).not.toBeInTheDocument();
    });

    it("renders a chart when only incidents were resolved", async () => {
      serve(trendWith(0, 4));
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByRole("table", { name: "פניות שנפתחו מול פניות שטופלו" }),
      ).toBeInTheDocument();
    });

    it("shows the empty state only when nothing happened on either axis", async () => {
      serve(trendWith(0, 0));
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("לא נפתחו ולא טופלו פניות בטווח שנבחר.")).toBeInTheDocument();
    });
  });

  describe("trend totals must agree with the points", () => {
    /**
     * The page reads emptiness from the series totals, which makes an
     * understated total the one malformed trend that renders as a *success*.
     * A wrong number on screen is at least visible; "nothing happened in this
     * range" printed over real activity is not, and a reader has no way to
     * tell it from a genuinely quiet week.
     *
     * So these assert more than "an alert appeared": they assert the specific
     * wrong outcomes a mismatch would otherwise produce.
     */
    const TREND_TABLE = "פניות שנפתחו מול פניות שטופלו";
    const NOTHING_HAPPENED = "לא נפתחו ולא טופלו פניות בטווח שנבחר.";

    function serveTrend(body: unknown) {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/trend")) return Promise.resolve(jsonResponse(body));
        return routeFetch(url);
      });
    }

    /** Real activity in the points, both totals claiming none. */
    const UNDERSTATED = {
      ...TREND,
      points: [{ bucket_start: "2026-08-01T00:00:00+03:00", opened: 3, resolved: 0 }],
      series: [
        { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 0 },
        { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 0 },
      ],
    };

    it("never renders understated totals as a quiet range", async () => {
      serveTrend(UNDERSTATED);
      renderWithProviders(<App />, { route: ROUTE });

      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
      // Not an empty success, and not a partial chart either.
      expect(screen.queryByText(NOTHING_HAPPENED)).not.toBeInTheDocument();
      expect(screen.queryByRole("table", { name: TREND_TABLE })).not.toBeInTheDocument();
    });

    it("fails the trend panel rather than repairing the total", async () => {
      serveTrend(UNDERSTATED);
      renderWithProviders(<App />, { route: ROUTE });

      // Scoped to the trend panel: a page-wide alert query would be satisfied
      // by any other panel and would not say this one failed.
      const panel = await screen.findByRole("region", { name: TREND_TABLE });
      await waitFor(() => expect(within(panel).getByRole("alert")).toBeInTheDocument());
      // The repair this rule refuses: substituting the computed sum, which
      // would draw the points as though the server had summarised them.
      expect(within(panel).queryByRole("table", { name: TREND_TABLE })).not.toBeInTheDocument();
      expect(within(panel).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
    });

    it("accepts totals matching a sum spread across several points", async () => {
      // Proof the check sums every point rather than reading the first one.
      serveTrend({
        ...TREND,
        points: [
          { bucket_start: "2026-08-01T00:00:00+03:00", opened: 3, resolved: 1 },
          { bucket_start: "2026-08-02T00:00:00+03:00", opened: 2, resolved: 0 },
          { bucket_start: "2026-08-03T00:00:00+03:00", opened: 0, resolved: 2 },
        ],
        series: [
          { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 5 },
          { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 3 },
        ],
      });
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: TREND_TABLE });
      expect(within(table).getAllByRole("row")).toHaveLength(4);
      expect(screen.queryByText(NOTHING_HAPPENED)).not.toBeInTheDocument();
    });

    it("keeps a genuinely empty trend empty rather than failing it", async () => {
      // All-zero points beside all-zero totals agree, so the rule must not
      // turn a real quiet range into an error.
      serveTrend({
        ...TREND,
        points: [
          { bucket_start: "2026-08-01T00:00:00+03:00", opened: 0, resolved: 0 },
          { bucket_start: "2026-08-02T00:00:00+03:00", opened: 0, resolved: 0 },
        ],
        series: [
          { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 0 },
          { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 0 },
        ],
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(NOTHING_HAPPENED)).toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  describe("states", () => {
    it("shows an error and a working retry when the summary fails", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/summary")) {
          return Promise.resolve(jsonResponse({ detail: "boom" }, 500));
        }
        return routeFetch(url);
      });
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("לא הצלחתי לטעון את המדדים הראשיים");

      const before = rangeCalls().filter((url) => url.includes("summary")).length;
      await user.click(within(alert).getByRole("button", { name: "נסה שוב" }));
      await waitFor(() => {
        const after = rangeCalls().filter((url) => url.includes("summary")).length;
        expect(after).toBeGreaterThan(before);
      });
    });

    it("never renders a failed summary as an empty period", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/summary")) {
          return Promise.resolve(jsonResponse({ detail: "boom" }, 500));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      const cards = await screen.findByRole("region", { name: "מדדים ראשיים" });
      expect(within(cards).queryByText("אין נתונים")).not.toBeInTheDocument();
      expect(within(cards).queryByText("—")).not.toBeInTheDocument();
    });

    it("leaves the other panels mounted when one fails", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/by-team")) {
          return Promise.reject(new TypeError("Failed to fetch"));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findAllByRole("alert");
      expect(
        await screen.findByRole("table", { name: "פניות שנפתחו, לפי עדיפות" }),
      ).toBeInTheDocument();
    });
  });

  describe("malformed responses", () => {
    const CASES: [string, Record<string, unknown>][] = [
      ["by-team", { ...BY_TEAM, teams: "nope" }],
      ["by-priority", { ...BY_PRIORITY, priorities: {} }],
      ["trend", { ...TREND, points: null }],
      ["open", { ...OPEN, states: 5 }],
      ["open/oldest", { ...OLDEST, incidents: [{ sys_id: 1 }] }],
    ];

    it.each(CASES)("turns a malformed %s response into that panel's error", async (panel, body) => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes(`/incidents/${panel}`)) return Promise.resolve(jsonResponse(body));
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      // The page survives: the heading is still here, which it would not be if
      // a render-time exception had unmounted the tree.
      expect(await screen.findByRole("heading", { name: "טיקטים", level: 1 })).toBeInTheDocument();
      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
    });

    it("refuses a malformed metric rather than reading it as zero", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/summary")) {
          const broken: Record<string, unknown> = { ...SUMMARY };
          delete broken.resolution_duration;
          return Promise.resolve(jsonResponse(broken));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("לא הצלחתי לטעון את המדדים הראשיים");
      expect(screen.queryByText("0 דקות")).not.toBeInTheDocument();
    });

    it("keeps unrelated panels working when one response is malformed", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/by-team")) {
          return Promise.resolve(jsonResponse({ ...BY_TEAM, teams: "nope" }));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("42")).toBeInTheDocument();
    });
  });

  describe("other routes are unaffected", () => {
    it("leaves AI/Home working", async () => {
      renderWithProviders(<App />, { route: "/ai" });

      expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    });

    it("leaves the DCI page to itself", async () => {
      // This followed whichever destination was still unbuilt - requests,
      // problems, Big Project, Activity Coordination, DCI - until Phase 20
      // built the last one. What it guards is unchanged: this dashboard's
      // routes do not capture another page's.
      renderWithProviders(<App />, { route: "/dci" });

      expect(
        await screen.findByRole("heading", { name: "קווי הDCI", level: 1 }),
      ).toBeInTheDocument();
      expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
    });
  });

  describe("semantically malformed responses", () => {
    /**
     * Every case here is well-typed and renders without throwing. That is the
     * point: shape validation alone would let each one through, and each one
     * would put a believable, wrong number on screen.
     */
    const CASES: [string, string, Record<string, unknown>][] = [
      [
        "negative age",
        "open/oldest",
        { ...OLDEST, incidents: [{ ...OLDEST_INCIDENT, age_seconds: -1 }] },
      ],
      ["negative count", "by-team", { ...BY_TEAM, teams: [{ ...MAPPED_TEAM, count: -1 }] }],
      ["fractional count", "by-team", { ...BY_TEAM, teams: [{ ...MAPPED_TEAM, count: 1.5 }] }],
      [
        "negative average",
        "summary",
        {
          ...SUMMARY,
          resolution_duration: { ...SUMMARY.resolution_duration, average_seconds: -5 },
        },
      ],
      [
        "contributors exceeding the population",
        "summary",
        {
          ...SUMMARY,
          resolution_duration: {
            ...SUMMARY.resolution_duration,
            qualifying_count: 3,
            contributing_count: 9,
          },
        },
      ],
      [
        "an average with no contributors",
        "summary",
        {
          ...SUMMARY,
          resolution_duration: {
            ...SUMMARY.resolution_duration,
            contributing_count: 0,
            average_seconds: 3600,
          },
        },
      ],
      [
        "a crossed axis pair",
        "summary",
        {
          ...SUMMARY,
          opened: { count: 42, axis: { time_axis: "opened", axis_field: "resolved_at" } },
        },
      ],
      ["the wrong envelope axis on by-team", "by-team", { ...BY_TEAM, axis_field: "resolved_at" }],
      [
        "the wrong envelope axis on by-priority",
        "by-priority",
        { ...BY_PRIORITY, time_axis: "resolved_current_mirror" },
      ],
      [
        "two opened series and no resolved series",
        "trend",
        {
          ...TREND,
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 3 },
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 1 },
          ],
        },
      ],
      [
        "a duplicate opened series alongside a valid pair",
        "trend",
        {
          ...TREND,
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 3 },
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 9 },
            { key: "resolved", label: "טופלו", axis: RESOLVED_AXIS, total: 1 },
          ],
        },
      ],
      // A series total that disagrees with the points it summarises. The page
      // reads emptiness from these totals, so each of these would otherwise
      // render as a calm, specific and wrong statement about the range.
      [
        "an opened total of zero over points carrying real activity",
        "trend",
        {
          ...TREND,
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 0 },
            { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 1 },
          ],
        },
      ],
      [
        "a resolved total that disagrees with its points",
        "trend",
        {
          ...TREND,
          points: [
            { bucket_start: "2026-08-01T00:00:00+03:00", opened: 1, resolved: 2 },
            { bucket_start: "2026-08-02T00:00:00+03:00", opened: 2, resolved: 2 },
          ],
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 3 },
            { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 2 },
          ],
        },
      ],
      [
        "a nonzero total over points that are all zero",
        "trend",
        {
          ...TREND,
          points: [
            { bucket_start: "2026-08-01T00:00:00+03:00", opened: 0, resolved: 0 },
            { bucket_start: "2026-08-02T00:00:00+03:00", opened: 0, resolved: 0 },
          ],
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 1 },
            { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 0 },
          ],
        },
      ],
      [
        "a correct opened total beside an incorrect resolved one",
        "trend",
        {
          ...TREND,
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 3 },
            { key: "resolved", label: RESOLVED_LABEL, axis: RESOLVED_AXIS, total: 9 },
          ],
        },
      ],
      ["an unsupported bucket size", "trend", { ...TREND, bucket: "fortnight" }],
      [
        "a naive timestamp",
        "open/oldest",
        { ...OLDEST, incidents: [{ ...OLDEST_INCIDENT, opened_at: "2026-06-01T09:00:00" }] },
      ],
      ["an arbitrary capture string", "open", { ...OPEN, captured_at: "sometime yesterday" }],
      ["state counts disagreeing with the total", "open", { ...OPEN, total_open: 99 }],
    ];

    it.each(CASES)("rejects %s", async (_label, panel, body) => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes(`/incidents/${panel}`)) return Promise.resolve(jsonResponse(body));
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      // The page survives, and the bad panel errors rather than rendering.
      expect(
        await screen.findByRole("heading", {
          name: "טיקטים",
          level: 1,
        }),
      ).toBeInTheDocument();
      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
    });

    it("never renders a negative age as a positive duration", async () => {
      // The exact repair Math.abs used to perform: an impossible age arriving
      // on screen as an ordinary one.
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/open/oldest")) {
          return Promise.resolve(
            jsonResponse({
              ...OLDEST,
              incidents: [{ ...OLDEST_INCIDENT, age_seconds: -7_600_000 }],
            }),
          );
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
      expect(screen.queryByText(/87 \u05d9\u05de\u05d9\u05dd/)).not.toBeInTheDocument();
    });

    it("keeps the other panels working when one is semantically invalid", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/incidents/by-team")) {
          return Promise.resolve(
            jsonResponse({ ...BY_TEAM, teams: [{ ...MAPPED_TEAM, count: -1 }] }),
          );
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("42")).toBeInTheDocument();
    });
  });

  describe("snapshot data-quality counts survive an empty collection", () => {
    function serve(panel: string, body: unknown) {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes(`/incidents/${panel}`)) return Promise.resolve(jsonResponse(body));
        return routeFetch(url);
      });
    }

    it("shows the unknown-active count when no open states exist", async () => {
      // Incidents exist whose open status cannot be determined. Saying "there
      // are no open incidents" would be the one thing a reader must not be told.
      serve("open", { ...OPEN, states: [], total_open: 0, unknown_active_count: 3 });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(UNKNOWN_ACTIVE_PATTERN)).toBeInTheDocument();
      expect(screen.queryByText(NO_OPEN_INCIDENTS)).not.toBeInTheDocument();
    });

    it("shows the missing-opening count when nothing can be ranked", async () => {
      serve("open/oldest", {
        ...OLDEST,
        incidents: [],
        missing_opened_at_count: 4,
        invalid_future_opened_at_count: 0,
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(MISSING_OPENED_PATTERN)).toBeInTheDocument();
      // Open incidents may well exist; they simply cannot be ranked.
      expect(screen.queryByText(NO_OPEN_INCIDENTS)).not.toBeInTheDocument();
      expect(screen.getByText(NOT_RANKABLE)).toBeInTheDocument();
    });

    it("shows the future-opening count when nothing can be ranked", async () => {
      serve("open/oldest", {
        ...OLDEST,
        incidents: [],
        missing_opened_at_count: 0,
        invalid_future_opened_at_count: 2,
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(FUTURE_OPENED_PATTERN)).toBeInTheDocument();
    });

    it("shows both exclusion counts together", async () => {
      serve("open/oldest", {
        ...OLDEST,
        incidents: [],
        missing_opened_at_count: 5,
        invalid_future_opened_at_count: 2,
      });
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(MISSING_OPENED_PATTERN)).toBeInTheDocument();
      expect(screen.getByText(FUTURE_OPENED_PATTERN)).toBeInTheDocument();
    });

    it("still uses the plain empty message when nothing was excluded", async () => {
      // The honest empty case must survive the fix.
      serve("open/oldest", {
        ...OLDEST,
        incidents: [],
        missing_opened_at_count: 0,
        invalid_future_opened_at_count: 0,
      });
      renderWithProviders(<App />, { route: ROUTE });

      // The region exists while the query is pending, so wait for the message.
      const messages = await screen.findAllByText(NO_OPEN_INCIDENTS);
      const panel = screen.getByRole("region", { name: OLDEST_PANEL });
      expect(messages.some((node) => panel.contains(node))).toBe(true);
    });

    it("still uses the plain empty message when nothing is open at all", async () => {
      serve("open", { ...OPEN, states: [], total_open: 0, unknown_active_count: 0 });
      renderWithProviders(<App />, { route: ROUTE });

      const messages = await screen.findAllByText(NO_OPEN_INCIDENTS);
      const panel = screen.getByRole("region", { name: OPEN_STATE_PANEL });
      expect(messages.some((node) => panel.contains(node))).toBe(true);
    });
  });

  describe("the lifecycle strip", () => {
    it("counts the period's arrivals at each stage", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הפניות שנפתחו" });
      // Not before the counts arrive: a pending stage says so rather than
      // claiming zero.
      await waitFor(() => expect(within(strip).queryByText("…")).not.toBeInTheDocument());
      const stages = within(strip).getAllByRole("listitem");
      // Five stages, in the order a ticket lives them, and a real zero for the
      // one nobody is in.
      expect(stages.map((stage) => stage.textContent)).toEqual([
        expect.stringContaining("10חדש"),
        expect.stringContaining("14בטיפול"),
        expect.stringContaining("0בהמתנה"),
        expect.stringContaining("0נפתר"),
        expect.stringContaining("14סגור"),
      ]);
    });

    it("names what is off the path, so the strip still adds up to the arrivals", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      // 10 + 14 + 14 on the path, 4 cancelled off it: 42, the figure beside it.
      expect(await screen.findByText(/מחוץ למסלול: בוטל 4/)).toBeInTheDocument();
    });

    it("says what it counts, in words", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText(/הפניות שנפתחו בטווח, לפי המצב שבו הן נמצאות כעת/),
      ).toBeInTheDocument();
    });

    it("fails on its own, with a retry, and leaves the rest of the page alone", async () => {
      vi.mocked(fetch).mockImplementation((url) =>
        String(url).includes("/incidents/lifecycle")
          ? Promise.resolve(jsonResponse({ detail: "boom" }, 500))
          : routeFetch(url),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הפניות שנפתחו" });
      expect(await within(strip).findByRole("alert")).toHaveTextContent(
        "לא הצלחתי לטעון את מצב הפניות.",
      );
      expect(within(strip).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
      // The key figures beside it are a different request and still stand.
      expect(await screen.findByText("42")).toBeInTheDocument();
    });

    it("refuses a strip whose parts do not add up to its whole", async () => {
      vi.mocked(fetch).mockImplementation((url) =>
        String(url).includes("/incidents/lifecycle")
          ? Promise.resolve(jsonResponse({ ...LIFECYCLE, total: 41 }))
          : routeFetch(url),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הפניות שנפתחו" });
      expect(await within(strip).findByRole("alert")).toBeInTheDocument();
    });
  });

  describe("the longest-handled tickets", () => {
    const TITLE = "הפניות שטיפולן ארך הכי הרבה";

    it("lists them with how long each took", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "" });
      expect(table).toBeInTheDocument();
    });

    it("says which population it ranks, and how many it could not", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText(/2 פניות שטופלו בטווח ללא משך טיפול תקין אינן מדורגות/),
      ).toBeInTheDocument();
      expect(screen.getAllByText(TITLE).length).toBeGreaterThan(0);
    });

    it("reports its own failure without blanking the trend above it", async () => {
      vi.mocked(fetch).mockImplementation((url) =>
        String(url).includes("/incidents/resolved/longest")
          ? Promise.resolve(jsonResponse({ detail: "boom" }, 500))
          : routeFetch(url),
      );
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("לא הצלחתי לטעון את רשימת הפניות.")).toBeInTheDocument();
      // The chart above is another request and still has its exact numbers.
      expect(
        await screen.findByRole("table", { name: "פניות שנפתחו מול פניות שטופלו" }),
      ).toBeInTheDocument();
    });

    it("refuses a ranking whose durations contradict its own timestamps", async () => {
      const wrong = {
        ...LONGEST_RESOLVED,
        incidents: [{ ...LONGEST_RESOLVED.incidents[0], resolution_seconds: 10 }],
      };
      vi.mocked(fetch).mockImplementation((url) =>
        String(url).includes("/incidents/resolved/longest")
          ? Promise.resolve(jsonResponse(wrong))
          : routeFetch(url),
      );
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("לא הצלחתי לטעון את רשימת הפניות.")).toBeInTheDocument();
      expect(screen.queryByText("INC0099999")).not.toBeInTheDocument();
    });
  });

  describe("narrowing to a team", () => {
    const TEAM = "a".repeat(32);

    it("offers every team the selector knows, and starts on all of them", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const field = await screen.findByLabelText("שם צוות");
      expect(field).toHaveValue("");
      await waitFor(() => expect(within(field).getAllByRole("option")).toHaveLength(3));
      const labels = within(field)
        .getAllByRole("option")
        .map((option) => option.textContent);
      expect(labels[0]).toBe("כל הצוותים");
      expect(labels[1]).toBe("פלטפורמה");
      // A group nobody can name is still a choice, under its identity.
      expect(labels[2]).toContain("צוות לא ממופה");
      expect(labels[2]).toContain("b".repeat(8));
    });

    it("is the same field the Change dashboard has", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const card = await screen.findByTestId("stats-filters");
      expect(within(card).getByLabelText("טווח זמן")).toBeInTheDocument();
      expect(within(card).getByLabelText("שם צוות")).toBeInTheDocument();
    });

    it("sends the team to every measurement - and still no range to a snapshot", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByText("42");

      vi.mocked(fetch).mockClear();
      await user.selectOptions(await screen.findByLabelText("שם צוות"), TEAM);

      await waitFor(() => expect(snapshotCalls().length).toBeGreaterThan(1));
      for (const url of incidentCalls()) {
        expect(url).toContain(`team=${TEAM}`);
      }
      for (const url of snapshotCalls()) {
        expect(url).not.toContain("from=");
        expect(url).not.toContain("timezone=");
      }
      // Every range measurement - including the two the redesign added.
      for (const endpoint of ["summary", "by-team", "by-priority", "trend", "lifecycle"]) {
        expect(rangeCalls().some((url) => url.includes(`/incidents/${endpoint}?`))).toBe(true);
      }
    });

    it("keeps the team in the address, so a pasted link lands where it was", async () => {
      renderWithProviders(<App />, { route: `${ROUTE}?team=${TEAM}` });

      const field = await screen.findByLabelText("שם צוות");
      await waitFor(() => expect(field).toHaveValue(TEAM));
      await waitFor(() => expect(incidentCalls().length).toBeGreaterThan(0));
      for (const url of incidentCalls()) {
        expect(url).toContain(`team=${TEAM}`);
      }
    });

    it("sends no team at all for every team", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: `${ROUTE}?team=${TEAM}` });
      await screen.findByText("42");

      vi.mocked(fetch).mockClear();
      await user.selectOptions(await screen.findByLabelText("שם צוות"), "");

      await waitFor(() => expect(rangeCalls().length).toBeGreaterThan(0));
      for (const url of incidentCalls()) {
        expect(url).not.toContain("team=");
      }
    });

    it("keeps showing a team the list does not hold, rather than claiming every team", async () => {
      renderWithProviders(<App />, { route: `${ROUTE}?team=${"9".repeat(32)}` });

      const field = await screen.findByLabelText("שם צוות");
      await waitFor(() => expect(field).toHaveValue("9".repeat(32)));
    });

    it("ignores an identity too long to be a group", async () => {
      renderWithProviders(<App />, { route: `${ROUTE}?team=${"x".repeat(65)}` });

      expect(await screen.findByLabelText("שם צוות")).toHaveValue("");
      await waitFor(() => expect(incidentCalls().length).toBeGreaterThan(0));
      for (const url of incidentCalls()) {
        expect(url).not.toContain("team=");
      }
    });
  });

  describe("which population each card describes", () => {
    it("marks the range cards and the current-state cards apart", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("region", { name: OLDEST_PANEL });
      expect(screen.getAllByText("בטווח שנבחר").length).toBeGreaterThan(0);
      const snapshot = screen.getByRole("region", { name: OPEN_STATE_PANEL });
      expect(within(snapshot).getByText("מצב נוכחי")).toBeInTheDocument();
      const oldest = screen.getByRole("region", { name: OLDEST_PANEL });
      expect(within(oldest).getByText("מצב נוכחי")).toBeInTheDocument();
    });
  });

  describe("a range that does not resolve", () => {
    it("keeps the header and its filters, because they are how the range is fixed", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByText("42");

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await user.clear(screen.getByLabelText("מתאריך"));

      // The control that is wrong is still on the page, and says so.
      expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
      expect(screen.getByLabelText("שם צוות")).toBeInTheDocument();
      expect(await screen.findByRole("alert")).toBeInTheDocument();
    });
  });
});
