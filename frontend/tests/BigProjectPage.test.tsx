/**
 * The Big Project page.
 *
 * What is pinned here is what the page *claims*. Two sections side by side that
 * fail independently, a configuration state distinguishable from an empty
 * project, a message shown in its own words rather than summarised, and a
 * malformed response that costs one panel rather than the page.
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

const MESSAGE_WITH_CHANGE = {
  message_id: 1,
  occurred_at: "2026-06-10T09:00:00+00:00",
  sender: "דנה",
  text: "Big Project cutover complete, replication caught up",
  is_routine: false,
  matched_terms: ["Big Project"],
  related_change: {
    sys_id: "abc",
    number: "CHG0030099",
    short_description: "Big Project database cutover",
  },
  correlation_count: 1,
};

const MESSAGE_WITHOUT_CHANGE = {
  message_id: 2,
  occurred_at: "2026-06-09T09:00:00+00:00",
  sender: "רועי",
  text: "Big Project planning call",
  is_routine: false,
  matched_terms: ["Big Project"],
  related_change: null,
  correlation_count: 0,
};

const ROUTINE_MESSAGE = {
  message_id: 3,
  occurred_at: "2026-06-08T09:00:00+00:00",
  sender: "צוות NOC",
  text: "מתחילים בפעילות הפרויקט הגדול",
  is_routine: true,
  matched_terms: [CANONICAL_PHRASE],
  related_change: null,
  correlation_count: 0,
};

const AMBIGUOUS_MESSAGE = {
  message_id: 4,
  occurred_at: "2026-06-07T09:00:00+00:00",
  sender: "דנה",
  text: "Big Project - שני שינויים רצים במקביל",
  is_routine: false,
  matched_terms: ["Big Project"],
  related_change: null,
  correlation_count: 2,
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

function messagesBody(overrides: Record<string, unknown> = {}) {
  return {
    configuration: CONFIGURED,
    items: [MESSAGE_WITH_CHANGE],
    total: 1,
    limit: 25,
    offset: 0,
    projection_available: true,
    senders: ["דנה", "רועי", "צוות NOC"],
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
function stub(options: { messages?: unknown; activities?: unknown; uiConfig?: unknown } = {}) {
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
      if (url.includes("/big-project/messages")) {
        const body = options.messages ?? messagesBody();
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

/** The messages section, as an element to scope queries to. */
async function messagesSection() {
  const list = await screen.findByRole("list");
  return within(list.closest("section") as HTMLElement);
}

/**
 * The messages section, found by its heading rather than by its list.
 *
 * `messagesSection` needs an `<ol>`, which an empty section does not render -
 * so the empty-state cases need this one.
 */
async function messagesPanel() {
  const heading = await screen.findByRole("heading", {
    name: "הודעות WhatsApp על הפרויקט הגדול",
    level: 2,
  });
  return within(heading.closest("section") as HTMLElement);
}

/** The activities section, likewise. */
async function activitiesSection() {
  const table = await screen.findByRole("table");
  return within(table.closest("section") as HTMLElement);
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
      await screen.findByRole("heading", {
        name: "הודעות WhatsApp על הפרויקט הגדול",
        level: 2,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "פעילויות על הפרויקט הגדול", level: 2 }),
    ).toBeInTheDocument();
  });

  it("places the two sections side by side rather than stacked", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByRole("table");

    // The layout is a two-column grid in CSS; what is asserted here is that the
    // page actually puts both sections inside it, which is the part a component
    // change can silently undo.
    const columns = document.querySelector(".bp-columns");
    expect(columns).not.toBeNull();
    expect(columns?.querySelectorAll(":scope > section.bp-section")).toHaveLength(2);
  });

  it("offers a sender filter listing every sender in the population", async () => {
    renderWithProviders(<BigProjectPage />);
    const section = await messagesSection();

    const select = section.getByLabelText("שולח");

    expect(select).toBeInTheDocument();
    // "All senders" plus the three the response reported. The options come
    // from the whole qualifying population, not from the current page, so
    // paging cannot change them.
    expect(within(select as HTMLElement).getAllByRole("option")).toHaveLength(4);
    expect(within(select as HTMLElement).getByRole("option", { name: "רועי" })).toBeInTheDocument();
  });

  it("asks the server for one sender, encoded", async () => {
    const fetchMock = vi.fn(async (input: unknown) => {
      const url = String(input);
      if (url.includes("/ui-config")) {
        return jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
      }
      if (url.includes("/big-project/messages")) return jsonResponse(messagesBody());
      if (url.includes("/big-project/activities")) return jsonResponse(activitiesBody());
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithProviders(<BigProjectPage />);
    const section = await messagesSection();
    await userEvent.selectOptions(section.getByLabelText("שולח"), "צוות NOC");

    await waitFor(() => {
      // Read back through the parser rather than matched as a substring: what
      // matters is that the name survives the round trip intact, whichever
      // legal encoding of a space the builder chose.
      const senders = fetchMock.mock.calls
        .map((call) => String(call[0]))
        .filter((url) => url.includes("/big-project/messages"))
        .map((url) => new URL(url, "http://localhost").searchParams.get("sender"));
      expect(senders).toContain("צוות NOC");
    });
  });

  it("returns to the first page when the sender changes", async () => {
    // Page four of a narrower population is an empty list the reader cannot
    // explain.
    stub({ messages: messagesBody({ total: 100 }) });
    renderWithProviders(<BigProjectPage />);
    const section = await messagesSection();

    await userEvent.click(section.getByRole("button", { name: "הבא" }));
    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeEnabled());

    await userEvent.selectOptions(section.getByLabelText("שולח"), "דנה");

    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled());
  });

  it("says a sender has nothing rather than that the project has nothing", async () => {
    stub({ messages: messagesBody({ items: [], total: 0 }) });
    renderWithProviders(<BigProjectPage />);
    // The options come from the response, so the filter cannot be used until
    // the first one has arrived.
    expect(await screen.findByText(NO_DATA_MESSAGE)).toBeInTheDocument();

    const section = await messagesPanel();
    await userEvent.selectOptions(section.getByLabelText("שולח"), "רועי");

    // The reader's own filter did this; sending them to look for a data problem
    // would be wrong.
    expect(
      await screen.findByText(/לא נמצאו הודעות על הפרויקט הגדול מאת רועי/),
    ).toBeInTheDocument();
    expect(screen.queryByText(NO_DATA_MESSAGE)).toBeNull();
  });

  it("no longer shows the axis chips", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByRole("table");

    expect(screen.queryByText("לפי מועד הדיון ב-WhatsApp")).toBeNull();
    expect(screen.queryByText("לפי מועד ההתחלה המתוכנן")).toBeNull();
  });

  it("reports the terms it matched on so the page can explain itself", async () => {
    renderWithProviders(<BigProjectPage />);

    await waitFor(() =>
      expect(document.querySelector(".bp-terms__value")).toHaveTextContent(CANONICAL_PHRASE),
    );
  });
});

describe("the message list", () => {
  it("renders the message's own text", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByText("Big Project cutover complete, replication caught up"),
    ).toBeInTheDocument();
  });

  it("is an ordered list, because it is a chronology", async () => {
    renderWithProviders(<BigProjectPage />);

    await screen.findByText(/Big Project cutover complete/);
    expect(document.querySelector("ol.bp-messages")).not.toBeNull();
  });

  it("names the sender", async () => {
    renderWithProviders(<BigProjectPage />);

    // Scoped to the list rather than the whole section: the same name is also
    // an option in the sender filter, which is a control rather than a card.
    const list = await screen.findByRole("list");
    expect(within(list).getByText("דנה")).toBeInTheDocument();
  });

  it("shows no digest, excerpt label or group dump control", async () => {
    // The three affordances Phase 17.1 removed. Each was a way of showing
    // something other than what somebody wrote.
    renderWithProviders(<BigProjectPage />);
    await screen.findByText(/Big Project cutover complete/);

    expect(document.querySelector(".bp-event__digest")).toBeNull();
    expect(screen.queryByText("ציטוט מהמקור")).toBeNull();
    expect(screen.queryByRole("button", { name: /הצג את הודעות המקור/ })).toBeNull();
    expect(screen.queryByText(/סיכום AI/)).toBeNull();
  });

  it("names the related Change rather than presenting a second item", async () => {
    renderWithProviders(<BigProjectPage />);

    await screen.findByText(/Big Project cutover complete/);
    const section = await messagesSection();
    const link = section.getByRole("link", { name: "CHG0030099" });
    expect(link).toHaveAttribute("href", expect.stringContaining("sys_id=abc"));
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("says plainly when no Change is correlated", async () => {
    stub({ messages: messagesBody({ items: [MESSAGE_WITHOUT_CHANGE] }) });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("לא אותרה פעילות ServiceNow מקושרת")).toBeInTheDocument();
  });

  it("reports an ambiguous correlation rather than hiding it", async () => {
    // CV-17-006's visible half. Two positive references and no attachment must
    // not look identical to having found none.
    stub({ messages: messagesBody({ items: [AMBIGUOUS_MESSAGE] }) });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("שויכו 2 פעילויות אפשריות — לא נבחרה אחת")).toBeInTheDocument();
    expect(screen.queryByText("לא אותרה פעילות ServiceNow מקושרת")).toBeNull();
  });

  it("shows a routine message and labels it", async () => {
    // CV-17-005: routine decides a label, not visibility. Phase 17 removed this
    // message from the page entirely.
    stub({ messages: messagesBody({ items: [ROUTINE_MESSAGE] }) });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("מתחילים בפעילות הפרויקט הגדול")).toBeInTheDocument();
    expect(screen.getByText("הודעת תפעול שגרתית")).toBeInTheDocument();
  });

  it("does not label a substantive message as routine", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByText(/Big Project cutover complete/);

    expect(screen.queryByText("הודעת תפעול שגרתית")).toBeNull();
  });

  it("keeps a long message's full text in the document behind an expander", async () => {
    const long = "הפרויקט הגדול: " + "שירות הועבר בהצלחה, ".repeat(40);
    stub({
      messages: messagesBody({
        items: [{ ...MESSAGE_WITH_CHANGE, text: long }],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    const expander = await screen.findByRole("button", { name: "הצג את ההודעה המלאה" });
    expect(expander).toHaveAttribute("aria-expanded", "false");

    // Clamped for height, never truncated: the whole string is already in the
    // DOM while collapsed, which is what keeps it findable and readable to a
    // screen reader. Asserted on `textContent` rather than through a text
    // matcher, because the matcher normalises whitespace and would compare a
    // trimmed copy against the original.
    const body = document.getElementById(
      expander.getAttribute("aria-controls") as string,
    ) as HTMLElement;
    expect(body).not.toBeNull();
    expect(body.textContent).toBe(long);
    expect(body.className).toContain("bp-message__text--clamped");

    await userEvent.click(expander);
    expect(body.className).not.toContain("bp-message__text--clamped");
    expect(expander).toHaveAttribute("aria-expanded", "true");
    expect(expander).toHaveAccessibleName("הצג פחות");
  });

  it("can be reversed chronologically", async () => {
    renderWithProviders(<BigProjectPage />);
    await screen.findByText(/Big Project cutover complete/);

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

  it("renders every message with a stable, non-duplicated key", async () => {
    // One canonical message id is one item. React warns to the console the
    // moment two siblings share a key, so rendering several distinct messages
    // and asserting silence is the frontend half of that contract.
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    stub({
      messages: messagesBody({
        total: 3,
        items: [
          { ...MESSAGE_WITH_CHANGE, message_id: 101 },
          { ...MESSAGE_WITH_CHANGE, message_id: 102 },
          { ...MESSAGE_WITH_CHANGE, message_id: 103, text: "עוד עדכון" },
        ],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("עוד עדכון")).toBeInTheDocument();

    const keyWarning = errorSpy.mock.calls.some(
      (call) => String(call[0]).includes("unique") && String(call[0]).includes("key"),
    );
    expect(keyWarning).toBe(false);
    errorSpy.mockRestore();
  });
});

describe("application timezone", () => {
  it("renders message timestamps in the configured application timezone", async () => {
    // CV-17-002: the same instant, formatted with an explicit `timeZone`, must
    // read identically whichever zone the test process itself runs in - proof
    // the rendering path never falls back to `toLocaleString()`'s implicit
    // browser zone.
    stub({
      uiConfig: { timezone: "Asia/Jerusalem", servicenow_base_url: null },
      messages: messagesBody({
        items: [{ ...MESSAGE_WITH_CHANGE, occurred_at: "2026-09-08T22:30:00Z" }],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    // 22:30 UTC + 3 hours (Israel, IDT in September) = 01:30 the *next* day.
    const section = await messagesSection();
    expect(section.getByText(/09\/09\/2026/)).toBeInTheDocument();
  });

  it("renders the same instant differently under a different configured zone", async () => {
    stub({
      uiConfig: { timezone: "America/Los_Angeles", servicenow_base_url: null },
      messages: messagesBody({
        items: [{ ...MESSAGE_WITH_CHANGE, occurred_at: "2026-09-08T22:30:00Z" }],
      }),
    });
    renderWithProviders(<BigProjectPage />);

    // 22:30 UTC - 7 hours (PDT) = 15:30 the same day.
    const section = await messagesSection();
    expect(section.getByText(/08\/09\/2026/)).toBeInTheDocument();
  });

  it("moves the activity calendar day when the configured zone crosses midnight", async () => {
    stub({
      uiConfig: { timezone: "Asia/Jerusalem", servicenow_base_url: null },
      activities: activitiesBody({
        items: [{ ...ACTIVITY, planned_start: "2026-09-08T22:30:00Z" }],
      }),
    });
    renderWithProviders(<BigProjectPage />);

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

  it("shows the activity name in full rather than clamping it", async () => {
    // A truncated activity name is the one thing this table exists to show, and
    // the `title` tooltip the clamp relied on is unreachable by touch and
    // absent from a printed page.
    const long = "שדרוג מסד הנתונים הראשי באתר הצפוני, כולל העברת שירותים והרצת בדיקות קבלה מלאות";
    stub({ activities: activitiesBody({ items: [{ ...ACTIVITY, short_description: long }] }) });
    renderWithProviders(<BigProjectPage />);

    const table = await screen.findByRole("table");
    const name = within(table).getByText(long);

    expect(name).toBeInTheDocument();
    // The whole name is the text, not a prefix of it with the rest in `title`.
    expect(name.textContent).toBe(long);
    expect(name.getAttribute("title")).toBeNull();
  });

  it("does not put the table in a scrolling box of its own", async () => {
    renderWithProviders(<BigProjectPage />);
    const table = await screen.findByRole("table");

    // A second scrolling context inside a page that already scrolls is how the
    // last two columns became undiscoverable.
    expect(table.closest(".bp-table__scroll")).toBeNull();
  });

  it("explains why the rows are present, once, rather than on every row", async () => {
    // This used to read the `מקור ההתאמה` column, which printed the matched
    // term on each row. With one canonical phrase that was the same value in
    // every cell, taking width from the activity name for no added
    // information. The explanation moved to the page's terms line, which is
    // where a fact that is identical for every row belongs.
    renderWithProviders(<BigProjectPage />);

    const table = await screen.findByRole("table");
    expect(within(table).queryByRole("columnheader", { name: "מקור ההתאמה" })).toBeNull();
    expect(screen.getByText(/מונחי הפרויקט/)).toBeInTheDocument();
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
    const section = await activitiesSection();
    await userEvent.click(section.getByRole("button", { name: "הבא" }));

    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("offset=25"))).toBe(
        true,
      ),
    );
  });

  it("cannot page backwards from the first page", async () => {
    renderWithProviders(<BigProjectPage />);

    const section = await activitiesSection();
    expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled();
  });
});

describe("message paging", () => {
  const manyMessages = (count: number) =>
    Array.from({ length: count }, (_, index) => ({
      ...MESSAGE_WITH_CHANGE,
      message_id: 1000 + index,
    }));

  it("pages the messages with a bounded request", async () => {
    stub({ messages: messagesBody({ total: 60, items: manyMessages(25) }) });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByText("מוצגות 25 מתוך 60 הודעות")).toBeInTheDocument();
    const section = await messagesSection();
    await userEvent.click(section.getByRole("button", { name: "הבא" }));

    await waitFor(() =>
      expect(
        vi
          .mocked(fetch)
          .mock.calls.some(
            ([url]) =>
              String(url).includes("/big-project/messages") && String(url).includes("offset=25"),
          ),
      ).toBe(true),
    );
  });

  it("never asks for more than one page at a time", async () => {
    // The browser must not be handed the whole population to slice for itself.
    stub({ messages: messagesBody({ total: 4000, items: manyMessages(25) }) });
    renderWithProviders(<BigProjectPage />);
    await screen.findByText("מוצגות 25 מתוך 4000 הודעות");

    const requested = vi
      .mocked(fetch)
      .mock.calls.map(([url]) => String(url))
      .filter((url) => url.includes("/big-project/messages"));
    expect(requested.length).toBeGreaterThan(0);
    for (const url of requested) {
      expect(url).toContain("limit=25");
    }
  });

  it("resets the message page when the order is reversed", async () => {
    stub({ messages: messagesBody({ total: 60, items: manyMessages(25) }) });
    renderWithProviders(<BigProjectPage />);

    const section = await messagesSection();
    await userEvent.click(section.getByRole("button", { name: "הבא" }));
    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("offset=25"))).toBe(
        true,
      ),
    );

    await userEvent.selectOptions(section.getByLabelText("סדר כרונולוגי"), "הישן ביותר קודם");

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

  it("cannot page the messages backwards from the first page", async () => {
    renderWithProviders(<BigProjectPage />);

    const section = await messagesSection();
    expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled();
  });

  it("disables next on the last page", async () => {
    stub({ messages: messagesBody({ total: 1, items: [MESSAGE_WITH_CHANGE] }) });
    renderWithProviders(<BigProjectPage />);

    const section = await messagesSection();
    expect(section.getByRole("button", { name: "הבא" })).toBeDisabled();
  });
});

describe("the states", () => {
  it("reports an empty project as empty, never as unconfigured", async () => {
    stub({
      messages: messagesBody({ items: [], total: 0 }),
      activities: activitiesBody({ items: [], total: 0 }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findAllByText(NO_DATA_MESSAGE)).toHaveLength(2);
  });

  it("never mentions a missing configuration", async () => {
    stub({
      messages: messagesBody({ items: [], total: 0 }),
      activities: activitiesBody({ items: [], total: 0 }),
    });
    renderWithProviders(<BigProjectPage />);

    await screen.findAllByText(NO_DATA_MESSAGE);
    expect(screen.queryByText(/טרם הוגדר/)).toBeNull();
    expect(screen.queryByText(/BIG_PROJECT_TERMS/)).toBeNull();
  });

  it("still names the project in the heading", async () => {
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByRole("heading", { level: 1, name: CANONICAL_PHRASE }),
    ).toBeInTheDocument();
  });

  it("distinguishes a missing WhatsApp export from a quiet project", async () => {
    stub({
      messages: messagesBody({ items: [], total: 0, projection_available: false }),
    });
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByText("לא יובא קובץ WhatsApp, ולכן אין הודעות להציג."),
    ).toBeInTheDocument();
  });

  it("says a project with an import but no discussion simply has nothing", async () => {
    stub({ messages: messagesBody({ items: [], total: 0 }) });
    renderWithProviders(<BigProjectPage />);

    const section = document.querySelector(".bp-section");
    await waitFor(() => expect(section).toHaveTextContent(NO_DATA_MESSAGE));
  });

  it("fails one section without blanking the other", async () => {
    stub({ messages: "error" });
    renderWithProviders(<BigProjectPage />);

    // The message list reports its own failure...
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
    expect(screen.queryByText(NO_DATA_MESSAGE)).toBeNull();
  });

  it("survives a malformed response without taking the page down", async () => {
    stub({ activities: { configuration: CONFIGURED, items: [{ sys_id: 42 }], total: "lots" } });
    renderWithProviders(<BigProjectPage />);

    expect(
      await screen.findByRole("heading", { name: "הפרויקט הגדול", level: 1 }),
    ).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("rejects a message body missing its routine flag", async () => {
    // The flag drives a visible label, so a body without it must fail the panel
    // rather than render as "not routine" and quietly mislabel the message.
    const withoutFlag: Record<string, unknown> = { ...MESSAGE_WITH_CHANGE };
    delete withoutFlag.is_routine;
    stub({ messages: messagesBody({ items: [withoutFlag] }) });
    renderWithProviders(<BigProjectPage />);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows no fabricated value while loading", () => {
    stub();
    renderWithProviders(<BigProjectPage />);

    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getAllByRole("status").length).toBeGreaterThan(0);
  });
});
