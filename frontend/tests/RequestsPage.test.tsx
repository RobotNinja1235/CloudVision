/**
 * The Request dashboard page.
 *
 * What these pin is that the two sections stay different things. The range
 * panels follow the shared filter; the snapshot panels do not, and must not —
 * a snapshot that moved when the date filter moved would be indistinguishable
 * from a range metric, and there is no way for a reader to tell.
 *
 * The other recurring theme is that a malformed response must fail loudly and
 * locally. Every case in the semantic block below is well-typed and renders
 * without throwing; that is exactly why shape validation alone is not enough.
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

const ROUTE = "/statistics/requests";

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

/** The one truthful envelope every range response carries. */
const ENVELOPE = { applied_range: APPLIED, time_axis: "opened", axis_field: "opened_at" };

const SUMMARY = { ...ENVELOPE, opened_count: 42 };

const MAPPED_TEAM = {
  team_id: "a".repeat(32),
  team_name: "פלטפורמה",
  mapping_status: "mapped",
  count: 9,
};

const BY_TEAM = {
  ...ENVELOPE,
  teams: [MAPPED_TEAM, { team_id: null, team_name: null, mapping_status: "none", count: 4 }],
  total: 13,
};

const BY_URGENCY = {
  ...ENVELOPE,
  urgencies: [
    { urgency: 1, label: "דחיפות 1", sort_order: 0, count: 6 },
    { urgency: 99, label: "דחיפות 99", sort_order: 1, count: 3 },
    { urgency: null, label: "ללא דחיפות", sort_order: 2, count: 2 },
  ],
  total: 11,
};

const BY_PRIORITY = {
  ...ENVELOPE,
  priorities: [
    { priority: 1, label: "עדיפות 1", sort_order: 0, count: 6 },
    { priority: 2147483647, label: "עדיפות 2147483647", sort_order: 1, count: 3 },
    { priority: null, label: "ללא עדיפות", sort_order: 2, count: 2 },
  ],
  total: 11,
};

const TREND = {
  ...ENVELOPE,
  timezone: "Asia/Jerusalem",
  bucket: "day",
  points: [
    { bucket_start: "2026-08-01T00:00:00+03:00", opened: 3 },
    { bucket_start: "2026-08-02T00:00:00+03:00", opened: 0 },
  ],
  series: [{ key: "opened", label: "נפתחו", axis: OPENED_AXIS, total: 3 }],
};

const OPEN = {
  captured_at: "2026-08-28T10:00:00+03:00",
  states: [
    { state: 1, label: "מצב 1", count: 7 },
    { state: -5, label: "מצב -5", count: 1 },
  ],
  total_open: 8,
  unknown_active_count: 0,
};

const OLDEST_REQUEST = {
  sys_id: "c".repeat(32),
  number: "RITM0012345",
  short_description: "new laptop",
  team_id: "a".repeat(32),
  team_name: "פלטפורמה",
  mapping_status: "mapped",
  opened_at: "2026-06-01T09:00:00+03:00",
  age_seconds: 7_600_000,
};

const OLDEST = {
  captured_at: "2026-08-28T10:00:05+03:00",
  requests: [OLDEST_REQUEST],
  missing_opened_at_count: 2,
  invalid_future_opened_at_count: 1,
};

/** The period's arrivals by raw state. No state here has a name, and none is given one. */
const LIFECYCLE = {
  ...ENVELOPE,
  states: [
    { state: -5, label: "מצב -5", count: 4 },
    { state: 1, label: "מצב 1", count: 38 },
  ],
  total: 42,
};

const TEAM_OPTIONS = {
  teams: [
    { team_id: "a".repeat(32), team_name: "פלטפורמה", mapping_status: "mapped" },
    { team_id: "b".repeat(32), team_name: null, mapping_status: "unmapped" },
  ],
};

/** Wording the page renders, named so the cases below stay readable. */
const OPENED_LABEL = "נפתחו";
const NO_OPEN_REQUESTS = "אין בקשות פתוחות.";
const NOT_RANKABLE = "אין בקשות פתוחות שניתן לדרג לפי מועד פתיחה.";
const NOTHING_OPENED = "לא נפתחו בקשות בטווח שנבחר.";
const OLDEST_PANEL = "הבקשות הפתוחות הוותיקות ביותר";
const OPEN_STATE_PANEL = "בקשות פתוחות, לפי מצב";
const TREND_PANEL = "מגמת פתיחת בקשות";
const UNKNOWN_ACTIVE_PATTERN = /3 בקשות ללא סטטוס פתיחה ידוע אינן נספרות/;
const MISSING_OPENED_PATTERN = /בקשות ללא מועד פתיחה אינן מדורגות/;

/** The strings discovery sampled. They must never reach the screen. */
const SAMPLED_LABELS = ["Pending", "Open", "Work in Progress"];

/** Answers whichever panel asked. */
function routeFetch(url: unknown) {
  const path = String(url);
  if (path.includes("/ui-config")) return Promise.resolve(jsonResponse(UI_CONFIG));
  if (path.includes("/requests/summary")) return Promise.resolve(jsonResponse(SUMMARY));
  if (path.includes("/requests/by-team")) return Promise.resolve(jsonResponse(BY_TEAM));
  if (path.includes("/requests/by-urgency")) return Promise.resolve(jsonResponse(BY_URGENCY));
  if (path.includes("/requests/by-priority")) return Promise.resolve(jsonResponse(BY_PRIORITY));
  if (path.includes("/requests/trend")) return Promise.resolve(jsonResponse(TREND));
  if (path.includes("/requests/lifecycle")) return Promise.resolve(jsonResponse(LIFECYCLE));
  if (path.includes("/requests/teams")) return Promise.resolve(jsonResponse(TEAM_OPTIONS));
  if (path.includes("/requests/open/oldest")) return Promise.resolve(jsonResponse(OLDEST));
  if (path.includes("/requests/open")) return Promise.resolve(jsonResponse(OPEN));
  return Promise.resolve(jsonResponse({}));
}

/**
 * The measurement requests. The selector's own list is not one: it is offered
 * every team whatever the range, so it carries neither a range nor a team.
 */
function requestCalls(): string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes("/analytics/requests/") && !url.includes("/requests/teams"));
}

function snapshotCalls(): string[] {
  return requestCalls().filter((url) => url.includes("/requests/open"));
}

function rangeCalls(): string[] {
  return requestCalls().filter((url) => !url.includes("/requests/open"));
}

/**
 * Serve one panel a different body, and every other panel the healthy one.
 *
 * Matched on the exact path rather than a substring: `/requests/open` is a
 * prefix of `/requests/open/oldest`, so a substring match would quietly serve
 * the open-states body to the oldest-open panel as well. That panel would then
 * fail validation too, and a test asserting only "some alert appeared" would
 * pass for the wrong panel's reasons.
 */
function serveOverride(panel: string, body: unknown) {
  vi.mocked(fetch).mockImplementation((url) => {
    const path = String(url).split("?")[0] ?? "";
    if (path.endsWith(`/requests/${panel}`)) return Promise.resolve(jsonResponse(body));
    return routeFetch(url);
  });
}

describe("Request dashboard", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(routeFetch));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("page structure", () => {
    it("renders the two sections and their headings", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("heading", { name: "בקשות", level: 1 })).toBeInTheDocument();
      expect(await screen.findByText("בטווח הזמן שנבחר")).toBeInTheDocument();
      // A heading, not any text: every current-state card also wears the chip.
      expect(
        await screen.findByRole("heading", { name: "מצב נוכחי", level: 2 }),
      ).toBeInTheDocument();
      expect(
        await screen.findByText("נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר."),
      ).toBeInTheDocument();
    });

    it("renders the headline opened count", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      expect(await screen.findByText("42")).toBeInTheDocument();
    });

    it("renders all five range panels and both snapshot panels", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      for (const title of [
        "בקשות שנפתחו, לפי צוות",
        "בקשות שנפתחו, לפי דחיפות",
        "בקשות שנפתחו, לפי עדיפות",
        TREND_PANEL,
        OPEN_STATE_PANEL,
        OLDEST_PANEL,
      ]) {
        expect(await screen.findByRole("region", { name: title })).toBeInTheDocument();
      }
    });

    it("shows no completion or duration figure anywhere", async () => {
      // There is no closure timestamp on this table, so any such figure would
      // have to have been invented.
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByText("42");
      for (const absent of ["בקשות שטופלו", "משך הטיפול", "זמן טיפול ממוצע"]) {
        expect(screen.queryByText(absent)).not.toBeInTheDocument();
      }
    });
  });

  describe("accessible exact values", () => {
    it("publishes team counts as a table", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const table = await screen.findByRole("table", { name: "בקשות שנפתחו, לפי צוות" });
      const row = within(table).getByRole("row", { name: /פלטפורמה/ });
      expect(within(row).getByText("9")).toBeInTheDocument();
    });

    it("publishes urgency counts as a table", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const table = await screen.findByRole("table", { name: "בקשות שנפתחו, לפי דחיפות" });
      expect(within(table).getByRole("row", { name: /דחיפות 1/ })).toBeInTheDocument();
      expect(within(table).getByRole("row", { name: /ללא דחיפות/ })).toBeInTheDocument();
    });

    it("publishes the trend as a bucket table", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const table = await screen.findByRole("table", { name: TREND_PANEL });
      expect(within(table).getByRole("columnheader", { name: OPENED_LABEL })).toBeInTheDocument();
      expect(within(table).getAllByRole("row")).toHaveLength(3);
    });
  });

  describe("raw values are shown as numbers", () => {
    it("never renders a sampled state label", async () => {
      // -5 and 1 are two of the three values discovery sampled, and the ones
      // an implementation would be most tempted to name.
      renderWithProviders(<App />, { route: ROUTE });
      const table = await screen.findByRole("table", { name: OPEN_STATE_PANEL });
      expect(within(table).getByRole("row", { name: /מצב -5/ })).toBeInTheDocument();
      expect(within(table).getByRole("row", { name: /מצב 1/ })).toBeInTheDocument();
      for (const sampled of SAMPLED_LABELS) {
        expect(within(table).queryByText(new RegExp(sampled))).not.toBeInTheDocument();
      }
    });

    it("renders the full integer domain without a sentinel", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      const table = await screen.findByRole("table", { name: "בקשות שנפתחו, לפי עדיפות" });
      expect(within(table).getByRole("row", { name: /עדיפות 2147483647/ })).toBeInTheDocument();
      expect(within(table).getByRole("row", { name: /ללא עדיפות/ })).toBeInTheDocument();
    });

    it("says the numbers carry no severity meaning", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      expect(
        await screen.findByText(/הלוח מדווח כיצד הבקשות סומנו, ואינו קובע אם סימון כלשהו היה נכון/),
      ).toBeInTheDocument();
    });
  });

  describe("snapshots ignore the time filter", () => {
    it("does not refetch a snapshot when the range changes", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByText("42");

      const before = snapshotCalls().length;
      const rangeBefore = rangeCalls().length;

      // The shared filter is a select, not a button row.
      await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");
      await waitFor(() => expect(rangeCalls().length).toBeGreaterThan(rangeBefore), {
        timeout: 3000,
      });

      // The range queries moved; the snapshot queries did not.
      expect(snapshotCalls()).toHaveLength(before);
    });

    it("never sends a time parameter to a snapshot endpoint", async () => {
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByText("42");
      for (const url of snapshotCalls()) {
        expect(url).not.toMatch(/[?&](from|to|timezone)=/);
      }
    });
  });

  describe("states", () => {
    it("shows an error and a working retry when a panel fails", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/requests/summary")) {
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
      await waitFor(() =>
        expect(rangeCalls().filter((url) => url.includes("summary")).length).toBeGreaterThan(
          before,
        ),
      );
    });

    it("keeps unrelated panels working when one fails", async () => {
      vi.mocked(fetch).mockImplementation((url) => {
        const path = String(url);
        if (path.includes("/requests/by-team")) {
          return Promise.reject(new TypeError("Failed to fetch"));
        }
        return routeFetch(url);
      });
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findAllByRole("alert");
      expect(
        await screen.findByRole("table", { name: "בקשות שנפתחו, לפי עדיפות" }),
      ).toBeInTheDocument();
    });

    it("shows the trend empty state only when nothing opened", async () => {
      serveOverride("trend", {
        ...TREND,
        points: [{ bucket_start: "2026-08-01T00:00:00+03:00", opened: 0 }],
        series: [{ key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 0 }],
      });
      renderWithProviders(<App />, { route: ROUTE });
      expect(await screen.findByText(NOTHING_OPENED)).toBeInTheDocument();
    });
  });

  describe("data-quality counts stay visible", () => {
    it("shows the unknown-active count when no open states exist", async () => {
      // "No open requests" would be false: three exist and their status is
      // simply unknown, which is exactly what the reader needs told.
      serveOverride("open", {
        ...OPEN,
        states: [],
        total_open: 0,
        unknown_active_count: 3,
      });
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: OPEN_STATE_PANEL });
      await waitFor(() =>
        expect(within(panel).getByText(UNKNOWN_ACTIVE_PATTERN)).toBeInTheDocument(),
      );
      expect(within(panel).queryByText(NO_OPEN_REQUESTS)).not.toBeInTheDocument();
    });

    it("shows the exclusion counts when nothing can be ranked", async () => {
      serveOverride("open/oldest", {
        ...OLDEST,
        requests: [],
        missing_opened_at_count: 2,
        invalid_future_opened_at_count: 1,
      });
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: OLDEST_PANEL });
      await waitFor(() =>
        expect(within(panel).getByText(MISSING_OPENED_PATTERN)).toBeInTheDocument(),
      );
      expect(within(panel).getByText(NOT_RANKABLE)).toBeInTheDocument();
      expect(within(panel).queryByText(NO_OPEN_REQUESTS)).not.toBeInTheDocument();
    });

    it("still shows a genuine empty state when nothing was excluded", async () => {
      serveOverride("open/oldest", {
        ...OLDEST,
        requests: [],
        missing_opened_at_count: 0,
        invalid_future_opened_at_count: 0,
      });
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: OLDEST_PANEL });
      await waitFor(() => expect(within(panel).getByText(NO_OPEN_REQUESTS)).toBeInTheDocument());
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
        { ...OLDEST, requests: [{ ...OLDEST_REQUEST, age_seconds: -1 }] },
      ],
      [
        "negative count",
        "by-team",
        { ...BY_TEAM, teams: [{ ...MAPPED_TEAM, count: -1 }], total: -1 },
      ],
      [
        "fractional count",
        "by-team",
        { ...BY_TEAM, teams: [{ ...MAPPED_TEAM, count: 1.5 }], total: 1.5 },
      ],
      [
        "a fractional raw urgency",
        "by-urgency",
        {
          ...BY_URGENCY,
          urgencies: [{ urgency: 1.5, label: "דחיפות 1.5", sort_order: 0, count: 11 }],
        },
      ],
      ["a crossed axis pair", "summary", { ...SUMMARY, axis_field: "resolved_at" }],
      ["the wrong envelope axis on by-team", "by-team", { ...BY_TEAM, time_axis: "resolved" }],
      // Grouped totals: both directions of disagreement.
      ["an understated team total", "by-team", { ...BY_TEAM, total: 20 }],
      ["an overstated team total", "by-team", { ...BY_TEAM, total: 5 }],
      ["an understated urgency total", "by-urgency", { ...BY_URGENCY, total: 20 }],
      ["an overstated urgency total", "by-urgency", { ...BY_URGENCY, total: 5 }],
      ["an understated priority total", "by-priority", { ...BY_PRIORITY, total: 20 }],
      ["an overstated priority total", "by-priority", { ...BY_PRIORITY, total: 5 }],
      [
        "a duplicated trend series",
        "trend",
        {
          ...TREND,
          series: [
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 3 },
            { key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 3 },
          ],
        },
      ],
      ["an unsupported bucket size", "trend", { ...TREND, bucket: "fortnight" }],
      [
        "a naive timestamp",
        "open/oldest",
        { ...OLDEST, requests: [{ ...OLDEST_REQUEST, opened_at: "2026-06-01T09:00:00" }] },
      ],
      ["an arbitrary capture string", "open", { ...OPEN, captured_at: "sometime yesterday" }],
      ["state counts disagreeing with the total", "open", { ...OPEN, total_open: 99 }],
      // --- CV-15-001: the label is a function of the raw value ------------
      //
      // Each of these is a well-formed bucket whose only fault is its label,
      // which is why shape validation alone lets them through. The first two
      // are the sampled ServiceNow display values Phase 15 exists to keep out;
      // the third is a Hebrew translation of one, which is the same violation
      // wearing different words.
      [
        "a sampled English state label",
        "open",
        {
          ...OPEN,
          states: [{ state: 1, label: "Open", count: 8 }],
        },
      ],
      [
        "a sampled state label on a negative value",
        "open",
        {
          ...OPEN,
          states: [{ state: -5, label: "Pending", count: 8 }],
        },
      ],
      [
        "a Hebrew translation of a sampled state label",
        "open",
        {
          ...OPEN,
          states: [{ state: 1, label: "פתוח", count: 8 }],
        },
      ],
      [
        "a NULL state labelled as though it were a value",
        "open",
        {
          ...OPEN,
          states: [{ state: null, label: "מצב null", count: 8 }],
        },
      ],
      [
        "a state label naming the wrong number",
        "open",
        {
          ...OPEN,
          states: [{ state: -5, label: "מצב 5", count: 8 }],
        },
      ],
      [
        "an invented urgency severity name",
        "by-urgency",
        {
          ...BY_URGENCY,
          urgencies: [{ urgency: 3, label: "דחיפות גבוהה", sort_order: 0, count: 11 }],
        },
      ],
      [
        "an English urgency severity name",
        "by-urgency",
        {
          ...BY_URGENCY,
          urgencies: [{ urgency: 1, label: "Critical", sort_order: 0, count: 11 }],
        },
      ],
      [
        "a wrong NULL urgency label",
        "by-urgency",
        {
          ...BY_URGENCY,
          urgencies: [{ urgency: null, label: "לא ידוע", sort_order: 0, count: 11 }],
        },
      ],
      [
        "an invented priority severity name",
        "by-priority",
        {
          ...BY_PRIORITY,
          priorities: [{ priority: 4, label: "עדיפות נמוכה", sort_order: 0, count: 11 }],
        },
      ],
      [
        "a wrong NULL priority label",
        "by-priority",
        {
          ...BY_PRIORITY,
          priorities: [{ priority: null, label: "ללא", sort_order: 0, count: 11 }],
        },
      ],
      // --- CV-15-004: an S2 row that post-dates its own capture instant ----
      //
      // Eligibility excludes future openings server-side, so a listed row
      // opening after `captured_at` means the server broke its own rule. It
      // would render as an ordinary aged request with a nonsense age.
      [
        "a listed request opened after the capture instant",
        "open/oldest",
        {
          ...OLDEST,
          captured_at: "2026-08-28T10:00:05+03:00",
          requests: [{ ...OLDEST_REQUEST, opened_at: "2026-08-28T10:00:06+03:00" }],
        },
      ],
    ];

    it.each(CASES)("rejects %s", async (_label, panel, body) => {
      serveOverride(panel, body);
      renderWithProviders(<App />, { route: ROUTE });

      // The page survives, and the bad panel errors rather than rendering.
      expect(await screen.findByRole("heading", { name: "בקשות", level: 1 })).toBeInTheDocument();
      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
    });

    it("never renders a negative age as a positive duration", async () => {
      serveOverride("open/oldest", {
        ...OLDEST,
        requests: [{ ...OLDEST_REQUEST, age_seconds: -7_600_000 }],
      });
      renderWithProviders(<App />, { route: ROUTE });

      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
      expect(screen.queryByText(/87 ימים/)).not.toBeInTheDocument();
    });

    it("keeps the other panels working when one is semantically invalid", async () => {
      serveOverride("by-team", { ...BY_TEAM, total: 999 });
      renderWithProviders(<App />, { route: ROUTE });
      expect(await screen.findByText("42")).toBeInTheDocument();
    });
  });

  describe("labels must be the deterministic function of the value", () => {
    /**
     * The rejections above prove the rule bites. These prove it is a rule and
     * not a blanket refusal: the exactly-correct labels, including a negative
     * value, the largest legal integer and every NULL form, must render.
     */
    it("accepts the exact state labels, negative and NULL included", async () => {
      serveOverride("open", {
        ...OPEN,
        states: [
          { state: -5, label: "מצב -5", count: 3 },
          { state: 2, label: "מצב 2", count: 4 },
          { state: null, label: "ללא מצב", count: 1 },
        ],
        total_open: 8,
      });
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: OPEN_STATE_PANEL });
      expect(within(table).getByRole("row", { name: /מצב -5/ })).toBeInTheDocument();
      expect(within(table).getByRole("row", { name: /ללא מצב/ })).toBeInTheDocument();
    });

    it("accepts the exact urgency and priority labels", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      // The default fixtures already carry correct labels across the awkward
      // cases: 99, the maximum signed integer, and NULL.
      const urgency = await screen.findByRole("table", { name: "בקשות שנפתחו, לפי דחיפות" });
      expect(within(urgency).getByRole("row", { name: /דחיפות 99/ })).toBeInTheDocument();
      const priority = await screen.findByRole("table", { name: "בקשות שנפתחו, לפי עדיפות" });
      expect(within(priority).getByRole("row", { name: /עדיפות 2147483647/ })).toBeInTheDocument();
    });
  });

  describe("grouped totals must agree with their buckets", () => {
    /**
     * The page reads panel emptiness from the collection and prints `total`
     * beside it, so a disagreement renders as an ordinary chart with one wrong
     * number — visible to nobody. Both directions are wrong for different
     * reasons: an understated sum means buckets were dropped, an overstated one
     * means rows were counted twice.
     */
    it("fails the panel rather than repairing an understated total", async () => {
      serveOverride("by-team", { ...BY_TEAM, total: 20 });
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: "בקשות שנפתחו, לפי צוות" });
      await waitFor(() => expect(within(panel).getByRole("alert")).toBeInTheDocument());
      // Not a repaired chart, and no synthesised remainder bucket.
      expect(within(panel).queryByRole("table")).not.toBeInTheDocument();
      expect(within(panel).queryByText("7")).not.toBeInTheDocument();
    });

    it("fails the panel rather than recomputing an overstated total", async () => {
      serveOverride("by-urgency", { ...BY_URGENCY, total: 5 });
      renderWithProviders(<App />, { route: ROUTE });

      const panel = await screen.findByRole("region", { name: "בקשות שנפתחו, לפי דחיפות" });
      await waitFor(() => expect(within(panel).getByRole("alert")).toBeInTheDocument());
      expect(within(panel).queryByRole("table")).not.toBeInTheDocument();
    });

    it("accepts exact equality", async () => {
      serveOverride("by-priority", { ...BY_PRIORITY, total: 11 });
      renderWithProviders(<App />, { route: ROUTE });
      expect(
        await screen.findByRole("table", { name: "בקשות שנפתחו, לפי עדיפות" }),
      ).toBeInTheDocument();
    });
  });

  describe("trend totals must agree with the points", () => {
    it("never renders an understated total as a quiet range", async () => {
      serveOverride("trend", {
        ...TREND,
        points: [{ bucket_start: "2026-08-01T00:00:00+03:00", opened: 3 }],
        series: [{ key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 0 }],
      });
      renderWithProviders(<App />, { route: ROUTE });

      await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
      expect(screen.queryByText(NOTHING_OPENED)).not.toBeInTheDocument();
      expect(screen.queryByRole("table", { name: TREND_PANEL })).not.toBeInTheDocument();
    });

    it("accepts a total matching a sum spread across several points", async () => {
      serveOverride("trend", {
        ...TREND,
        points: [
          { bucket_start: "2026-08-01T00:00:00+03:00", opened: 3 },
          { bucket_start: "2026-08-02T00:00:00+03:00", opened: 2 },
          { bucket_start: "2026-08-03T00:00:00+03:00", opened: 0 },
        ],
        series: [{ key: "opened", label: OPENED_LABEL, axis: OPENED_AXIS, total: 5 }],
      });
      renderWithProviders(<App />, { route: ROUTE });

      const table = await screen.findByRole("table", { name: TREND_PANEL });
      expect(within(table).getAllByRole("row")).toHaveLength(4);
    });
  });

  describe("the lifecycle strip", () => {
    it("draws one stage per state the arrivals are in, each as its raw number", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      await waitFor(() => expect(within(strip).queryByText("…")).not.toBeInTheDocument());
      const stages = within(strip).getAllByRole("listitem");
      expect(stages.map((stage) => stage.textContent)).toEqual([
        expect.stringContaining("4מצב -5"),
        expect.stringContaining("38מצב 1"),
      ]);
    });

    it("never names a state the source has not named", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      await waitFor(() => expect(within(strip).queryByText("…")).not.toBeInTheDocument());
      for (const sampled of SAMPLED_LABELS) {
        expect(within(strip).queryByText(sampled)).not.toBeInTheDocument();
      }
      expect(
        within(strip).getByText(/אין ל-CloudVision מיפוי שמות מאומת למצבי בקשה/),
      ).toBeInTheDocument();
    });

    it("says nothing was opened rather than drawing an empty strip", async () => {
      serveOverride("lifecycle", { ...LIFECYCLE, states: [], total: 0 });
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      expect(await within(strip).findByText("לא נפתחו בקשות בטווח שנבחר.")).toBeInTheDocument();
      expect(within(strip).queryAllByRole("listitem")).toHaveLength(0);
    });

    it("keeps a single stage the size it has in a full strip", async () => {
      serveOverride("lifecycle", {
        ...LIFECYCLE,
        states: [{ state: 1, label: "מצב 1", count: 42 }],
      });
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      await waitFor(() => expect(strip.querySelector(".lifecycle__flow--few")).toBeInTheDocument());
    });

    it("fails on its own, with a retry, and leaves the rest of the page alone", async () => {
      vi.mocked(fetch).mockImplementation((url) =>
        String(url).includes("/requests/lifecycle")
          ? Promise.resolve(jsonResponse({ detail: "boom" }, 500))
          : routeFetch(url),
      );
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      expect(await within(strip).findByRole("alert")).toHaveTextContent(
        "לא הצלחתי לטעון את מצב הבקשות.",
      );
      expect(within(strip).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
      expect(await screen.findByText("42")).toBeInTheDocument();
    });

    it("refuses a strip whose parts do not add up to its whole", async () => {
      serveOverride("lifecycle", { ...LIFECYCLE, total: 41 });
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      expect(await within(strip).findByRole("alert")).toBeInTheDocument();
    });

    it("refuses a state that has been given a name", async () => {
      serveOverride("lifecycle", {
        ...LIFECYCLE,
        states: [{ state: 1, label: "Open", count: 42 }],
      });
      renderWithProviders(<App />, { route: ROUTE });

      const strip = await screen.findByRole("region", { name: "מצב הבקשות שנפתחו" });
      expect(await within(strip).findByRole("alert")).toBeInTheDocument();
      expect(within(strip).queryByText("Open")).not.toBeInTheDocument();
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
      expect(labels[2]).toContain("צוות לא ממופה");
      expect(labels[2]).toContain("b".repeat(8));
    });

    it("sits in the same filter card as the range, like the Change dashboard's", async () => {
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
      for (const url of requestCalls()) {
        expect(url).toContain(`team=${TEAM}`);
      }
      for (const url of snapshotCalls()) {
        expect(url).not.toContain("from=");
        expect(url).not.toContain("timezone=");
      }
      for (const endpoint of [
        "summary",
        "by-team",
        "by-urgency",
        "by-priority",
        "trend",
        "lifecycle",
      ]) {
        expect(rangeCalls().some((url) => url.includes(`/requests/${endpoint}?`))).toBe(true);
      }
    });

    it("keeps the team in the address, so a pasted link lands where it was", async () => {
      renderWithProviders(<App />, { route: `${ROUTE}?team=${TEAM}` });

      const field = await screen.findByLabelText("שם צוות");
      await waitFor(() => expect(field).toHaveValue(TEAM));
      await waitFor(() => expect(requestCalls().length).toBeGreaterThan(0));
      for (const url of requestCalls()) {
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
      for (const url of requestCalls()) {
        expect(url).not.toContain("team=");
      }
    });

    it("does not carry a team over from another dashboard's address", async () => {
      renderWithProviders(<App />, { route: "/statistics/incidents?team=" + TEAM });
      expect(await screen.findByRole("heading", { name: "טיקטים", level: 1 })).toBeInTheDocument();
      // The Request dashboard's own requests never saw it.
      expect(requestCalls()).toHaveLength(0);
    });
  });

  describe("which population each card describes", () => {
    it("marks the range cards and the current-state cards apart", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      await screen.findByRole("region", { name: OLDEST_PANEL });
      expect(screen.getAllByText("בטווח שנבחר").length).toBeGreaterThan(0);
      for (const name of [OPEN_STATE_PANEL, OLDEST_PANEL]) {
        expect(
          within(screen.getByRole("region", { name })).getByText("מצב נוכחי"),
        ).toBeInTheDocument();
      }
    });
  });

  describe("a range that does not resolve", () => {
    it("keeps the header and its filters, because they are how the range is fixed", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: ROUTE });
      await screen.findByText("42");

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await user.clear(screen.getByLabelText("מתאריך"));

      expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
      expect(screen.getByLabelText("שם צוות")).toBeInTheDocument();
      expect(await screen.findByRole("alert")).toBeInTheDocument();
    });
  });

  describe("other routes are unaffected", () => {
    it("leaves the Incident dashboard working", async () => {
      renderWithProviders(<App />, { route: "/statistics/incidents" });
      expect(await screen.findByRole("heading", { name: "טיקטים", level: 1 })).toBeInTheDocument();
    });

    it("leaves the DCI page to itself", async () => {
      // Was the Problem dashboard until Phase 16 built it, then Big Project,
      // Activity Coordination and DCI in turn - whatever was still unbuilt.
      // Phase 20 built the last one; the assertion is still that this page's
      // routes leave another page alone.
      renderWithProviders(<App />, { route: "/dci" });
      expect(
        await screen.findByRole("heading", { name: "קווי הDCI", level: 1 }),
      ).toBeInTheDocument();
      expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
    });
  });
});
