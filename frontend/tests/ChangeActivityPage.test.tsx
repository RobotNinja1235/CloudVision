/**
 * The Change Activity dashboard.
 *
 * The failure modes worth testing here all render convincingly. A chart of
 * zeroes looks like real data showing nothing happened. A dropped unmapped
 * team looks like a smaller organisation. A previous range's numbers under a
 * new range's heading look entirely current. So these assert meaning, not that
 * something appeared.
 *
 * Recharts measures its container, which jsdom reports as zero, so the SVG is
 * not asserted on directly. What is asserted is everything the page decides:
 * which requests it makes, which values it formats, which states it shows, and
 * what it refuses to display.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/changes";
const UI_CONFIG = { timezone: "Asia/Jerusalem" };

const APPLIED = {
  start: "2026-08-01T00:00:00+03:00",
  end: "2026-09-01T00:00:00+03:00",
  timezone: "Asia/Jerusalem",
};

function average(value: number | null, unit: string, qualifying = 4, contributing = 4) {
  return {
    average: value,
    unit,
    qualifying_count: qualifying,
    contributing_count: contributing,
  };
}

const SUMMARY = {
  applied_range: APPLIED,
  completed_count: 12,
  scheduled_count: 20,
  unused_percent: average(18.5, "percent"),
  exceeded_percent: average(4.25, "percent"),
  delay: average(7200, "seconds"),
  on_time_rate: average(0.75, "ratio"),
};

const MAPPED_TEAM = {
  team_id: "a".repeat(32),
  team_name: "פלטפורמה",
  mapping_status: "mapped",
  unused_percent: average(20, "percent"),
  exceeded_percent: average(0, "percent"),
  delay: average(3600, "seconds"),
  planned_duration: average(14400, "seconds"),
  actual_duration: average(10800, "seconds"),
  on_time_rate: average(1, "ratio"),
  record_count: 4,
};

/** The same group, claimed by two active local teams. */
const CONTESTED_TEAM = {
  ...MAPPED_TEAM,
  team_name: null,
  mapping_status: "ambiguous",
};

const BY_TEAM = {
  applied_range: APPLIED,
  time_axis: "execution_end",
  axis_field: "db_actual_end_date",
  teams: [
    {
      team_id: "a".repeat(32),
      team_name: "פלטפורמה",
      mapping_status: "mapped",
      unused_percent: average(20, "percent"),
      exceeded_percent: average(0, "percent"),
      delay: average(3600, "seconds"),
      planned_duration: average(14400, "seconds"),
      actual_duration: average(10800, "seconds"),
      on_time_rate: average(1, "ratio"),
      record_count: 4,
    },
    {
      team_id: "b".repeat(32),
      team_name: null,
      mapping_status: "unmapped",
      unused_percent: average(null, "percent", 2, 0),
      exceeded_percent: average(null, "percent", 2, 0),
      delay: average(null, "seconds", 2, 0),
      planned_duration: average(null, "seconds", 2, 0),
      actual_duration: average(null, "seconds", 2, 0),
      on_time_rate: average(null, "ratio", 2, 0),
      record_count: 2,
    },
  ],
};

const BY_TYPE = {
  applied_range: APPLIED,
  time_axis: "planned_start",
  axis_field: "start_date",
  types: [
    // ChangeForge removed the "unclassified" category: a change with no
    // classification does not contribute to a type metric at all, so
    // `type_key` is never null and the total is the classified total.
    { type_key: "תחזוקה", label: "תחזוקה", sort_order: 10, count: 6 },
    { type_key: "שדרוג", label: "שדרוג", sort_order: 20, count: 2 },
  ],
  total: 8,
};

const VOLUME = {
  applied_range: APPLIED,
  time_axis: "planned_start",
  axis_field: "start_date",
  teams: [{ team_id: "a".repeat(32), team_name: "פלטפורמה", mapping_status: "mapped", count: 8 }],
  total: 8,
};

const TREND = {
  applied_range: APPLIED,
  time_axis: "planned_start",
  axis_field: "start_date",
  bucket: "day",
  points: [
    { bucket_start: "2026-08-01T00:00:00+03:00", counts: { תחזוקה: 2 }, total: 2 },
    { bucket_start: "2026-08-02T00:00:00+03:00", counts: { תחזוקה: 0 }, total: 0 },
  ],
  types: [{ type_key: "תחזוקה", label: "תחזוקה", sort_order: 10, count: 2 }],
};

const DELAYED = {
  applied_range: APPLIED,
  time_axis: "execution_end",
  axis_field: "db_actual_end_date",
  activities: [
    {
      sys_id: "c".repeat(32),
      number: "CHG0012345",
      short_description: "database migration",
      team_id: "a".repeat(32),
      team_name: "פלטפורמה",
      mapping_status: "mapped",
      delay_seconds: 90000,
    },
  ],
};

/** Answers whichever panel asked. */
function routeFetch(url: unknown) {
  const path = String(url);
  if (path.includes("/ui-config")) return Promise.resolve(jsonResponse(UI_CONFIG));
  if (path.includes("/analytics/changes/summary")) return Promise.resolve(jsonResponse(SUMMARY));
  if (path.includes("/analytics/changes/by-team")) return Promise.resolve(jsonResponse(BY_TEAM));
  if (path.includes("/analytics/changes/by-type")) return Promise.resolve(jsonResponse(BY_TYPE));
  if (path.includes("/analytics/changes/volume")) return Promise.resolve(jsonResponse(VOLUME));
  if (path.includes("/analytics/changes/trend")) return Promise.resolve(jsonResponse(TREND));
  if (path.includes("/analytics/changes/longest-delayed"))
    return Promise.resolve(jsonResponse(DELAYED));
  return Promise.resolve(jsonResponse({}));
}

function analyticsCalls(): string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes("/analytics/"));
}

describe("Change Activity dashboard", () => {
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

      expect(
        await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 }),
      ).toBeInTheDocument();
      expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
    });

    it("renders inside the shared shell with the time filter", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 });
      expect(screen.getByRole("banner", { name: "כותרת CloudVision" })).toBeInTheDocument();
      expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
    });

    it("marks the dashboard route as the active navigation item", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const link = await screen.findByRole("link", { name: /פעילויות שינוי/ });
      await waitFor(() => expect(link.className).toContain("app-nav__link--active"));
      expect(link.className).not.toContain("app-nav__link--planned");
    });
  });

  describe("values come from the API", () => {
    it("renders the summary numbers the backend computed", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("12")).toBeInTheDocument();
      expect(screen.getByText("20")).toBeInTheDocument();
      expect(screen.getByText("18.50%")).toBeInTheDocument();
      expect(screen.getByText("75.0%")).toBeInTheDocument();
    });

    it("formats a duration rather than showing raw seconds", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("2 שעות")).toBeInTheDocument();
      expect(screen.queryByText("7200")).not.toBeInTheDocument();
    });

    it("shows how much of the population contributed to an average", async () => {
      // "18.5%" over four of four records is a different claim from the same
      // figure over four of forty.
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findAllByText(/מתוך 4 רשומות/)).not.toHaveLength(0);
    });

    it("renders the longest-delayed records with LTR identifiers", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const number = await screen.findByText("CHG0012345");
      expect(number).toHaveAttribute("dir", "ltr");
      expect(screen.getByText("database migration")).toBeInTheDocument();
      expect(screen.getByText("1 ימים ו-1 שעות")).toBeInTheDocument();
    });
  });

  describe("truthfulness", () => {
    it("never presents the unused percentage as utilisation", async () => {
      // Phase 11 shipped that inversion as CV-11-010. 20% unused describes a
      // change that used 80% of its window.
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 });
      expect(screen.getAllByText(/שלא נוצל/).length).toBeGreaterThan(0);
      expect(screen.queryByText(/אחוז הניצול/)).not.toBeInTheDocument();
    });

    it("shows a missing average as words, not as a zero", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      // The unmapped team has no value for any metric; the table says so.
      expect(await screen.findAllByText("אין נתונים")).not.toHaveLength(0);
    });

    it("keeps an unmapped team visible without inventing a name", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("צוות לא ממופה")).toBeInTheDocument();
    });

    it("does not claim records were excluded from the selected range", async () => {
      // A record with no axis timestamp has no position on that axis, so no
      // range includes or excludes it. The old wording said otherwise beside
      // range-scoped numbers, and the number never moved when the range did.
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 });
      expect(screen.queryByText(/רשומות אינן מוצגות/)).not.toBeInTheDocument();
    });

    it("discloses that scheduled figures include cancelled activities", async () => {
      // The population is deliberate - a change that was booked and called off
      // was still planned - but nobody would infer it from a bar chart.
      renderWithProviders(<App />, { route: ROUTE });

      const disclosures = await screen.findAllByText("הנתונים כוללים פעילויות מתוכננות שבוטלו.");
      expect(disclosures.length).toBeGreaterThan(0);
    });

    it("states the time axis each panel filtered on", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 });
      expect(screen.getAllByText("לפי מועד סיום הביצוע").length).toBeGreaterThan(0);
      expect(screen.getAllByText("לפי מועד ההתחלה המתוכנן").length).toBeGreaterThan(0);
    });

    it("shows the applied window", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(/הטווח שהוחל/)).toBeInTheDocument();
    });
  });

  describe("the browser does not aggregate", () => {
    it("asks the API for each metric instead of computing one", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const called = analyticsCalls();
      for (const panel of ["summary", "by-team", "by-type", "volume", "trend", "longest-delayed"]) {
        expect(called.some((url) => url.includes(`/analytics/changes/${panel}`))).toBe(true);
      }
    });

    it("sends the normalised range as query parameters", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const [first] = analyticsCalls();
      expect(first).toBeDefined();
      const url = new URL(first as string, "http://localhost");
      expect(url.searchParams.get("from")).toBeTruthy();
      expect(url.searchParams.get("to")).toBeTruthy();
      expect(url.searchParams.get("timezone")).toBe("Asia/Jerusalem");
    });

    it("never requests the change mirror directly", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const called = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
      expect(called.some((url) => url.includes("/changes?") || url.endsWith("/changes"))).toBe(
        false,
      );
    });

    it("makes no assistant call", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const called = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
      expect(called.some((url) => url.includes("/ai/"))).toBe(false);
    });
  });

  describe("range changes", () => {
    it("issues a new request when the preset changes", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const before = analyticsCalls().length;

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");

      await waitFor(() => expect(analyticsCalls().length).toBeGreaterThan(before));
    });

    it("requests a different window after the preset changes", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const [first] = analyticsCalls();
      const firstFrom = new URL(first as string, "http://localhost").searchParams.get("from");

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");

      await waitFor(() => {
        const latest = analyticsCalls().at(-1) as string;
        const from = new URL(latest, "http://localhost").searchParams.get("from");
        expect(from).not.toBe(firstFrom);
      });
    });

    it("keys each query by the range so an old response cannot replace a new one", async () => {
      /*
       * The property, stated through the cache rather than through timing.
       * Because the range is part of the key, a response for the previous
       * window belongs to a different cache entry and can never be committed
       * as the current window's data - so there is no race to lose.
       */
      const user = userEvent.setup();
      const { queryClient } = renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      const firstKeys = queryClient
        .getQueryCache()
        .getAll()
        .map((query) => JSON.stringify(query.queryKey));

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");

      await waitFor(() => {
        const keys = queryClient
          .getQueryCache()
          .getAll()
          .map((query) => JSON.stringify(query.queryKey));
        expect(keys.some((key) => !firstKeys.includes(key))).toBe(true);
      });
    });
  });

  describe("states", () => {
    it("shows a loading state rather than a chart of zeroes", async () => {
      vi.mocked(fetch).mockImplementation((url) =>
        String(url).includes("/ui-config")
          ? Promise.resolve(jsonResponse(UI_CONFIG))
          : new Promise(() => {}),
      );

      renderWithProviders(<App />, { route: ROUTE });

      const statuses = await screen.findAllByRole("status");
      expect(statuses.length).toBeGreaterThan(0);
      expect(screen.queryByText("0")).not.toBeInTheDocument();
    });

    it("shows a truthful empty state for a range with no data", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/ui-config")) return Promise.resolve(jsonResponse(UI_CONFIG));
        if (path.includes("by-team"))
          return Promise.resolve(jsonResponse({ ...BY_TEAM, teams: [] }));
        return routeFetch(url);
      });

      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findAllByText("אין נתונים בטווח שנבחר.")).not.toHaveLength(0);
    });

    it("offers a retry when a panel fails, without taking the page down", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("by-team")) return Promise.reject(new TypeError("Failed to fetch"));
        return routeFetch(url);
      });

      renderWithProviders(<App />, { route: ROUTE });

      // Four panels read by-team, and each owns its own state - so a single
      // failed request produces four independent retries rather than one
      // page-wide error that takes the working panels with it.
      const alerts = await screen.findAllByRole("alert");
      expect(alerts.length).toBeGreaterThan(1);
      for (const alert of alerts) {
        expect(within(alert).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
      }
      // The rest of the dashboard is unaffected: the summary still shows its
      // numbers, and the by-type panel is present rather than in an error
      // state. (Its chart labels live inside an SVG jsdom never lays out.)
      expect(screen.getByText("12")).toBeInTheDocument();
      const byType = screen.getByRole("region", { name: "פעילויות לפי סוג" });
      expect(within(byType).queryByRole("alert")).not.toBeInTheDocument();
    });

    it("reports an invalid custom range instead of querying", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await user.clear(screen.getByLabelText("עד תאריך"));
      await user.type(screen.getByLabelText("עד תאריך"), "2020-01-01");

      const before = analyticsCalls().length;
      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
      expect(analyticsCalls().length).toBe(before);
    });
  });

  describe("accessibility", () => {
    it("gives the page a single main landmark", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 });
      expect(screen.getAllByRole("main")).toHaveLength(1);
    });

    it("labels every panel", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("12");
      expect(screen.getByRole("region", { name: "פעילויות לפי סוג" })).toBeInTheDocument();
    });

    it("renders the delayed activities as a real table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByText("CHG0012345");
      const [firstTable] = screen.getAllByRole("table");
      expect(firstTable).toBeDefined();
      expect(within(firstTable as HTMLElement).getAllByRole("columnheader").length).toBeGreaterThan(
        0,
      );
    });
  });

  describe("other routes are unaffected", () => {
    it("leaves AI/Home working", async () => {
      renderWithProviders(<App />, { route: "/ai" });

      expect(await screen.findByLabelText("שאלה לעוזר")).toBeInTheDocument();
      expect(screen.queryByLabelText("טווח זמן")).not.toBeInTheDocument();
    });

    it("leaves the other statistics destinations as placeholders", async () => {
      // Moved from /statistics/requests to /statistics/problems when Phase 15
      // shipped: the assertion is about whatever is still unbuilt.
      renderWithProviders(<App />, { route: "/statistics/problems" });

      expect(await screen.findByText(/שלב 16/)).toBeInTheDocument();
    });
  });

  describe("mapping honesty", () => {
    /** Serves a by-team response whose one group is contested locally. */
    function ambiguousFetch(url: unknown) {
      const path = String(url);
      if (path.includes("/analytics/changes/by-team")) {
        return Promise.resolve(
          jsonResponse({
            ...BY_TEAM,
            teams: [{ ...CONTESTED_TEAM }],
          }),
        );
      }
      return routeFetch(url);
    }

    it("says a contested mapping is contested, rather than picking a team", async () => {
      // Two active teams claim this ServiceNow group. Showing either name
      // would be a confident, unfounded attribution - and invisible as an
      // error to whoever reads the chart.
      vi.stubGlobal("fetch", vi.fn(ambiguousFetch));
      renderWithProviders(<App />, { route: ROUTE });

      // Every by-team panel names this group, so the label is expected more
      // than once; what matters is that no panel shows a real team name.
      expect((await screen.findAllByText("מיפוי צוות לא חד-משמעי")).length).toBeGreaterThan(0);
      const panel = screen.getByRole("region", {
        name: "משך מתוכנן מול משך בפועל, לפי צוות",
      });
      expect(within(panel).queryByText("פלטפורמה")).not.toBeInTheDocument();
    });

    it("keeps an ambiguous mapping distinct from an unmapped one", async () => {
      // Collapsing the two would hide the actionable problem: an unmapped
      // group needs a team added, a contested one needs a decision.
      vi.stubGlobal("fetch", vi.fn(ambiguousFetch));
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findAllByText("מיפוי צוות לא חד-משמעי");
      const panel = screen.getByRole("region", {
        name: "משך מתוכנן מול משך בפועל, לפי צוות",
      });
      expect(within(panel).queryByText("צוות לא ממופה")).not.toBeInTheDocument();
    });
  });

  describe("summary failures", () => {
    function summaryFails(url: unknown) {
      const path = String(url);
      if (path.includes("/analytics/changes/summary")) {
        return Promise.resolve(jsonResponse({ detail: "boom" }, 500));
      }
      return routeFetch(url);
    }

    it("shows an error instead of dashes when the summary request fails", async () => {
      // Em dashes and "אין נתונים" are what a *successful* request over a
      // quiet period looks like. Rendering a failure the same way turns "we
      // could not ask" into "we asked, and the answer was nothing".
      vi.stubGlobal("fetch", vi.fn(summaryFails));
      renderWithProviders(<App />, { route: ROUTE });

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("לא הצלחתי לטעון את המדדים הראשיים");
      const cards = screen.getByRole("region", { name: "מדדים ראשיים" });
      expect(within(cards).queryByText("אין נתונים")).not.toBeInTheDocument();
      expect(within(cards).queryByText("—")).not.toBeInTheDocument();
    });

    it("offers a retry that actually refetches the summary", async () => {
      vi.stubGlobal("fetch", vi.fn(summaryFails));
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });

      const alert = await screen.findByRole("alert");
      const before = analyticsCalls().filter((url) => url.includes("summary")).length;
      await user.click(within(alert).getByRole("button", { name: "נסה שוב" }));

      await waitFor(() => {
        const after = analyticsCalls().filter((url) => url.includes("summary")).length;
        expect(after).toBeGreaterThan(before);
      });
    });

    it("leaves the other panels mounted when only the summary fails", async () => {
      vi.stubGlobal("fetch", vi.fn(summaryFails));
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("alert");
      const healthy = screen.getByRole("region", {
        name: "משך מתוכנן מול משך בפועל, לפי צוות",
      });
      expect(within(healthy).getByRole("table")).toBeInTheDocument();
    });
  });

  describe("exact values without a chart", () => {
    /** A bar is a length; these are the numbers behind it. */
    it("publishes team averages as a table with counts", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "אחוז הזמן שלא נוצל, לפי צוות" });
      const row = within(table).getByRole("row", { name: /פלטפורמה/ });
      const cells = within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent);
      // The exact value, plus the counts that qualify it: 4 of 4 records.
      expect(cells).toEqual(["20.00%", "4", "4"]);
    });

    it("publishes counts by change type as a table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "פעילויות לפי סוג" });
      const row = within(table).getByRole("row", { name: /תחזוקה/ });
      expect(within(row).getByText("6")).toBeInTheDocument();
    });

    it("publishes team volume as a table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "נפח פעילות, לפי צוות" });
      expect(within(table).getByRole("row", { name: /פלטפורמה/ })).toBeInTheDocument();
    });

    it("publishes the trend as a bucket-by-type table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "מגמת סוגי פעילות" });
      expect(within(table).getByRole("columnheader", { name: "תחזוקה" })).toBeInTheDocument();
      // Two buckets, one busy and one quiet, both present as exact numbers.
      expect(within(table).getAllByRole("row")).toHaveLength(3);
    });
  });

  describe("an entirely quiet trend", () => {
    function quietTrend(url: unknown) {
      const path = String(url);
      if (path.includes("/analytics/changes/trend")) {
        return Promise.resolve(
          jsonResponse({
            ...TREND,
            // The backend still emits zero-filled buckets; what it has none of
            // is series.
            points: [
              { bucket_start: "2026-08-01T00:00:00+03:00", counts: {}, total: 0 },
              { bucket_start: "2026-08-02T00:00:00+03:00", counts: {}, total: 0 },
            ],
            types: [],
          }),
        );
      }
      return routeFetch(url);
    }

    it("says nothing was scheduled instead of drawing an empty chart frame", async () => {
      vi.stubGlobal("fetch", vi.fn(quietTrend));
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText("לא תוכננו פעילויות בטווח שנבחר.")).toBeInTheDocument();
      const panel = screen.getByRole("region", { name: "מגמת סוגי פעילות" });
      expect(within(panel).queryByRole("table")).not.toBeInTheDocument();
    });

    it("still shows a quiet bucket inside a busy range as a real zero", async () => {
      // The zero-fill must survive the empty-state fix: a quiet day between
      // two busy ones is data, not absence.
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: "מגמת סוגי פעילות" });
      expect(within(table).getAllByRole("row")).toHaveLength(3);
      expect(screen.queryByText("לא תוכננו פעילויות בטווח שנבחר.")).not.toBeInTheDocument();
    });
  });

  describe("malformed responses", () => {
    /** Each case is a shape that would throw during render if it got through. */
    const CASES: [string, Record<string, unknown>][] = [
      ["by-type", { ...BY_TYPE, types: "foo" }],
      ["volume", { ...VOLUME, teams: {} }],
      ["trend", { ...TREND, points: null }],
      ["by-team", { ...BY_TEAM, teams: [{ team_id: "x", team_name: null }] }],
    ];

    it.each(CASES)("turns a malformed %s response into that panel's error", async (panel, body) => {
      vi.stubGlobal(
        "fetch",
        vi.fn((url: unknown) => {
          const path = String(url);
          if (path.includes(`/analytics/changes/${panel}`)) {
            return Promise.resolve(jsonResponse(body));
          }
          return routeFetch(url);
        }),
      );
      renderWithProviders(<App />, { route: ROUTE });

      // The page survives: the heading is still here, which it would not be if
      // a render-time exception had unmounted the tree.
      expect(
        await screen.findByRole("heading", { name: "פעילויות שינוי", level: 1 }),
      ).toBeInTheDocument();
      await waitFor(() => {
        expect(screen.getAllByRole("alert").length).toBeGreaterThan(0);
      });
    });

    it("keeps unrelated panels working when one response is malformed", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn((url: unknown) => {
          const path = String(url);
          if (path.includes("/analytics/changes/by-type")) {
            return Promise.resolve(jsonResponse({ ...BY_TYPE, types: "foo" }));
          }
          return routeFetch(url);
        }),
      );
      renderWithProviders(<App />, { route: ROUTE });

      // The summary still shows its real numbers.
      expect(await screen.findByText("12")).toBeInTheDocument();
      const healthy = screen.getByRole("region", {
        name: "משך מתוכנן מול משך בפועל, לפי צוות",
      });
      expect(within(healthy).queryByRole("alert")).not.toBeInTheDocument();
    });

    it("refuses a malformed metric rather than reading it as zero", async () => {
      // The tempting repair - default the missing average to 0 - would turn a
      // backend fault into a confident bar at the origin.
      vi.stubGlobal(
        "fetch",
        vi.fn((url: unknown) => {
          const path = String(url);
          if (path.includes("/analytics/changes/by-team")) {
            const broken: Record<string, unknown> = { ...MAPPED_TEAM };
            delete broken.unused_percent;
            return Promise.resolve(jsonResponse({ ...BY_TEAM, teams: [broken] }));
          }
          return routeFetch(url);
        }),
      );
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findAllByRole("alert");
      const panel = screen.getByRole("region", { name: "אחוז הזמן שלא נוצל, לפי צוות" });
      expect(within(panel).getByRole("alert")).toBeInTheDocument();
      expect(within(panel).queryByText("0.00%")).not.toBeInTheDocument();
    });
  });
});
