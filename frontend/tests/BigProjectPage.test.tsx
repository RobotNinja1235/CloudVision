/**
 * The Big Project page.
 *
 * What is pinned here is what the page *claims*. Two sections that fail
 * independently, a configuration state that is distinguishable from an empty
 * project, an event that names the Change it is evidence for rather than
 * becoming a second one, and a malformed response that costs one panel rather
 * than the page.
 *
 * The last is worth stating: a shape error discovered during render throws
 * inside React and unmounts everything, so a body that does not match the
 * contract has to be rejected before it is cached.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { BigProjectPage } from "@/pages/BigProjectPage";
import { NAV_ROUTES } from "@/navigation/routes";

import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/big-project";

/** The phrase the product owner named. Mirrors `terms.CANONICAL_PHRASE`. */
const CANONICAL_PHRASE = "הפרויקט הגדול";

/** The single empty state the page now has. */
const NO_DATA_MESSAGE = "לא נמצאו נתונים הקשורים לפרויקט הגדול";

const CONFIGURED = { terms: [CANONICAL_PHRASE] };

const EVENT_WITH_CHANGE = {
  event_id: "change:abc:group:1",
  event_kind: "change_backed",
  occurred_at: "2026-06-10T09:00:00+00:00",
  started_at: "2026-06-10T09:00:00+00:00",
  ended_at: "2026-06-10T09:20:00+00:00",
  title: "Big Project cutover complete",
  digest: "Big Project cutover complete · replication caught up",
  digest_kind: "deterministic",
  message_count: 3,
  related_change: {
    sys_id: "abc",
    number: "CHG0030099",
    short_description: "Big Project database cutover",
  },
  evidence: [
    {
      message_id: 1,
      timestamp: "2026-06-10T09:00:00+00:00",
      text: "Big Project cutover complete",
      is_low_value: false,
      matched_terms: ["Big Project"],
    },
    {
      message_id: 2,
      timestamp: "2026-06-10T09:10:00+00:00",
      text: "מתחילים",
      is_low_value: true,
      matched_terms: [],
    },
  ],
};

const EVENT_WITHOUT_CHANGE = {
  ...EVENT_WITH_CHANGE,
  event_id: "whatsapp:7",
  event_kind: "whatsapp_only",
  title: "Big Project planning call",
  related_change: null,
  message_count: 1,
  evidence: [
    {
      message_id: 9,
      timestamp: "2026-06-09T09:00:00+00:00",
      text: "Big Project planning call",
      is_low_value: false,
      matched_terms: ["Big Project"],
    },
  ],
};

const ACTIVITY = {
  sys_id: "abc",
  number: "CHG0030099",
  short_description: "Big Project database cutover",
  team: "Data",
  service: "PostgreSQL",
  planned_start: "2026-06-10T09:00:00+00:00",
  planned_end: "2026-06-10T17:00:00+00:00",
  u_state: 3,
  state_label: "הסתיים",
  change_type: "תחזוקה",
  matched_terms: ["Big Project"],
};

function timelineBody(overrides: Record<string, unknown> = {}) {
  return {
    configuration: CONFIGURED,
    items: [EVENT_WITH_CHANGE],
    total: 1,
    limit: 25,
    offset: 0,
    projection_available: true,
    ...overrides,
  };
}

function activitiesBody(overrides: Record<string, unknown> = {}) {
  return {
    configuration: CONFIGURED,
    items: [ACTIVITY],
    total: 1,
    limit: 25,
    offset: 0,
    teams: ["Data"],
    services: ["PostgreSQL"],
    ...overrides,
  };
}

/** Answer each endpoint from its own body, so one can fail alone. */
function stub(options: { timeline?: unknown; activities?: unknown; uiConfig?: unknown } = {}) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown) => {
      const url = String(input);
      if (url.includes("/ui-config")) {
        return jsonResponse(
          options.uiConfig ?? {
            timezone: "Asia/Jerusalem",
            servicenow_base_url: "https://example.service-now.com",
          },
        );
      }
      if (url.includes("/big-project/timeline")) {
        const body = options.timeline ?? timelineBody();
        return body === "error" ? jsonResponse({ detail: "boom" }, 500) : jsonResponse(body);
      }
      if (url.includes("/big-project/activities")) {
        const body = options.activities ?? activitiesBody();
        return body === "error" ? jsonResponse({ detail: "boom" }, 500) : jsonResponse(body);
      }
      return jsonResponse({});
    }),
  );
}

beforeEach(() => {
  stub();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the route", () => {
  it("replaces the placeholder rather than adding a second destination", () => {
    const route = NAV_ROUTES.find((entry) => entry.path === ROUTE);

    expect(route?.implemented).toBe(true);
    expect(route?.phase).toBe(17);
    // One destination, and the same one the navigation already pointed at.
    expect(NAV_ROUTES.filter((entry) => entry.path === ROUTE)).toHaveLength(1);
  });

  it("does not opt the page into the shared dashboard time filter", () => {
    // Two sections, two clocks. One shared range would have to mean both.
    expect(NAV_ROUTES.find((entry) => entry.path === ROUTE)?.usesTimeFilter).toBe(false);
  });

  it("renders the real page at the existing path", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByRole("heading", { name: "הפרויקט הגדול", level: 1 }),
    ).toBeInTheDocument();
    // The placeholder's sentence must be gone.
    expect(screen.queryByText(/העמוד ייפתח בשלב/)).toBeNull();
  });
});

describe("the page frame", () => {
  it("names both sections", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByRole("heading", { name: "ציר התקדמות", level: 2 }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "פעילויות ServiceNow", level: 2 }),
    ).toBeInTheDocument();
  });

  it("states each section's own timestamp axis", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("לפי מועד הדיון ב-WhatsApp")).toBeInTheDocument();
    expect(screen.getByText("לפי מועד ההתחלה המתוכנן")).toBeInTheDocument();
  });

  it("reports the terms it matched on so the page can explain itself", async () => {
    renderWithProviders(<BigProjectPage />);

    // Scoped to the header. The phrase also appears in the evidence and in the
    // table, which is the point of it but not what this asserts.
    await waitFor(() =>
      expect(document.querySelector(".bp-terms__value")).toHaveTextContent(CANONICAL_PHRASE),
    );
  });
});

describe("the progress timeline", () => {
  it("renders an event with its source count", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("Big Project cutover complete")).toBeInTheDocument();
    expect(screen.getByText("3 הודעות מקור")).toBeInTheDocument();
  });

  it("is an ordered list, because it is a chronology", async () => {
    renderWithProviders(<BigProjectPage />);

    await screen.findByText("Big Project cutover complete");
    expect(document.querySelector("ol.bp-timeline")).not.toBeNull();
  });

  it("names the related Change rather than presenting a second event", async () => {
    renderWithProviders(<BigProjectPage />);

    await screen.findByText("Big Project cutover complete");
    const timeline = document.querySelector("ol.bp-timeline") as HTMLElement;
    const link = within(timeline).getByRole("link", { name: "CHG0030099" });
    expect(link).toHaveAttribute("href", expect.stringContaining("sys_id=abc"));
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("says plainly when no Change is correlated", async () => {
    stub({ timeline: timelineBody({ items: [EVENT_WITHOUT_CHANGE] }) });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("לא אותרה פעילות ServiceNow מקושרת")).toBeInTheDocument();
  });

  it("labels its text as an excerpt rather than an AI summary", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("ציטוט מהמקור")).toBeInTheDocument();
    expect(screen.queryByText(/סיכום AI/)).toBeNull();
  });

  it("opens the source messages behind an event", async () => {
    renderWithProviders(<BigProjectPage />);

    const toggle = await screen.findByRole("button", { name: /הצג את הודעות המקור/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await userEvent.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const evidence = document.querySelector("ul.bp-evidence") as HTMLElement;
    expect(within(evidence).getByText("Big Project cutover complete")).toBeInTheDocument();
    // Boilerplate is shown as evidence and marked, never deleted.
    expect(within(evidence).getByText("מתחילים")).toBeInTheDocument();
    expect(within(evidence).getByText("הודעת תפעול שגרתית")).toBeInTheDocument();
  });

  it("can be reversed chronologically", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByText("Big Project cutover complete");

    await userEvent.selectOptions(
      screen.getByRole("combobox", { name: /סדר כרונולוגי/ }),
      "oldest",
    );

    await waitFor(() =>
      expect(
        vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("newest_first=false")),
      ).toBe(true),
    );
  });

  it("renders every evidence item with a stable, non-duplicated key", async () => {
    // CV-17-001: the backend now guarantees one canonical message id per
    // evidence item. This is the frontend half of that contract - React warns
    // to the console the moment two siblings share a key, so rendering an
    // event with several distinct evidence entries and asserting silence is
    // the frontend proof that nothing here can reintroduce the duplicate.
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    stub({
      timeline: timelineBody({
        items: [
          {
            ...EVENT_WITH_CHANGE,
            message_count: 3,
            evidence: [
              { ...EVENT_WITH_CHANGE.evidence[0], message_id: 101 },
              { ...EVENT_WITH_CHANGE.evidence[1], message_id: 102 },
              { ...EVENT_WITH_CHANGE.evidence[0], message_id: 103, text: "עוד עדכון" },
            ],
          },
        ],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    const toggle = await screen.findByRole("button", { name: /הצג את הודעות המקור/ });
    await userEvent.click(toggle);
    expect(await screen.findByText("עוד עדכון")).toBeInTheDocument();

    const keyWarning = errorSpy.mock.calls.some(
      (call) => String(call[0]).includes("unique") && String(call[0]).includes("key"),
    );
    expect(keyWarning).toBe(false);
    errorSpy.mockRestore();
  });
});

describe("application timezone", () => {
  it("renders WhatsApp and Change timestamps in the configured application timezone", async () => {
    // CV-17-002: the same instant, formatted with an explicit `timeZone`,
    // must read identically no matter which zone the test process itself is
    // running in - proof the rendering path never falls back to
    // `toLocaleString()`'s implicit browser/system zone.
    stub({
      uiConfig: { timezone: "America/Los_Angeles", servicenow_base_url: null },
      activities: activitiesBody({
        items: [{ ...ACTIVITY, planned_start: "2026-09-08T23:30:00Z" }],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    // 2026-09-08T23:30:00Z is 2026-09-08 in Asia/Jerusalem (UTC+3) but
    // 2026-09-08 16:30 in America/Los_Angeles too - pick a case that actually
    // distinguishes the zones instead.
    await screen.findByRole("table");
    // America/Los_Angeles (UTC-7 in September, PDT) renders 23:30 UTC as the
    // same calendar day, 16:30 - assert the configured zone drove it, not the
    // test runner's own system zone.
    expect(await screen.findByText("08/09/2026")).toBeInTheDocument();
  });

  it("moves the calendar day when the configured zone crosses midnight", async () => {
    stub({
      uiConfig: { timezone: "Asia/Jerusalem", servicenow_base_url: null },
      activities: activitiesBody({
        items: [{ ...ACTIVITY, planned_start: "2026-09-08T22:30:00Z" }],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    // 22:30 UTC + 3 hours (Israel, IDT in September) = 01:30 the *next* day.
    expect(await screen.findByText("09/09/2026")).toBeInTheDocument();
  });
});

describe("the activity list", () => {
  it("renders a real table with headers", async () => {
    renderWithProviders(<BigProjectPage />);

    const table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: "מספר" })).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: "צוות" })).toBeInTheDocument();
  });

  it("shows the source values rather than identities", async () => {
    renderWithProviders(<BigProjectPage />);

    const table = await screen.findByRole("table");
    expect(within(table).getByText("Data")).toBeInTheDocument();
    expect(within(table).getByText("PostgreSQL")).toBeInTheDocument();
    expect(within(table).getByText("הסתיים")).toBeInTheDocument();
  });

  it("explains why each row is present", async () => {
    renderWithProviders(<BigProjectPage />);

    const table = await screen.findByRole("table");
    // The configured term that qualified the row, on the row.
    expect(within(table).getAllByText("Big Project").length).toBeGreaterThan(0);
  });

  it("links each record to ServiceNow safely", async () => {
    renderWithProviders(<BigProjectPage />);

    const table = await screen.findByRole("table");
    const link = within(table).getByRole("link", { name: "CHG0030099" });
    expect(link).toHaveAttribute(
      "href",
      "https://example.service-now.com/change_request.do?sys_id=abc",
    );
    expect(link.getAttribute("href")).not.toMatch(/user|pass|token/i);
  });

  it("sends a team filter to the backend rather than filtering in the browser", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByRole("table");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: /צוות/ }), "Data");

    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("team=Data"))).toBe(
        true,
      ),
    );
  });

  it("sends free text to the backend", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByRole("table");

    await userEvent.type(screen.getByRole("searchbox", { name: /חיפוש חופשי/ }), "cutover");

    await waitFor(() =>
      expect(
        vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("search=cutover")),
      ).toBe(true),
    );
  });

  it("pages with a bounded request", async () => {
    stub({
      activities: activitiesBody({
        total: 60,
        items: Array.from({ length: 25 }, (_, index) => ({
          ...ACTIVITY,
          sys_id: `id-${index}`,
          number: `CHG${index}`,
        })),
      }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("מוצגות 25 מתוך 60 פעילויות")).toBeInTheDocument();
    const table = await screen.findByRole("table");
    const activitiesSection = within(table.closest("section") as HTMLElement);
    await userEvent.click(activitiesSection.getByRole("button", { name: "הבא" }));

    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("offset=25"))).toBe(
        true,
      ),
    );
  });

  it("cannot page backwards from the first page", async () => {
    renderWithProviders(<BigProjectPage />);
    const table = await screen.findByRole("table");

    const activitiesSection = within(table.closest("section") as HTMLElement);
    expect(activitiesSection.getByRole("button", { name: "הקודם" })).toBeDisabled();
  });
});

describe("timeline paging", () => {
  it("pages the timeline with a bounded request", async () => {
    stub({
      timeline: timelineBody({
        total: 60,
        items: Array.from({ length: 25 }, (_, index) => ({
          ...EVENT_WITH_CHANGE,
          event_id: `change:id-${index}:group:${index}`,
        })),
      }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("מוצגים 25 מתוך 60 עדכונים")).toBeInTheDocument();
    const timelineList = await screen.findByRole("list");
    const timelineSection = within(timelineList.closest("section") as HTMLElement);
    await userEvent.click(timelineSection.getByRole("button", { name: "הבא" }));

    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("offset=25"))).toBe(
        true,
      ),
    );
  });

  it("resets the timeline page when the order is reversed", async () => {
    stub({
      timeline: timelineBody({
        total: 60,
        items: Array.from({ length: 25 }, (_, index) => ({
          ...EVENT_WITH_CHANGE,
          event_id: `change:id-${index}:group:${index}`,
        })),
      }),
    });
    renderWithProviders(<BigProjectPage />);

    const timelineList = await screen.findByRole("list");
    const timelineSection = within(timelineList.closest("section") as HTMLElement);
    await userEvent.click(timelineSection.getByRole("button", { name: "הבא" }));
    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("offset=25"))).toBe(
        true,
      ),
    );

    await userEvent.selectOptions(
      timelineSection.getByLabelText("סדר כרונולוגי"),
      "הישן ביותר קודם",
    );

    await waitFor(() =>
      expect(
        vi
          .mocked(fetch)
          .mock.calls.some(
            ([url]) =>
              String(url).includes("newest_first=false") && String(url).includes("offset=0"),
          ),
      ).toBe(true),
    );
  });

  it("cannot page the timeline backwards from the first page", async () => {
    renderWithProviders(<BigProjectPage />);
    const timelineList = await screen.findByRole("list");

    const timelineSection = within(timelineList.closest("section") as HTMLElement);
    expect(timelineSection.getByRole("button", { name: "הקודם" })).toBeDisabled();
  });
});

describe("the states", () => {
  it("reports an empty project as empty, never as unconfigured", async () => {
    // This replaces a test that asserted the opposite - that an unconfigured
    // deployment said so. The canonical phrase is now a product decision, so
    // there is no configuration-missing state left to render and zero rows is
    // an ordinary answer about the project.
    stub({
      timeline: timelineBody({ items: [], total: 0 }),
      activities: activitiesBody({ items: [], total: 0 }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findAllByText(NO_DATA_MESSAGE)).toHaveLength(2);
  });

  it("never mentions a missing configuration", async () => {
    stub({
      timeline: timelineBody({ items: [], total: 0 }),
      activities: activitiesBody({ items: [], total: 0 }),
    });
    renderWithProviders(<BigProjectPage />);

    await screen.findAllByText(NO_DATA_MESSAGE);
    expect(screen.queryByText(/טרם הוגדר/)).toBeNull();
    expect(screen.queryByText(/BIG_PROJECT_TERMS/)).toBeNull();
  });

  it("still names the project in the heading and the navigation label", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByRole("heading", { level: 1, name: CANONICAL_PHRASE }),
    ).toBeInTheDocument();
  });

  it("distinguishes a missing WhatsApp export from a quiet project", async () => {
    stub({
      timeline: timelineBody({ items: [], total: 0, projection_available: false }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByText("לא יובא קובץ WhatsApp, ולכן אין ציר התקדמות להציג."),
    ).toBeInTheDocument();
  });

  it("says a project with an import but no discussion simply has nothing", async () => {
    stub({ timeline: timelineBody({ items: [], total: 0 }) });
    renderWithProviders(<BigProjectPage />);

    const timelineSection = document.querySelector(".bp-section");
    await waitFor(() => expect(timelineSection).toHaveTextContent(NO_DATA_MESSAGE));
  });

  it("fails one section without blanking the other", async () => {
    stub({ timeline: "error" });
    renderWithProviders(<BigProjectPage />);

    // The timeline reports its own failure...
    expect(await screen.findByRole("alert")).toHaveTextContent("לא הצלחתי לטעון את הנתונים.");
    // ...and the activity table is still there.
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  it("offers a retry on a failed section", async () => {
    stub({ activities: "error" });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
  });

  it("does not render a failure as an empty result", async () => {
    stub({ activities: "error" });
    renderWithProviders(<BigProjectPage />);

    await screen.findByRole("alert");
    // A failure must not be dressed up as "the project has nothing".
    expect(screen.queryByText(NO_DATA_MESSAGE)).toBeNull();
  });

  it("survives a malformed response without taking the page down", async () => {
    stub({ activities: { configuration: CONFIGURED, items: [{ sys_id: 42 }], total: "lots" } });
    renderWithProviders(<BigProjectPage />);

    // The heading is still mounted, and the broken section says so.
    expect(
      await screen.findByRole("heading", { name: "הפרויקט הגדול", level: 1 }),
    ).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows no fabricated value while loading", () => {
    stub();
    renderWithProviders(<BigProjectPage />);

    // Before anything resolves there are no zeroes and no placeholder rows.
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getAllByRole("status").length).toBeGreaterThan(0);
  });
});
