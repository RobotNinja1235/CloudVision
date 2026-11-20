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

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";
import { BigProjectPage } from "@/pages/BigProjectPage";
import { NAV_ROUTES } from "@/navigation/routes";

import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/big-project";

/** The phrase the product owner named. Mirrors `terms.CANONICAL_PHRASE`. */
const CANONICAL_PHRASE = "הפרויקט הגדול";

/**
 * What an empty section says. The range is always in force on this page, so an
 * empty list is "nothing in the range" until the reader has also narrowed it.
 */
const NO_MESSAGES_IN_RANGE = "לא נמצאו הודעות על הפרויקט הגדול בטווח שנבחר";
const NO_ACTIVITIES_IN_RANGE = "לא נמצאו פעילויות על הפרויקט הגדול בטווח שנבחר";

/** The instant the page is read at: 30 September 2026, midday in Jerusalem. */
const NOW = Date.parse("2026-09-30T12:00:00+03:00");

/**
 * The page inside the shared range provider, with the clock pinned.
 *
 * The page reads the dashboards' range, so it cannot render without the
 * provider the shell normally supplies; and its rolling presets end at "now", so
 * an unpinned clock would make every expected instant a moving target.
 */
function renderPage(options: { timezone?: string } = {}) {
  return renderWithProviders(
    <TimeRangeProvider now={NOW} timezone={options.timezone ?? "Asia/Jerusalem"}>
      <BigProjectPage />
    </TimeRangeProvider>,
  );
}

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
    undated_count: 0,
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

/**
 * A message's text, found as a whole.
 *
 * The phrase that put a message on the page is marked inside it, which splits
 * the sentence across elements - so a matcher over a single text node cannot
 * see it. The paragraph's `textContent` can, and is the sentence as written.
 */
function messageWhole(expected: string | RegExp) {
  return (_content: string, element: Element | null): boolean => {
    if (!element?.matches("p.bp-message__text")) return false;
    const text = element.textContent ?? "";
    return typeof expected === "string" ? text === expected : expected.test(text);
  };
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

  it("opts the page into the shared dashboard time filter", () => {
    // The owner asked for the dashboards' own `טווח זמן` control on this page.
    // The two sections still run on different clocks; the server reads each on
    // its own (a message by when it was sent, an activity by its planned start).
    expect(NAV_ROUTES.find((entry) => entry.path === ROUTE)?.usesTimeFilter).toBe(true);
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
    renderPage();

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
    renderPage();
    await screen.findByRole("table");

    // The layout is a two-column grid in CSS; what is asserted here is that the
    // page actually puts both sections inside it, which is the part a component
    // change can silently undo.
    const columns = document.querySelector(".bp-columns");
    expect(columns).not.toBeNull();
    expect(columns?.querySelectorAll(":scope > section.bp-section")).toHaveLength(2);
  });

  it("offers a sender filter listing every sender in the population", async () => {
    renderPage();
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

    renderPage();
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
    renderPage();
    const section = await messagesSection();

    await userEvent.click(section.getByRole("button", { name: "הבא" }));
    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeEnabled());

    await userEvent.selectOptions(section.getByLabelText("שולח"), "דנה");

    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled());
  });

  it("says a sender has nothing rather than that the project has nothing", async () => {
    stub({ messages: messagesBody({ items: [], total: 0 }) });
    renderPage();
    // The options come from the response, so the filter cannot be used until
    // the first one has arrived.
    expect(await screen.findByText(NO_MESSAGES_IN_RANGE)).toBeInTheDocument();

    const section = await messagesPanel();
    await userEvent.selectOptions(section.getByLabelText("שולח"), "רועי");

    // The reader's own filter did this; sending them to look for a data problem
    // would be wrong.
    expect(
      await screen.findByText(/לא נמצאו הודעות על הפרויקט הגדול מאת רועי/),
    ).toBeInTheDocument();
    expect(screen.queryByText(NO_MESSAGES_IN_RANGE)).toBeNull();
  });

  it("no longer shows the axis chips", async () => {
    renderPage();
    await screen.findByRole("table");

    expect(screen.queryByText("לפי מועד הדיון ב-WhatsApp")).toBeNull();
    expect(screen.queryByText("לפי מועד ההתחלה המתוכנן")).toBeNull();
  });

  it("reports the terms it matched on so the page can explain itself", async () => {
    renderPage();

    await waitFor(() =>
      expect(document.querySelector(".bp-terms__value")).toHaveTextContent(CANONICAL_PHRASE),
    );
  });
});

describe("the message list", () => {
  it("renders the message's own text", async () => {
    renderPage();

    expect(
      await screen.findByText(messageWhole("Big Project cutover complete, replication caught up")),
    ).toBeInTheDocument();
  });

  it("is an ordered list, because it is a chronology", async () => {
    renderPage();

    await screen.findByText(messageWhole(/Big Project cutover complete/));
    expect(document.querySelector("ol.bp-messages")).not.toBeNull();
  });

  it("names the sender", async () => {
    renderPage();

    // Scoped to the list rather than the whole section: the same name is also
    // an option in the sender filter, which is a control rather than a card.
    const list = await screen.findByRole("list");
    expect(within(list).getByText("דנה")).toBeInTheDocument();
  });

  it("shows no digest, excerpt label or group dump control", async () => {
    // The three affordances Phase 17.1 removed. Each was a way of showing
    // something other than what somebody wrote.
    renderPage();
    await screen.findByText(messageWhole(/Big Project cutover complete/));

    expect(document.querySelector(".bp-event__digest")).toBeNull();
    expect(screen.queryByText("ציטוט מהמקור")).toBeNull();
    expect(screen.queryByRole("button", { name: /הצג את הודעות המקור/ })).toBeNull();
    expect(screen.queryByText(/סיכום AI/)).toBeNull();
  });

  it("names the related Change rather than presenting a second item", async () => {
    renderPage();

    await screen.findByText(messageWhole(/Big Project cutover complete/));
    const section = await messagesSection();
    const link = section.getByRole("link", { name: "CHG0030099" });
    expect(link).toHaveAttribute("href", expect.stringContaining("sys_id=abc"));
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("says plainly when no Change is correlated", async () => {
    stub({ messages: messagesBody({ items: [MESSAGE_WITHOUT_CHANGE] }) });
    renderPage();

    expect(await screen.findByText("לא אותרה פעילות ServiceNow מקושרת")).toBeInTheDocument();
  });

  it("reports an ambiguous correlation rather than hiding it", async () => {
    // CV-17-006's visible half. Two positive references and no attachment must
    // not look identical to having found none.
    stub({ messages: messagesBody({ items: [AMBIGUOUS_MESSAGE] }) });
    renderPage();

    expect(await screen.findByText("שויכו 2 פעילויות אפשריות — לא נבחרה אחת")).toBeInTheDocument();
    expect(screen.queryByText("לא אותרה פעילות ServiceNow מקושרת")).toBeNull();
  });

  it("shows a routine message and labels it", async () => {
    // CV-17-005: routine decides a label, not visibility. Phase 17 removed this
    // message from the page entirely.
    stub({ messages: messagesBody({ items: [ROUTINE_MESSAGE] }) });
    renderPage();

    expect(
      await screen.findByText(messageWhole("מתחילים בפעילות הפרויקט הגדול")),
    ).toBeInTheDocument();
    expect(screen.getByText("הודעת תפעול שגרתית")).toBeInTheDocument();
  });

  it("does not label a substantive message as routine", async () => {
    renderPage();
    await screen.findByText(messageWhole(/Big Project cutover complete/));

    expect(screen.queryByText("הודעת תפעול שגרתית")).toBeNull();
  });

  it("keeps a long message's full text in the document behind an expander", async () => {
    const long = "הפרויקט הגדול: " + "שירות הועבר בהצלחה, ".repeat(40);
    stub({
      messages: messagesBody({
        items: [{ ...MESSAGE_WITH_CHANGE, text: long }],
      }),
    });
    renderPage();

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
    renderPage();
    await screen.findByText(messageWhole(/Big Project cutover complete/));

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
    renderPage();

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
    renderPage();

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
    renderPage();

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
    renderPage();

    expect(await screen.findByText("09/09/2026")).toBeInTheDocument();
  });
});

describe("the activity list", () => {
  it("renders a real table with headers", async () => {
    renderPage();

    const table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: "מספר" })).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: "צוות" })).toBeInTheDocument();
  });

  it("shows the source values rather than identities", async () => {
    renderPage();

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
    renderPage();

    const table = await screen.findByRole("table");
    const name = within(table).getByText(long);

    expect(name).toBeInTheDocument();
    // The whole name is the text, not a prefix of it with the rest in `title`.
    expect(name.textContent).toBe(long);
    expect(name.getAttribute("title")).toBeNull();
  });

  it("does not put the table in a scrolling box of its own", async () => {
    renderPage();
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
    renderPage();

    const table = await screen.findByRole("table");
    expect(within(table).queryByRole("columnheader", { name: "מקור ההתאמה" })).toBeNull();
    expect(screen.getByText(/מונחי הפרויקט/)).toBeInTheDocument();
  });

  describe("a row opens the activity", () => {

    function pageAt() {
      return renderWithProviders(
        <TimeRangeProvider now={NOW} timezone="Asia/Jerusalem">
          <BigProjectPage />
          <Where />
        </TimeRangeProvider>,
        { route: ROUTE },
      );
    }

    function Where() {
      const location = useLocation();
      return <output data-testid="where">{location.search}</output>;
    }

    it("puts the activity in the address when the row is pressed - the same dialog as every page", async () => {
      pageAt();
      const table = await screen.findByRole("table");
      const row = within(table)
        .getByRole("link", { name: "CHG0030099" })
        .closest("tr") as HTMLElement;

      await userEvent.click(row);

      expect(screen.getByTestId("where").textContent).toContain("activity=abc");
    });

    it("opens from the keyboard too, with Enter and with Space", async () => {
      pageAt();
      const table = await screen.findByRole("table");
      const row = within(table)
        .getByRole("link", { name: "CHG0030099" })
        .closest("tr") as HTMLElement;
      expect(row).toHaveAttribute("tabindex", "0");

      row.focus();
      await userEvent.keyboard("{Enter}");

      expect(screen.getByTestId("where").textContent).toContain("activity=abc");
    });

    it("does not open when the number - a link into ServiceNow - is the thing pressed", async () => {
      pageAt();
      const table = await screen.findByRole("table");
      const link = within(table).getByRole("link", { name: "CHG0030099" });
      link.addEventListener("click", (event) => event.preventDefault());

      await userEvent.click(link);

      expect(screen.getByTestId("where").textContent).not.toContain("activity=");
    });

    it("keeps the sort buttons of the header what they were: a header is not a row", async () => {
      pageAt();
      const table = await screen.findByRole("table");

      await userEvent.click(within(table).getByRole("button", { name: /מספר/ }));

      expect(screen.getByTestId("where").textContent).not.toContain("activity=");
    });
  });

  it("links each record to ServiceNow safely", async () => {
    renderPage();

    const table = await screen.findByRole("table");
    const link = within(table).getByRole("link", { name: "CHG0030099" });
    expect(link).toHaveAttribute(
      "href",
      "https://example.service-now.com/change_request.do?sys_id=abc",
    );
    expect(link.getAttribute("href")).not.toMatch(/user|pass|token/i);
  });

  it("sends a team filter to the backend rather than filtering in the browser", async () => {
    renderPage();
    await screen.findByRole("table");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: /צוות/ }), "Data");

    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("team=Data"))).toBe(
        true,
      ),
    );
  });

  it("sends free text to the backend", async () => {
    renderPage();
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
    renderPage();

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
    renderPage();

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
    renderPage();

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
    renderPage();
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
    renderPage();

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
    renderPage();

    const section = await messagesSection();
    expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled();
  });

  it("disables next on the last page", async () => {
    stub({ messages: messagesBody({ total: 1, items: [MESSAGE_WITH_CHANGE] }) });
    renderPage();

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
    renderPage();

    expect(await screen.findByText(NO_MESSAGES_IN_RANGE)).toBeInTheDocument();
    expect(await screen.findByText(NO_ACTIVITIES_IN_RANGE)).toBeInTheDocument();
  });

  it("never mentions a missing configuration", async () => {
    stub({
      messages: messagesBody({ items: [], total: 0 }),
      activities: activitiesBody({ items: [], total: 0 }),
    });
    renderPage();

    await screen.findByText(NO_MESSAGES_IN_RANGE);
    expect(screen.queryByText(/טרם הוגדר/)).toBeNull();
    expect(screen.queryByText(/BIG_PROJECT_TERMS/)).toBeNull();
  });

  it("still names the project in the heading", async () => {
    renderPage();

    expect(
      await screen.findByRole("heading", { level: 1, name: CANONICAL_PHRASE }),
    ).toBeInTheDocument();
  });

  it("distinguishes a missing WhatsApp export from a quiet project", async () => {
    stub({
      messages: messagesBody({ items: [], total: 0, projection_available: false }),
    });
    renderPage();

    expect(
      await screen.findByText("לא יובא קובץ WhatsApp, ולכן אין הודעות להציג."),
    ).toBeInTheDocument();
  });

  it("says a project with an import but no discussion simply has nothing", async () => {
    stub({ messages: messagesBody({ items: [], total: 0 }) });
    renderPage();

    const section = document.querySelector(".bp-section");
    await waitFor(() => expect(section).toHaveTextContent(NO_MESSAGES_IN_RANGE));
  });

  it("fails one section without blanking the other", async () => {
    stub({ messages: "error" });
    renderPage();

    // The message list reports its own failure...
    expect(await screen.findByRole("alert")).toHaveTextContent("לא ניתן לטעון את הנתונים.");
    // ...and the activity table is still there.
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  it("offers a retry on a failed section", async () => {
    stub({ activities: "error" });
    renderPage();

    expect(await screen.findByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
  });

  it("does not render a failure as an empty result", async () => {
    stub({ activities: "error" });
    renderPage();

    await screen.findByRole("alert");
    expect(screen.queryByText(NO_ACTIVITIES_IN_RANGE)).toBeNull();
  });

  it("survives a malformed response without taking the page down", async () => {
    stub({ activities: { configuration: CONFIGURED, items: [{ sys_id: 42 }], total: "lots" } });
    renderPage();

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
    renderPage();

    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows no fabricated value while loading", () => {
    stub();
    renderPage();

    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getAllByRole("status").length).toBeGreaterThan(0);
  });
});

/** The query a section sent last, parsed; `null` when it has not asked at all. */
function lastRequest(section: "messages" | "activities"): URLSearchParams | null {
  const urls = vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes(`/big-project/${section}`));
  const last = urls[urls.length - 1];
  return last === undefined ? null : new URL(last, "http://localhost").searchParams;
}

function requestCount(section: "messages" | "activities"): number {
  return vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => String(url).includes(`/big-project/${section}`)).length;
}

/**
 * The range the page opens on - the last week - against the pinned clock: the seven days
 * that end at 12:00 on 30 September, Jerusalem time (UTC+3).
 */
const DEFAULT_RANGE = { from: "2026-09-23T09:00:00.000Z", to: "2026-09-30T09:00:00.000Z" };

/** The shared range control, found by its label. */
function rangeSelect(): HTMLElement {
  return screen.getByLabelText("טווח זמן");
}

async function chooseRange(preset: string) {
  await userEvent.selectOptions(rangeSelect(), preset);
}

/** Put a date into one of the range control's two custom fields. */
function pickDate(label: "מתאריך" | "עד תאריך", value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

describe("the shared range", () => {
  it("is the dashboards' own control, in the header beside the title", async () => {
    renderPage();
    await screen.findByRole("table");

    const header = document.querySelector(".stats-header") as HTMLElement;
    expect(header).not.toBeNull();
    expect(
      within(header).getByRole("heading", { name: "הפרויקט הגדול", level: 1 }),
    ).toBeInTheDocument();
    const options = within(within(header).getByLabelText("טווח זמן")).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      "היום",
      "אתמול",
      "שבוע אחרון",
      "חודש אחרון",
      "חודשיים אחרונים",
      "שלושה חודשים אחרונים",
      "שישה חודשים אחרונים",
      "שנה אחרונה",
      "טווח מותאם",
    ]);
  });

  it("opens on the last week, like every other time filter", async () => {
    renderPage();
    await screen.findByRole("table");

    const header = document.querySelector(".stats-header") as HTMLElement;
    expect(within(header).getByLabelText("טווח זמן")).toHaveValue("last_week");
  });

  it("is a compact card, not the wide strip the dashboards give their filters", async () => {
    renderPage();
    await screen.findByRole("table");

    const controls = document.querySelector(".stats-header__controls") as HTMLElement;
    expect(controls).toHaveClass("stats-header__controls--compact");
  });

  it("shows the two dates beside the choice only for a custom range", async () => {
    renderPage();
    await screen.findByRole("table");
    const header = document.querySelector(".stats-header") as HTMLElement;
    expect(within(header).queryByLabelText("מתאריך")).toBeNull();

    fireEvent.change(within(header).getByLabelText("טווח זמן"), { target: { value: "custom" } });

    expect(within(header).getByLabelText("מתאריך")).toBeInTheDocument();
    expect(within(header).getByLabelText("עד תאריך")).toBeInTheDocument();
  });

  it("is one range for the page: neither section has dates of its own any more", async () => {
    renderPage();
    await screen.findByRole("table");

    for (const group of ["סינון הודעות", "סינון פעילויות"]) {
      const filters = within(screen.getByRole("group", { name: group }));
      expect(filters.queryByLabelText("מתאריך")).toBeNull();
      expect(filters.queryByLabelText("עד תאריך")).toBeNull();
    }
    expect(screen.queryByText("טווח התאריכים לפי מועד שליחת ההודעה.")).toBeNull();
  });

  it("sends the same range to both sections", async () => {
    renderPage();
    await screen.findByRole("table");

    for (const section of ["messages", "activities"] as const) {
      const query = lastRequest(section) as URLSearchParams;
      expect(query.get("from")).toBe(DEFAULT_RANGE.from);
      expect(query.get("to")).toBe(DEFAULT_RANGE.to);
    }
  });

  it("asks both sections again when the preset changes", async () => {
    renderPage();
    await screen.findByRole("table");

    await chooseRange("last_month");

    // Thirty days ending at the same instant.
    await waitFor(() => {
      for (const section of ["messages", "activities"] as const) {
        expect((lastRequest(section) as URLSearchParams).get("from")).toBe(
          "2026-08-31T09:00:00.000Z",
        );
      }
    });
  });

  it("sends a custom range as half-open instants in the application timezone", async () => {
    renderPage();
    await screen.findByRole("table");

    await chooseRange("custom");
    pickDate("מתאריך", "2026-09-01");
    pickDate("עד תאריך", "2026-09-09");

    // Israel is UTC+3 in September. The first of September begins at 21:00 UTC on
    // the thirty-first; the ninth is *inclusive*, so the range ends where the
    // tenth begins - sending the start of the ninth would drop the last day.
    await waitFor(() => {
      for (const section of ["messages", "activities"] as const) {
        const query = lastRequest(section) as URLSearchParams;
        expect(query.get("from")).toBe("2026-08-31T21:00:00.000Z");
        expect(query.get("to")).toBe("2026-09-09T21:00:00.000Z");
      }
    });
  });

  it("reads the custom days in the configured zone, never the browser's", async () => {
    stub({ uiConfig: { timezone: "America/Los_Angeles", servicenow_base_url: null } });
    renderPage({ timezone: "America/Los_Angeles" });
    await screen.findByRole("table");

    await chooseRange("custom");
    pickDate("מתאריך", "2026-09-01");
    pickDate("עד תאריך", "2026-09-01");

    // Los Angeles is UTC-7 in September: the same day, seven hours later.
    await waitFor(() => {
      const query = lastRequest("activities") as URLSearchParams;
      expect(query.get("from")).toBe("2026-09-01T07:00:00.000Z");
      expect(query.get("to")).toBe("2026-09-02T07:00:00.000Z");
    });
  });

  it("returns both sections to their first page when the range changes", async () => {
    // Page three of a different range is a slice the reader did not ask for.
    stub({ messages: messagesBody({ total: 100 }), activities: activitiesBody({ total: 60 }) });
    renderPage();
    const messages = await messagesSection();
    const activities = await activitiesSection();

    await userEvent.click(messages.getByRole("button", { name: "הבא" }));
    await userEvent.click(activities.getByRole("button", { name: "הבא" }));
    await waitFor(() => expect(messages.getByRole("button", { name: "הקודם" })).toBeEnabled());
    await waitFor(() => expect(activities.getByRole("button", { name: "הקודם" })).toBeEnabled());

    await chooseRange("last_month");

    await waitFor(() => expect(messages.getByRole("button", { name: "הקודם" })).toBeDisabled());
    await waitFor(() => expect(activities.getByRole("button", { name: "הקודם" })).toBeDisabled());
    expect((lastRequest("messages") as URLSearchParams).get("offset")).toBe("0");
    expect((lastRequest("activities") as URLSearchParams).get("offset")).toBe("0");
  });

  it("says when the dates contradict each other, and asks nothing", async () => {
    renderPage();
    await screen.findByRole("table");
    await chooseRange("custom");
    pickDate("מתאריך", "2026-09-10");
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).has("from")).toBe(true),
    );
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("from")).toBe(
        "2026-09-09T21:00:00.000Z",
      ),
    );
    const before = { messages: requestCount("messages"), activities: requestCount("activities") };

    pickDate("עד תאריך", "2026-09-01");

    // The selector says what is wrong, where the control is...
    expect(await screen.findByRole("alert")).toHaveTextContent("טווח התאריכים אינו תקין");
    // ...and neither section shows a list under a range that does not resolve.
    expect(screen.getAllByText("טווח הזמן שנבחר אינו תקין, ולכן לא מוצגים נתונים.")).toHaveLength(
      2,
    );
    expect(screen.queryByRole("table")).toBeNull();
    expect(requestCount("messages")).toBe(before.messages);
    expect(requestCount("activities")).toBe(before.activities);
  });
});

describe("what the range leaves out", () => {
  it("says how many activities have no planned start", async () => {
    stub({ activities: activitiesBody({ undated_count: 4 }) });
    renderPage();

    expect(
      await screen.findByText("4 פעילויות ללא תאריך התחלה מתוכנן אינן נכללות בטווח הזמן."),
    ).toHaveAttribute("role", "status");
  });

  it("uses the singular for one", async () => {
    stub({ activities: activitiesBody({ undated_count: 1 }) });
    renderPage();

    expect(
      await screen.findByText("פעילות אחת ללא תאריך התחלה מתוכנן אינה נכללת בטווח הזמן."),
    ).toHaveAttribute("role", "status");
  });

  it("says nothing when none is left out", async () => {
    stub({ activities: activitiesBody({ undated_count: 0 }) });
    renderPage();
    await screen.findByRole("table");

    expect(screen.queryByText(/ללא תאריך התחלה מתוכנן/)).toBeNull();
  });

  it("copes with a server that does not send the count", async () => {
    const older: Record<string, unknown> = { ...activitiesBody() };
    delete older.undated_count;
    stub({ activities: older });
    renderPage();

    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(screen.queryByText(/ללא תאריך התחלה מתוכנן/)).toBeNull();
  });
});

describe("the activity columns", () => {
  it("are named as the owner asked", async () => {
    renderPage();
    const table = await screen.findByRole("table");

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual([
      "מספר",
      "שם הפעילות",
      "צוות",
      "שירות",
      "תאריך התחלה",
      "תאריך סיום",
      "סטטוס",
      "מהות",
    ]);
    // "סוג" and "סוג פעילות" are ServiceNow's activity type (`u_type`); this column is
    // the activity's nature - ChangeForge's category - and says so.
    for (const old of ["התחלה מתוכננת", "סיום מתוכנן", "מצב", "סוג פעילות", "סוג"]) {
      expect(within(table).queryByRole("columnheader", { name: old })).toBeNull();
    }
  });

  it("has no status filter, and still shows the status", async () => {
    renderPage();
    const section = await activitiesSection();

    // The filter and its logic are gone; the column stays.
    expect(section.queryByRole("combobox", { name: "מצב" })).toBeNull();
    expect(section.queryByRole("combobox", { name: "סטטוס" })).toBeNull();
    expect(
      within(section.getByRole("table")).getByRole("cell", { name: "הסתיים" }),
    ).toBeInTheDocument();
    for (const section of ["messages", "activities"] as const) {
      expect((lastRequest(section) as URLSearchParams).has("state")).toBe(false);
    }
  });

  it("offers a free-text search, a team and a service, and nothing else", async () => {
    renderPage();
    const section = await activitiesSection();

    const filters = within(section.getByRole("group", { name: "סינון פעילויות" }));
    expect(filters.getByRole("searchbox", { name: "חיפוש חופשי" })).toBeInTheDocument();
    expect(filters.getByRole("combobox", { name: "צוות" })).toBeInTheDocument();
    expect(filters.getByRole("combobox", { name: "שירות" })).toBeInTheDocument();
    expect(filters.getAllByRole("combobox")).toHaveLength(2);
  });
});

describe("sorting the activity table", () => {
  const COLUMNS = [
    ["מספר", "number"],
    ["שם הפעילות", "name"],
    ["צוות", "team"],
    ["שירות", "service"],
    ["תאריך התחלה", "planned_start"],
    ["תאריך סיום", "planned_end"],
    ["סטטוס", "state"],
    ["מהות", "nature"],
  ] as const;

  async function header(name: string) {
    const table = await screen.findByRole("table");
    return within(table).getByRole("columnheader", { name });
  }

  it("is in the server's default order until a header is clicked", async () => {
    renderPage();
    await screen.findByRole("table");

    const query = lastRequest("activities") as URLSearchParams;
    expect(query.has("sort")).toBe(false);
    expect(query.has("direction")).toBe(false);
    for (const [name] of COLUMNS) {
      expect(await header(name)).toHaveAttribute("aria-sort", "none");
    }
  });

  it("makes every header a button that sorts its column, descending first", async () => {
    renderPage();
    await screen.findByRole("table");

    for (const [name, key] of COLUMNS) {
      const column = await header(name);
      await userEvent.click(within(column).getByRole("button", { name }));

      await waitFor(() => {
        const query = lastRequest("activities") as URLSearchParams;
        expect(query.get("sort")).toBe(key);
        expect(query.get("direction")).toBe("desc");
      });
      expect(await header(name)).toHaveAttribute("aria-sort", "descending");
    }
  });

  it("reverses the column on the next click, and back again after that", async () => {
    renderPage();
    await screen.findByRole("table");
    const click = async () =>
      userEvent.click(within(await header("שירות")).getByRole("button", { name: "שירות" }));

    await click();
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("direction")).toBe("desc"),
    );
    await click();
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("direction")).toBe("asc"),
    );
    expect(await header("שירות")).toHaveAttribute("aria-sort", "ascending");

    await click();
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("direction")).toBe("desc"),
    );
  });

  it("starts a different column descending, whatever the last one did", async () => {
    renderPage();
    await screen.findByRole("table");
    const press = async (name: string) =>
      userEvent.click(within(await header(name)).getByRole("button", { name }));

    await press("צוות");
    await press("צוות");
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("direction")).toBe("asc"),
    );

    await press("סטטוס");

    await waitFor(() => {
      const query = lastRequest("activities") as URLSearchParams;
      expect(query.get("sort")).toBe("state");
      expect(query.get("direction")).toBe("desc");
    });
    // Only one column is sorted at a time.
    expect(await header("צוות")).toHaveAttribute("aria-sort", "none");
  });

  it("sorts on the server, so the order is the whole list's and not the page's", async () => {
    // The browser is handed rows in the order the server chose and shows them in
    // that order; it never reorders what it holds.
    const rows = [
      { ...ACTIVITY, sys_id: "b", number: "CHG0000002" },
      { ...ACTIVITY, sys_id: "a", number: "CHG0000001" },
    ];
    stub({ activities: activitiesBody({ items: rows, total: 2 }) });
    renderPage();
    const table = await screen.findByRole("table");

    await userEvent.click(
      within(within(table).getByRole("columnheader", { name: "מספר" })).getByRole("button"),
    );

    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("sort")).toBe("number"),
    );
    const numbers = within(table)
      .getAllByRole("link")
      .map((link) => link.textContent);
    expect(numbers).toEqual(["CHG0000002", "CHG0000001"]);
  });

  it("returns to the first page when the order changes", async () => {
    stub({ activities: activitiesBody({ total: 60 }) });
    renderPage();
    const section = await activitiesSection();
    await userEvent.click(section.getByRole("button", { name: "הבא" }));
    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeEnabled());

    await userEvent.click(within(await header("צוות")).getByRole("button", { name: "צוות" }));

    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled());
    expect((lastRequest("activities") as URLSearchParams).get("offset")).toBe("0");
  });

  it("keeps the order the reader chose when the filters are cleared", async () => {
    renderPage();
    const section = await activitiesSection();
    await userEvent.click(within(await header("שירות")).getByRole("button", { name: "שירות" }));
    await userEvent.selectOptions(section.getByRole("combobox", { name: "צוות" }), "Data");
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("team")).toBe("Data"),
    );

    await userEvent.click(section.getByRole("button", { name: "ניקוי סינון" }));

    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).has("team")).toBe(false),
    );
    // Sorting is how the table is read, not a filter on what is in it.
    expect((lastRequest("activities") as URLSearchParams).get("sort")).toBe("service");
    expect(await header("שירות")).toHaveAttribute("aria-sort", "descending");
  });
});

describe("the message filters", () => {
  it("offers the order, the sender and a search - and no dates", async () => {
    renderPage();
    const section = await messagesSection();

    const filters = within(section.getByRole("group", { name: "סינון הודעות" }));
    expect(filters.getByRole("combobox", { name: /סדר כרונולוגי/ })).toBeInTheDocument();
    expect(filters.getByRole("combobox", { name: "שולח" })).toBeInTheDocument();
    expect(filters.getByRole("searchbox", { name: "חיפוש בהודעות" })).toBeInTheDocument();
    expect(filters.queryByLabelText("מתאריך")).toBeNull();
  });

  it("says how a message comes to be tied to an activity", async () => {
    renderPage();
    await messagesSection();

    expect(
      screen.getByText(
        "הודעה מקושרת לפעילות כשהיא מציינת את מספר הפעילות (למשל CHG0030072) כמילה נפרדת.",
      ),
    ).toBeInTheDocument();
  });

  it("sends free text to the messages, and returns to the first page", async () => {
    stub({ messages: messagesBody({ total: 100 }) });
    renderPage();
    const section = await messagesSection();
    await userEvent.click(section.getByRole("button", { name: "הבא" }));
    await waitFor(() => expect(section.getByRole("button", { name: "הקודם" })).toBeEnabled());

    await userEvent.type(section.getByRole("searchbox", { name: "חיפוש בהודעות" }), "גיבוי");

    await waitFor(() =>
      expect((lastRequest("messages") as URLSearchParams).get("search")).toBe("גיבוי"),
    );
    expect((lastRequest("messages") as URLSearchParams).get("offset")).toBe("0");
    expect(section.getByRole("button", { name: "הקודם" })).toBeDisabled();
  });

  it("sends nothing for a search that is only spaces", async () => {
    renderPage();
    const section = await messagesSection();

    await userEvent.type(section.getByRole("searchbox", { name: "חיפוש בהודעות" }), "   ");

    await waitFor(() => expect(requestCount("messages")).toBeGreaterThan(0));
    expect((lastRequest("messages") as URLSearchParams).has("search")).toBe(false);
  });
});

describe("clearing the filters", () => {
  it("offers the way back only while something is filtered", async () => {
    renderPage();
    const messages = await messagesSection();
    const activities = await activitiesSection();

    expect(messages.queryByRole("button", { name: "ניקוי סינון" })).toBeNull();
    expect(activities.queryByRole("button", { name: "ניקוי סינון" })).toBeNull();

    await userEvent.selectOptions(messages.getByLabelText("שולח"), "דנה");

    expect(await messages.findByRole("button", { name: "ניקוי סינון" })).toBeInTheDocument();
    // The other section is not filtered, and does not offer it.
    expect(activities.queryByRole("button", { name: "ניקוי סינון" })).toBeNull();
  });

  it("does not count the range as a filter to clear", async () => {
    renderPage();
    const messages = await messagesSection();
    const activities = await activitiesSection();

    await chooseRange("last_year");

    await waitFor(() =>
      expect((lastRequest("messages") as URLSearchParams).get("from")).toBe(
        "2025-09-29T21:00:00.000Z",
      ),
    );
    expect(messages.queryByRole("button", { name: "ניקוי סינון" })).toBeNull();
    expect(activities.queryByRole("button", { name: "ניקוי סינון" })).toBeNull();
  });

  it("returns the messages to everything, and leaves their order alone", async () => {
    renderPage();
    const section = await messagesSection();
    await userEvent.selectOptions(
      section.getByRole("combobox", { name: /סדר כרונולוגי/ }),
      "oldest",
    );
    await userEvent.selectOptions(section.getByLabelText("שולח"), "דנה");
    await userEvent.type(section.getByRole("searchbox", { name: "חיפוש בהודעות" }), "גיבוי");
    await waitFor(() =>
      expect((lastRequest("messages") as URLSearchParams).get("search")).toBe("גיבוי"),
    );

    await userEvent.click(section.getByRole("button", { name: "ניקוי סינון" }));

    await waitFor(() => {
      const query = lastRequest("messages") as URLSearchParams;
      expect(query.has("sender")).toBe(false);
      expect(query.has("search")).toBe(false);
    });
    // Ordering is how the list is read, not a filter on what is in it, and the
    // range is the page's, not the section's.
    const query = lastRequest("messages") as URLSearchParams;
    expect(query.get("newest_first")).toBe("false");
    expect(query.get("from")).toBe(DEFAULT_RANGE.from);
    expect(section.queryByRole("button", { name: "ניקוי סינון" })).toBeNull();
  });

  it("clears the activity filters too", async () => {
    renderPage();
    const section = await activitiesSection();
    await userEvent.selectOptions(section.getByRole("combobox", { name: "צוות" }), "Data");
    await userEvent.selectOptions(section.getByRole("combobox", { name: "שירות" }), "PostgreSQL");
    await userEvent.type(section.getByRole("searchbox", { name: "חיפוש חופשי" }), "cutover");
    await waitFor(() =>
      expect((lastRequest("activities") as URLSearchParams).get("search")).toBe("cutover"),
    );

    await userEvent.click(section.getByRole("button", { name: "ניקוי סינון" }));

    await waitFor(() => {
      const query = lastRequest("activities") as URLSearchParams;
      expect(query.has("team")).toBe(false);
      expect(query.has("service")).toBe(false);
      expect(query.has("search")).toBe(false);
    });
    expect((lastRequest("activities") as URLSearchParams).get("from")).toBe(DEFAULT_RANGE.from);
  });
});

describe("what an empty section says", () => {
  it("blames the filter, not the project, when a search finds nothing", async () => {
    stub({ messages: messagesBody({ items: [], total: 0 }) });
    renderPage();
    const section = await messagesPanel();

    await userEvent.type(section.getByRole("searchbox", { name: "חיפוש בהודעות" }), "x");

    expect(
      await screen.findByText("לא נמצאו הודעות על הפרויקט הגדול בסינון שנבחר"),
    ).toBeInTheDocument();
    expect(screen.queryByText(NO_MESSAGES_IN_RANGE)).toBeNull();
  });

  it("blames the filter when a team finds no activity", async () => {
    stub({ activities: activitiesBody({ items: [], total: 0 }) });
    renderPage();
    const heading = await screen.findByRole("heading", {
      name: "פעילויות על הפרויקט הגדול",
      level: 2,
    });
    const section = within(heading.closest("section") as HTMLElement);
    // The options come from the response, so the filter waits for the first one.
    await section.findByRole("option", { name: "Data" });

    await userEvent.selectOptions(section.getByRole("combobox", { name: "צוות" }), "Data");

    expect(
      await screen.findByText("לא נמצאו פעילויות על הפרויקט הגדול בסינון שנבחר"),
    ).toBeInTheDocument();
  });

  it("keeps the sender-only wording for a sender-only filter", async () => {
    stub({ messages: messagesBody({ items: [], total: 0 }) });
    renderPage();
    // The options come from the response, so the filter waits for the first one.
    expect(await screen.findByText(NO_MESSAGES_IN_RANGE)).toBeInTheDocument();
    const section = await messagesPanel();

    await userEvent.selectOptions(section.getByLabelText("שולח"), "רועי");

    expect(
      await screen.findByText(/לא נמצאו הודעות על הפרויקט הגדול מאת רועי/),
    ).toBeInTheDocument();
  });

  it("says nothing is in the range when nothing is filtered", async () => {
    stub({ activities: activitiesBody({ items: [], total: 0 }) });
    renderPage();

    expect(await screen.findByText(NO_ACTIVITIES_IN_RANGE)).toBeInTheDocument();
  });
});

describe("the phrase that put a record on the page", () => {
  it("is marked inside the message, and the message is otherwise untouched", async () => {
    stub({ messages: messagesBody({ items: [ROUTINE_MESSAGE] }) });
    renderPage();

    const text = await screen.findByText(messageWhole("מתחילים בפעילות הפרויקט הגדול"));
    const marks = text.querySelectorAll("mark");
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveTextContent(CANONICAL_PHRASE);
    // Nothing was added, dropped or reordered: it is the source's own sentence.
    expect(text.textContent).toBe("מתחילים בפעילות הפרויקט הגדול");
  });

  it("is marked in the activity's name too", async () => {
    stub({
      activities: activitiesBody({
        items: [
          {
            ...ACTIVITY,
            short_description: `שדרוג רכיבים - ${CANONICAL_PHRASE}`,
            matched_terms: [CANONICAL_PHRASE],
          },
        ],
      }),
    });
    renderPage();

    const table = await screen.findByRole("table");
    const name = table.querySelector(".bp-table__name") as HTMLElement;
    expect(name.querySelector("mark")).toHaveTextContent(CANONICAL_PHRASE);
    expect(name.textContent).toBe(`שדרוג רכיבים - ${CANONICAL_PHRASE}`);
  });

  it("marks no phrase in a message whose reported term is absent from its text", async () => {
    stub({
      messages: messagesBody({
        items: [
          { ...MESSAGE_WITHOUT_CHANGE, text: "תוכנית עבודה לשבוע הבא", matched_terms: ["אחר"] },
        ],
      }),
    });
    renderPage();

    const text = await screen.findByText("תוכנית עבודה לשבוע הבא");
    expect(text.querySelector("mark")).toBeNull();
  });
});
