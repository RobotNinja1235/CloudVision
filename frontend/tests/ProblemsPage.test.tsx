/**
 * The Problem dashboard page.
 *
 * A Problem is an internal fault or outage — `תקלות`. A customer's ticket is an
 * Incident and lives on its own page under `טיקטים`. The first thing these pin
 * is that the two vocabularies never meet.
 *
 * The second is that the two sections stay different things. The range panels
 * follow the shared filter; the snapshot panel does not, and must not — a
 * snapshot that moved when the date filter moved would be indistinguishable
 * from a range metric, and a reader has no way to tell.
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

const ROUTE = "/statistics/problems";

const UI_CONFIG = {
  timezone: "Asia/Jerusalem",
  default_preset: "last_month",
  servicenow_base_url: "https://cloudvision-demo.example",
};

const APPLIED = {
  start: "2026-08-01T00:00:00+03:00",
  end: "2026-09-01T00:00:00+03:00",
  timezone: "Asia/Jerusalem",
};

const AXIS = { time_axis: "opened", axis_field: "opened_at" };

const TEAM_ID = "a".repeat(32);
const SERVICE_ID = "c".repeat(32);
const PROBLEM_ID = "e".repeat(32);

const SUMMARY = {
  applied_range: APPLIED,
  axis: AXIS,
  opened_count: 12,
  still_open_count: 7,
  closed_count: 4,
  unknown_active_count: 1,
  state_disagreement_count: 2,
  resolution_duration: {
    average_seconds: 14_400,
    qualifying_count: 4,
    contributing_count: 3,
  },
};

/** The DEVELOPMENT shape: nothing resolved, so there is no average at all. */
const SUMMARY_UNRESOLVED = {
  ...SUMMARY,
  still_open_count: 12,
  closed_count: 0,
  unknown_active_count: 0,
  state_disagreement_count: 0,
  resolution_duration: {
    average_seconds: null,
    qualifying_count: 0,
    contributing_count: 0,
  },
};

const TREND = {
  applied_range: APPLIED,
  axis: AXIS,
  timezone: "Asia/Jerusalem",
  bucket: "day",
  points: [
    { bucket_start: "2026-08-01T00:00:00+03:00", opened: 3 },
    { bucket_start: "2026-08-02T00:00:00+03:00", opened: 0 },
  ],
  opened_total: 3,
};

const BY_STATE = {
  applied_range: APPLIED,
  axis: AXIS,
  states: [
    { state: 101, label: "חדש", display_value: "New", sort_order: 0, count: 6 },
    { state: 107, label: "סגור", display_value: "Closed", sort_order: 1, count: 4 },
    // A choice the instance added after discovery ran.
    { state: 199, label: "מצב 199", display_value: null, sort_order: 2, count: 2 },
  ],
  total: 12,
};

const BY_TEAM = {
  applied_range: APPLIED,
  axis: AXIS,
  teams: [
    { team_id: TEAM_ID, team_name: "פלטפורמה", mapping_status: "mapped", count: 7 },
    // The DEVELOPMENT case: a real owner with no local team row.
    { team_id: "b".repeat(32), team_name: null, mapping_status: "unmapped", count: 4 },
    { team_id: null, team_name: null, mapping_status: "none", count: 1 },
  ],
  total: 12,
};

const BY_SERVICE = {
  applied_range: APPLIED,
  axis: AXIS,
  services: [
    { service_id: SERVICE_ID, service_name: "PostgreSQL", mapping_status: "mapped", count: 8 },
    { service_id: null, service_name: null, mapping_status: "none", count: 4 },
  ],
  total: 12,
};

const OPEN_PROBLEM = {
  sys_id: PROBLEM_ID,
  number: "PRB0040062",
  short_description: "Replication Lag ב-PostgreSQL Standby",
  state: 101,
  state_label: "חדש",
  state_display_value: "New",
  team_id: TEAM_ID,
  team_name: "פלטפורמה",
  mapping_status: "mapped",
  service_id: SERVICE_ID,
  service_name: "PostgreSQL",
  opened_at: "2026-06-01T09:00:00+03:00",
  resolved_at: null,
  age_seconds: 7_600_000,
  resolution_seconds: null,
};

const LONGEST_OPEN = {
  captured_at: "2026-08-28T10:00:05+03:00",
  problems: [OPEN_PROBLEM],
  missing_opened_at_count: 2,
  invalid_future_opened_at_count: 1,
};

const RESOLVED_PROBLEM = {
  ...OPEN_PROBLEM,
  sys_id: "f".repeat(32),
  number: "PRB0040099",
  short_description: "Kafka consumer lag",
  state: 107,
  state_label: "סגור",
  state_display_value: "Closed",
  resolved_at: "2026-08-20T09:00:00+03:00",
  age_seconds: null,
  resolution_seconds: 90_000,
};

const LONGEST_RESOLUTION = {
  applied_range: APPLIED,
  axis: AXIS,
  problems: [RESOLVED_PROBLEM],
  excluded_count: 8,
};

const NO_RESOLUTIONS = { ...LONGEST_RESOLUTION, problems: [], excluded_count: 12 };

const RECORDS = {
  applied_range: APPLIED,
  axis: AXIS,
  problems: [OPEN_PROBLEM],
  total: 7,
};

const DETAIL = {
  ...OPEN_PROBLEM,
  description: "השהיית שכפול על ה-Standby",
  cause_notes: "עומס WAL",
  active: true,
  messages: [
    {
      message_id: 41,
      message_timestamp: "2026-06-01T10:00:00+03:00",
      sender: "דנה",
      text: "בודקים את ההשהיה",
      correlation_status: "confirmed",
      confidence: 0.9,
    },
  ],
};

const DETAIL_WITHOUT_MESSAGES = { ...DETAIL, messages: [] };

const TEAM_OPTIONS = {
  teams: [
    { team_id: TEAM_ID, team_name: "פלטפורמה", mapping_status: "mapped" },
    { team_id: "b".repeat(32), team_name: null, mapping_status: "unmapped" },
  ],
};

/** Wording the page renders, named so the cases below stay readable. */
const TITLE = "תקלות";
const SUBTITLE = "מעקב אחר נתוני תקלות פנימיות והשפעתן על שירותי הענן";
const STATE_PANEL = "תקלות לפי מצב";
const TEAM_PANEL = "תקלות לפי צוות";
const SERVICE_PANEL = "תקלות לפי שירות";
const TREND_PANEL = "תקלות שנפתחו לאורך זמן";
const LONGEST_OPEN_PANEL = "התקלות הפתוחות והוותיקות ביותר";
const SLOWEST_PANEL = "התקלות שטיפולן ארך הכי הרבה";
const NO_MESSAGES = "אין הודעות מקושרות לתקלה זו.";

/** Overrides for one case, keyed by the path fragment they answer. */
type Overrides = Record<string, unknown>;

function routeFetch(overrides: Overrides = {}) {
  return (url: unknown) => {
    const path = String(url);
    for (const [fragment, body] of Object.entries(overrides)) {
      if (path.includes(fragment)) return Promise.resolve(jsonResponse(body));
    }
    if (path.includes("/ui-config")) return Promise.resolve(jsonResponse(UI_CONFIG));
    if (path.includes("/problems/summary")) return Promise.resolve(jsonResponse(SUMMARY));
    if (path.includes("/problems/trend")) return Promise.resolve(jsonResponse(TREND));
    if (path.includes("/problems/by-state")) return Promise.resolve(jsonResponse(BY_STATE));
    if (path.includes("/problems/teams")) return Promise.resolve(jsonResponse(TEAM_OPTIONS));
    if (path.includes("/problems/by-team")) return Promise.resolve(jsonResponse(BY_TEAM));
    if (path.includes("/problems/by-service")) return Promise.resolve(jsonResponse(BY_SERVICE));
    if (path.includes("/problems/resolution/longest")) {
      return Promise.resolve(jsonResponse(LONGEST_RESOLUTION));
    }
    if (path.includes("/problems/records")) return Promise.resolve(jsonResponse(RECORDS));
    if (path.includes("/problems/open/longest")) {
      return Promise.resolve(jsonResponse(LONGEST_OPEN));
    }
    if (path.includes(`/problems/${PROBLEM_ID}`)) return Promise.resolve(jsonResponse(DETAIL));
    return Promise.resolve(jsonResponse({}));
  };
}

/**
 * The measurement requests. The selector's own list is not one: it is offered
 * every team whatever the range, so it carries neither a range nor a team.
 */
function problemCalls(): string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes("/analytics/problems/") && !url.includes("/problems/teams"));
}

function snapshotCalls(): string[] {
  return problemCalls().filter((url) => url.includes("/problems/open/longest"));
}

/** The table a chart ships beside it, opened. */
async function chartTable(panelName: string, tableName: string): Promise<HTMLElement> {
  const panel = await screen.findByRole("region", { name: panelName });
  // The toggle is a child of the panel, so it appears only when the query
  // resolves. Reading it the instant the frame renders is a race.
  await userEvent.click(await within(panel).findByText("הצג נתונים"));
  return within(panel).getByRole("table", { name: tableName });
}

describe("Problem dashboard", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(routeFetch()));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("replacing the placeholder", () => {
    it("renders the real dashboard, not the coming-soon page", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("heading", { name: TITLE, level: 1 })).toBeInTheDocument();
      expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
    });

    it("carries the page identity", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(SUBTITLE)).toBeInTheDocument();
    });

    it("carries the shared statistics header with its range control", async () => {
      // Phase 17.1 replaced a "הטווח שהוחל: …" sentence with the control
      // itself. The sentence restated, in prose and one line lower, exactly
      // what the preset beside it already said - and it said it on three of the
      // four dashboards, which is how a reader came to wonder whether the
      // fourth was filtered at all. The range is now named by the control.
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByLabelText("טווח זמן")).toBeVisible();
      expect(document.querySelector(".stats-header")).not.toBeNull();
      expect(screen.queryByText(/הטווח שהוחל:/)).toBeNull();
    });
  });

  describe("the domain boundary", () => {
    it("never calls a Problem a customer ticket", async () => {
      // The words that belong to the Incident and Request dashboards. A Problem
      // is an internal fault; borrowing their vocabulary would answer a
      // different question under this heading.
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("heading", { name: TITLE, level: 1 });

      const page = screen.getByRole("main");
      for (const foreign of ["טיקט", "פנייה", "פניות", "לקוח", "בקשה"]) {
        expect(within(page).queryByText(new RegExp(foreign))).toBeNull();
      }
    });

    it("asks only the problem endpoints", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("heading", { name: TITLE, level: 1 });

      await waitFor(() => expect(problemCalls().length).toBeGreaterThan(0));
      const foreign = vi
        .mocked(fetch)
        .mock.calls.map(([url]) => String(url))
        .filter((url) => url.includes("/analytics/") && !url.includes("/analytics/problems/"));
      expect(foreign).toEqual([]);
    });
  });

  describe("the headline metrics", () => {
    it("shows the population and how it currently splits", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const cards = await screen.findByRole("region", { name: "מדדים ראשיים" });
      expect(await within(cards).findByText("12")).toBeInTheDocument();
      expect(within(cards).getByText("7")).toBeInTheDocument();
      expect(within(cards).getByText("4")).toBeInTheDocument();
    });

    it("reports records that are neither open nor closed", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText(/1 תקלות ללא סימון פתיחה אינן נספרות כפתוחות ולא כסגורות/),
      ).toBeInTheDocument();
    });

    it("surfaces the source disagreement rather than reconciling it", async () => {
      // `active` and `state` contradict each other in real data. A clean number
      // with no note would hide a fault nobody could then find.
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText(/2 תקלות שבהן סימון הפתיחה והמצב במקור אינם מתיישבים/),
      ).toBeInTheDocument();
    });

    it("says there is no average rather than showing a zero", async () => {
      // The live DEVELOPMENT shape. A zero here would read as an instant fix.
      vi.stubGlobal("fetch", vi.fn(routeFetch({ "/problems/summary": SUMMARY_UNRESOLVED })));
      renderWithProviders(<App />, { route: ROUTE });

      const cards = await screen.findByRole("region", { name: "מדדים ראשיים" });
      expect(await within(cards).findByText("אין נתונים")).toBeInTheDocument();
      expect(within(cards).getByText("אף תקלה בטווח לא נסגרה עם מועד טיפול")).toBeInTheDocument();
    });

    it("shows an ellipsis while loading, never a zero", async () => {
      let release: (value: unknown) => void = () => {};
      const pending = new Promise((settle) => {
        release = settle;
      });
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: unknown) => {
          if (String(url).includes("/problems/summary")) {
            await pending;
          }
          return routeFetch()(url);
        }),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const cards = await screen.findByRole("region", { name: "מדדים ראשיים" });
      await waitFor(() => expect(within(cards).getAllByText("…").length).toBeGreaterThan(0));
      expect(within(cards).queryByText("0")).toBeNull();

      release(undefined);
      expect(await within(cards).findByText("12")).toBeInTheDocument();
    });
  });

  describe("the distributions", () => {
    it("names each state and keeps the source value beside it", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await chartTable(STATE_PANEL, STATE_PANEL);
      expect(within(table).getByText("חדש")).toBeInTheDocument();
      expect(within(table).getByText("New")).toBeInTheDocument();
    });

    it("shows a state the instance added as its raw number", async () => {
      // Dropping it would under-report with no visible symptom; renaming it
      // would assert a meaning CloudVision has no evidence for.
      renderWithProviders(<App />, { route: ROUTE });

      const table = await chartTable(STATE_PANEL, STATE_PANEL);
      expect(within(table).getByText("מצב 199")).toBeInTheDocument();
      expect(within(table).getByText("2")).toBeInTheDocument();
    });

    it("keeps an unmapped team as unmapped rather than inventing a name", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await chartTable(TEAM_PANEL, TEAM_PANEL);
      expect(within(table).getByText("פלטפורמה")).toBeInTheDocument();
      // The honest label, plus the identity that tells one unnamed group from
      // another. Live data resolves no team at all, so without it every bar on
      // this chart reads as the same team.
      expect(within(table).getByText(/^צוות לא ממופה · bbbbbbbb$/)).toBeInTheDocument();
      expect(within(table).getByText("ללא צוות")).toBeInTheDocument();
    });

    it("never presents an identity as a name", async () => {
      // The suffix qualifies the "unmapped" wording; it must never appear on
      // its own, which would read as a team called `bbbbbbbb`.
      renderWithProviders(<App />, { route: ROUTE });

      const table = await chartTable(TEAM_PANEL, TEAM_PANEL);
      expect(within(table).queryByText("bbbbbbbb")).toBeNull();
    });

    it("distinguishes a service with no name from a record with no service", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await chartTable(SERVICE_PANEL, SERVICE_PANEL);
      expect(within(table).getByText("PostgreSQL")).toBeInTheDocument();
      expect(within(table).getByText("ללא שירות")).toBeInTheDocument();
    });

    it("plots a quiet bucket as a zero rather than dropping it", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const table = await chartTable(TREND_PANEL, TREND_PANEL);
      expect(within(table).getByText("0")).toBeInTheDocument();
    });
  });

  describe("the record tables", () => {
    it("lists the longest-open problems with their age", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      expect(await within(panel).findByText("PRB0040062")).toBeInTheDocument();
      expect(within(panel).getByText(/87 ימים/)).toBeInTheDocument();
    });

    it("links each record to ServiceNow by sys_id", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      const link = (await within(panel).findAllByRole("link", { name: "ServiceNow" }))[0];
      expect(link).toHaveAttribute(
        "href",
        `https://cloudvision-demo.example/problem.do?sys_id=${PROBLEM_ID}`,
      );
      expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
    });

    it("carries no credential in a record link", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      const [link] = await within(panel).findAllByRole("link", { name: "ServiceNow" });
      const href = link?.getAttribute("href");
      expect(href).not.toMatch(/user|pass|token|key|@/i);
    });

    it("says which open problems could not be ranked, and why", async () => {
      // They exist. A list that simply omitted them would read as "there are
      // none", which is false in exactly the case a reader needs told.
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(/2 תקלות ללא מועד פתיחה אינן מדורגות/)).toBeInTheDocument();
      expect(
        await screen.findByText(/1 תקלות עם מועד פתיחה עתידי אינן מדורגות/),
      ).toBeInTheDocument();
    });

    it("distinguishes no long resolutions from nothing resolved at all", async () => {
      vi.stubGlobal("fetch", vi.fn(routeFetch({ "/problems/resolution/longest": NO_RESOLUTIONS })));
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: SLOWEST_PANEL });
      expect(
        await within(panel).findByText("אין תקלות בטווח שנרשם עבורן משך טיפול."),
      ).toBeInTheDocument();
      expect(
        within(panel).getByText(/12 תקלות בטווח ללא מועד טיפול תקין אינן מדורגות/),
      ).toBeInTheDocument();
    });
  });

  describe("the snapshot section", () => {
    it("says it is not affected by the filter", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText("נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר."),
      ).toBeInTheDocument();
    });

    it("requests it without any time parameter", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });

      await waitFor(() => expect(snapshotCalls().length).toBeGreaterThan(0));
      for (const url of snapshotCalls()) {
        expect(url).not.toMatch(/[?&](from|to|timezone)=/);
      }
    });

    it("does not re-request it when the range changes", async () => {
      // The property the two-section split exists to protect: a snapshot that
      // moved with the filter would be indistinguishable from a range metric.
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      await waitFor(() => expect(snapshotCalls().length).toBe(1));

      await userEvent.selectOptions(screen.getByLabelText("טווח זמן"), "last_week");

      await waitFor(() => expect(problemCalls().length).toBeGreaterThan(8));
      expect(snapshotCalls()).toHaveLength(1);
    });

    it("states when the snapshot was taken", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByText(/נכון ל-/)).toBeInTheDocument();
    });
  });

  describe("drilling into a chart value", () => {
    it("opens the records behind a bar", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: TEAM_PANEL });

      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: פלטפורמה" }));

      const panel = await screen.findByRole("region", { name: "תקלות: פלטפורמה" });
      expect(await within(panel).findByText("PRB0040062")).toBeInTheDocument();
    });

    it("filters by identity rather than by the display label", async () => {
      // Most groups have no trusted name at all. Matching on one would return
      // nothing for exactly those.
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: TEAM_PANEL });

      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: פלטפורמה" }));

      await waitFor(() =>
        expect(problemCalls().some((url) => url.includes(`team_id=${TEAM_ID}`))).toBe(true),
      );
    });

    it("says when the list is capped", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: TEAM_PANEL });

      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: פלטפורמה" }));

      expect(await screen.findByText("מוצגות 1 מתוך 7 תקלות.")).toBeInTheDocument();
    });

    it("closes again", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: TEAM_PANEL });
      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: פלטפורמה" }));
      await screen.findByRole("region", { name: "תקלות: פלטפורמה" });

      await userEvent.click(screen.getByRole("button", { name: "סגור פירוט" }));

      await waitFor(() =>
        expect(screen.queryByRole("region", { name: "תקלות: פלטפורמה" })).toBeNull(),
      );
    });
  });

  describe("one problem in detail", () => {
    it("opens from a record number", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });

      await userEvent.click(await within(panel).findByRole("button", { name: "PRB0040062" }));

      const dialog = await screen.findByRole("dialog");
      expect(await within(dialog).findByText("השהיית שכפול על ה-Standby")).toBeInTheDocument();
      expect(within(dialog).getByText("עומס WAL")).toBeInTheDocument();
    });

    it("shows the correlated WhatsApp messages under the record", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      await userEvent.click(await within(panel).findByRole("button", { name: "PRB0040062" }));

      const dialog = await screen.findByRole("dialog");
      expect(await within(dialog).findByText("בודקים את ההשהיה")).toBeInTheDocument();
      expect(within(dialog).getByText("דנה")).toBeInTheDocument();
    });

    it("stays useful when nothing is correlated", async () => {
      // The live DEVELOPMENT case: no links exist yet. The page must not treat
      // that as a failure.
      vi.stubGlobal(
        "fetch",
        vi.fn(routeFetch({ [`/problems/${PROBLEM_ID}`]: DETAIL_WITHOUT_MESSAGES })),
      );
      renderWithProviders(<App />, { route: ROUTE });
      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      await userEvent.click(await within(panel).findByRole("button", { name: "PRB0040062" }));

      const dialog = await screen.findByRole("dialog");
      expect(await within(dialog).findByText(NO_MESSAGES)).toBeInTheDocument();
      expect(within(dialog).getByText("השהיית שכפול על ה-Standby")).toBeInTheDocument();
    });

    it("shows both the open flag and the lifecycle state", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      await userEvent.click(await within(panel).findByRole("button", { name: "PRB0040062" }));

      const dialog = await screen.findByRole("dialog");
      expect(await within(dialog).findByText("סימון פתיחה")).toBeInTheDocument();
      expect(within(dialog).getByText("פתוחה")).toBeInTheDocument();
      expect(within(dialog).getByText("חדש")).toBeInTheDocument();
    });

    it("closes on Escape", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      await userEvent.click(await within(panel).findByRole("button", { name: "PRB0040062" }));
      await screen.findByRole("dialog");

      await userEvent.keyboard("{Escape}");

      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    });
  });

  describe("when a request fails", () => {
    it("fails only the panel that asked", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: unknown) => {
          if (String(url).includes("/problems/by-team")) {
            return new Response("boom", { status: 500 });
          }
          return routeFetch()(url);
        }),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const failing = await screen.findByRole("region", { name: TEAM_PANEL });
      expect(await within(failing).findByRole("alert")).toBeInTheDocument();
      // The rest of the page still answered.
      const healthy = await screen.findByRole("region", { name: SERVICE_PANEL });
      expect(within(healthy).queryByRole("alert")).toBeNull();
    });

    it("shows no numbers at all when a panel fails", async () => {
      // An error must not look like a quiet period. A failed request rendering
      // as an empty chart is the one outcome this page must never produce.
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: unknown) => {
          if (String(url).includes("/problems/summary")) {
            return new Response("boom", { status: 500 });
          }
          return routeFetch()(url);
        }),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const cards = await screen.findByRole("region", { name: "מדדים ראשיים" });
      expect(await within(cards).findByRole("alert")).toBeInTheDocument();
      expect(within(cards).queryByText("0")).toBeNull();
    });

    it("rejects a response whose split does not reconcile", async () => {
      // Every field type-checks; the numbers do not add up. Rendering them
      // would put a confident, wrong summary on the page.
      vi.stubGlobal(
        "fetch",
        vi.fn(
          routeFetch({
            "/problems/summary": { ...SUMMARY, still_open_count: 99 },
          }),
        ),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const cards = await screen.findByRole("region", { name: "מדדים ראשיים" });
      expect(await within(cards).findByRole("alert")).toBeInTheDocument();
    });

    it("rejects a team name that arrived without a trusted mapping", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn(
          routeFetch({
            "/problems/by-team": {
              ...BY_TEAM,
              teams: [{ ...BY_TEAM.teams[0], mapping_status: "unmapped" }],
              total: 7,
            },
          }),
        ),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: TEAM_PANEL });
      expect(await within(panel).findByRole("alert")).toBeInTheDocument();
    });
  });

  describe("the lifecycle strip", () => {
    it("draws the stages of a fault's life, with a real zero for an empty one", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: STATE_PANEL });
      await waitFor(() => expect(within(strip).queryByText("…")).not.toBeInTheDocument());
      // The path itself: the states off it are a list of their own, below.
      const flow = strip.querySelector("ol.lifecycle__flow") as HTMLElement;
      const stages = within(flow).getAllByRole("listitem");
      expect(stages.map((stage) => stage.textContent)).toEqual([
        expect.stringContaining("6חדש"),
        expect.stringContaining("0בהערכה"),
        expect.stringContaining("0ניתוח שורש"),
        expect.stringContaining("0בתיקון"),
        expect.stringContaining("0נפתר"),
        expect.stringContaining("4סגור"),
      ]);
    });

    it("opens the faults in a stage when it is chosen", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: STATE_PANEL });

      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: חדש" }));

      await waitFor(() =>
        expect(problemCalls().some((url) => /records\?.*state=101/.test(url))).toBe(true),
      );
      expect(await screen.findByRole("region", { name: "תקלות: חדש" })).toBeInTheDocument();
    });

    it("does not make a stage nobody is in into a button with nothing behind it", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: STATE_PANEL });

      await screen.findByRole("button", { name: "הצג תקלות: חדש" });
      expect(screen.queryByRole("button", { name: "הצג תקלות: בהערכה" })).toBeNull();
    });

    it("keeps a state off the path reachable, as itself", async () => {
      // 199 is a choice the instance added. It is a state like any other, and
      // dropping it would stop the strip adding up and strand its records.
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: STATE_PANEL });

      const button = await screen.findByRole("button", { name: "הצג תקלות: מצב 199" });
      expect(button).toHaveTextContent("מצב 199 · 2");
      await userEvent.click(button);

      await waitFor(() =>
        expect(problemCalls().some((url) => /records\?.*state=199/.test(url))).toBe(true),
      );
    });

    it("says what it counts, in words", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(
        await screen.findByText(/לפי מועד פתיחת התקלה, לפי המצב שבו הן נמצאות כעת/),
      ).toBeInTheDocument();
    });

    it("says nothing was opened rather than drawing an empty strip", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn(routeFetch({ "/problems/by-state": { ...BY_STATE, states: [], total: 0 } })),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: STATE_PANEL });
      expect(await within(strip).findByText("לא נפתחו תקלות בטווח שנבחר.")).toBeInTheDocument();
      expect(within(strip).queryAllByRole("listitem")).toHaveLength(0);
    });

    it("fails on its own, with a retry, and leaves the figures beside it alone", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: unknown) =>
          String(url).includes("/problems/by-state")
            ? new Response("boom", { status: 500 })
            : routeFetch()(url),
        ),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: STATE_PANEL });
      expect(await within(strip).findByRole("alert")).toHaveTextContent(
        "לא הצלחתי לטעון את מצב התקלות.",
      );
      expect(within(strip).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
    });
  });

  describe("narrowing to a team", () => {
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
      expect(labels[2]).toContain("צוות לא ממופה");
      expect(labels[2]).toContain("b".repeat(8));
    });

    it("sits in the same filter card as the range, like the Change dashboard's", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const card = await screen.findByTestId("stats-filters");
      expect(within(card).getByLabelText("טווח זמן")).toBeInTheDocument();
      expect(within(card).getByLabelText("שם צוות")).toBeInTheDocument();
    });

    it("sends the team to every measurement - and still no range to the snapshot", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });

      vi.mocked(fetch).mockClear();
      await userEvent.selectOptions(await screen.findByLabelText("שם צוות"), TEAM_ID);

      await waitFor(() => expect(snapshotCalls().length).toBe(1));
      await waitFor(() => expect(problemCalls().length).toBeGreaterThan(6));
      for (const url of problemCalls()) {
        expect(url).toContain(`team=${TEAM_ID}`);
      }
      for (const url of snapshotCalls()) {
        expect(url).not.toMatch(/[?&](from|to|timezone)=/);
      }
    });

    it("keeps the team in the address, so a pasted link lands where it was", async () => {
      renderWithProviders(<App />, { route: `${ROUTE}?team=${TEAM_ID}` });

      const field = await screen.findByLabelText("שם צוות");
      await waitFor(() => expect(field).toHaveValue(TEAM_ID));
      await waitFor(() => expect(problemCalls().length).toBeGreaterThan(0));
      for (const url of problemCalls()) {
        expect(url).toContain(`team=${TEAM_ID}`);
      }
    });

    it("sends no team at all for every team", async () => {
      renderWithProviders(<App />, { route: `${ROUTE}?team=${TEAM_ID}` });
      await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });

      vi.mocked(fetch).mockClear();
      await userEvent.selectOptions(await screen.findByLabelText("שם צוות"), "");

      await waitFor(() => expect(problemCalls().length).toBeGreaterThan(0));
      for (const url of problemCalls()) {
        expect(url).not.toMatch(/[?&]team=/);
      }
    });

    it("narrows the lists behind a bar to the page's team, by the drill-down's own filter", async () => {
      // One way to say "this team": the records list already filters by
      // `team_id`, and a narrowed page passes that - not a second parameter.
      renderWithProviders(<App />, { route: `${ROUTE}?team=${TEAM_ID}` });
      await screen.findByRole("region", { name: STATE_PANEL });

      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: חדש" }));

      await waitFor(() =>
        expect(
          problemCalls().some(
            (url) =>
              url.includes("/problems/records") &&
              url.includes("state=101") &&
              url.includes(`team_id=${TEAM_ID}`),
          ),
        ).toBe(true),
      );
      const asked = problemCalls()
        .filter((url) => url.includes("/problems/records"))
        .at(-1);
      expect(asked).not.toMatch(/[?&]team=/);
    });

    it("closes an open list when the team changes, rather than leaving one team's records under another's page", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: STATE_PANEL });
      await userEvent.click(await screen.findByRole("button", { name: "הצג תקלות: חדש" }));
      await screen.findByRole("region", { name: "תקלות: חדש" });

      await userEvent.selectOptions(await screen.findByLabelText("שם צוות"), TEAM_ID);

      await waitFor(() => expect(screen.queryByRole("region", { name: "תקלות: חדש" })).toBeNull());
    });
  });

  describe("which population each card describes", () => {
    it("marks the range cards and the current-state card apart", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const snapshot = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      expect(within(snapshot).getByText("מצב נוכחי")).toBeInTheDocument();
      const slowest = screen.getByRole("region", { name: SLOWEST_PANEL });
      expect(within(slowest).getByText("בטווח שנבחר")).toBeInTheDocument();
    });
  });

  describe("the record tables are drawn as the Change dashboard's Top tables are", () => {
    it("ranks by a chip in the last figure column and links to the source in the last", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      const table = await within(panel).findByRole("table", { name: LONGEST_OPEN_PANEL });
      expect(table.className).toContain("top-table");
      expect(table.querySelector(".top-table__flag-chip")).not.toBeNull();
    });

    it("shows an age in the compact form the Change tables use", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      // 7,600,000 seconds: 87 days and a little over 23 hours.
      expect(await within(panel).findByText(/87 ימים 23 ש׳/)).toBeInTheDocument();
    });
  });

  describe("a range that does not resolve", () => {
    it("keeps the header and its filters, because they are how the range is fixed", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });

      await userEvent.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await userEvent.clear(screen.getByLabelText("מתאריך"));

      expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
      expect(screen.getByLabelText("שם צוות")).toBeInTheDocument();
      expect(await screen.findByRole("alert")).toBeInTheDocument();
    });
  });

  describe("accessibility", () => {
    it("gives the page a heading structure", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("heading", { name: TITLE, level: 1 })).toBeInTheDocument();
      expect(
        screen.getByRole("heading", { name: "מדדים לתקופה שנבחרה", level: 2 }),
      ).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "מצב נוכחי", level: 2 })).toBeInTheDocument();
    });

    it("gives every chart its numbers as a real table", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      for (const panel of [STATE_PANEL, TEAM_PANEL, SERVICE_PANEL, TREND_PANEL]) {
        const table = await chartTable(panel, panel);
        expect(table).toBeInTheDocument();
      }
    });

    it("makes each chart's drill-down reachable by keyboard", async () => {
      // An SVG bar cannot be focused. The same categories are offered as real
      // buttons, named by the category rather than by their position.
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByRole("region", { name: SERVICE_PANEL });

      expect(
        await screen.findByRole("button", { name: "הצג תקלות: PostgreSQL" }),
      ).toBeInTheDocument();
    });

    it("gives the record tables header cells", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: LONGEST_OPEN_PANEL });
      const table = await within(panel).findByRole("table", { name: LONGEST_OPEN_PANEL });
      expect(within(table).getByRole("columnheader", { name: "מצב" })).toBeInTheDocument();
      expect(within(table).getByRole("columnheader", { name: "שירות" })).toBeInTheDocument();
    });
  });
});
