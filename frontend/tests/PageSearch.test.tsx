import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  GENERIC_SEARCH_LABEL,
  PageSearch,
  PageSearchProvider,
  SEARCH_TARGETS,
  searchTargetOf,
} from "@/features/search/PageSearch";
import { App } from "@/App";
import { NAV_ROUTES } from "@/navigation/routes";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The search bar every page with records wears: where it is drawn, what opens, and what it asks.
 */

function row(index: number) {
  return {
    team_id: "t1",
    team_name: "Identity",
    mapping_status: "mapped",
    sys_id: `r${index}`,
    number: `INC000000${index}`,
    short_description: `Disk full ${index}`,
    impact: "high",
    impact_label: "High",
    state_key: "in_progress",
    state_label: "בטיפול",
    date: "2026-10-04T10:00:00Z",
    service: "Kafka",
    project: "Polaris",
    project_id: "p1",
  };
}

function page(records: unknown[], total = records.length, query = "") {
  return { query, total, offset: 0, limit: 10, date_kind: "opened", records };
}

let seen: string[] = [];

function answer(body: (url: URL) => unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: unknown) => {
      const url = new URL(String(input), "http://localhost");
      seen.push(`${url.pathname}${url.search}`);
      if (url.pathname.endsWith("/ui-config")) {
        return Promise.resolve(jsonResponse({ timezone: "Asia/Jerusalem" }));
      }
      if (url.pathname.endsWith("/search-fields")) {
        return Promise.resolve(jsonResponse({ fields: [] }));
      }
      return Promise.resolve(jsonResponse(body(url)));
    }),
  );
}

beforeEach(() => {
  seen = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** The bar with the provider that mounts its dialog, as the shell has them. */
function renderBar(options: { route: string }) {
  return renderWithProviders(
    <PageSearchProvider>
      <PageSearch />
    </PageSearchProvider>,
    options,
  );
}

const BAR = {
  all: "חיפוש רשומות בServiceNow",
  changes: "חיפוש פעילויות בServiceNow",
  incidents: "חיפוש טיקטים בServiceNow",
  requests: "חיפוש בקשות בServiceNow",
  problems: "חיפוש תקלות בServiceNow",
} as const;

const bar = (name: string) => screen.getByRole("button", { name });

describe("what the bar says, and where", () => {
  it.each([
    ["/statistics/changes", "changes"],
    ["/statistics/changes/today", "changes"],
    ["/statistics/incidents", "incidents"],
    ["/statistics/requests", "requests"],
    ["/statistics/problems", "problems"],
  ] as const)("%s says what its own page lists", (path, page) => {
    expect(searchTargetOf(path)?.page).toBe(page);
    answer(() => ({}));
    renderBar({ route: path });

    expect(bar(BAR[page])).toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  it.each(["/", "/ai", "/dci", "/big-project", "/coordination", "/statistics"])(
    "%s says records, for it has no list of its own",
    (path) => {
      expect(searchTargetOf(path)).toBeNull();
      answer(() => ({}));
      renderBar({ route: path });

      expect(bar(GENERIC_SEARCH_LABEL)).toBeInTheDocument();
      expect(GENERIC_SEARCH_LABEL).toBe(BAR.all);
    },
  );

  it("keeps the four lists in the order of the Cloud Statistics menu", () => {
    const menu = NAV_ROUTES.find((route) => route.path === "/statistics")?.children ?? [];
    expect(SEARCH_TARGETS.map((target) => target.path)).toEqual(menu.map((route) => route.path));
  });
});

describe("the whole list", () => {
  it("asks for nothing until the bar is used", () => {
    answer(() => page([]));
    renderBar({ route: "/statistics/incidents" });

    expect(bar(BAR.incidents)).toBeInTheDocument();
    expect(seen.filter((path) => path.includes("search-records"))).toEqual([]);
  });

  it("opens every record of the page, with the columns of its tables and no description", async () => {
    answer(() => page([row(1), row(2)]));
    renderBar({ route: "/statistics/incidents" });

    await userEvent.click(bar(BAR.incidents));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("כל הטיקטים")).toBeInTheDocument();
    await within(dialog).findByText("INC0000001");
    const headers = within(dialog)
      .getAllByRole("columnheader")
      .map((header) => header.textContent?.trim());
    expect(headers).toEqual([
      "מספר",
      "שם טיקט",
      "סטטוס",
      "צוות",
      "שירות",
      "פרויקט",
      "SLA",
      "נפתח בתאריך",
    ]);
    expect(headers.join(" ")).not.toContain("תיאור");
    expect(seen).toContain("/api/analytics/incidents/search-records?q=&offset=0&limit=10");
  });

  it("opens the first list on a page that has none of its own", async () => {
    answer(() => page([]));
    renderBar({ route: "/ai" });

    await userEvent.click(bar(BAR.all));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("כל הפעילויות")).toBeInTheDocument();
    expect(seen).toContain("/api/analytics/changes/search-records?q=&offset=0&limit=10");
  });

  it("follows the words typed, from the first page", async () => {
    answer((url) => page([row(1)], 1, url.searchParams.get("q") ?? ""));
    renderBar({ route: "/statistics/problems" });
    await userEvent.click(bar(BAR.problems));
    const box = await screen.findByRole("searchbox");

    await userEvent.type(box, "דיסק מלא");

    await waitFor(
      () =>
        expect(seen).toContain(
          `/api/analytics/problems/search-records?${new URLSearchParams({
            q: "דיסק מלא",
            offset: "0",
            limit: "10",
          })}`,
        ),
      { timeout: 3000 },
    );
  });

  it("is a list of requests without a title column", async () => {
    answer(() => page([row(1)]));
    renderBar({ route: "/statistics/requests" });

    await userEvent.click(bar(BAR.requests));

    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("INC0000001");
    expect(
      within(dialog)
        .getAllByRole("columnheader")
        .map((header) => header.textContent?.trim()),
    ).toEqual(["מספר", "סטטוס", "פרויקט", "שירות", "קלאסטר", "SLA", "נפתח בתאריך"]);
  });

  it("is a list of activities, whose stored status can be a negative number", async () => {
    answer(() => ({
      ...page([
        {
          ...row(1),
          number: "CHG0000001",
          state_key: null,
          state_label: "ממתין לביצוע",
          state_value: -3,
          planned_start: "2026-11-01T10:00:00Z",
          planned_end: "2026-11-02T06:00:00Z",
        },
      ]),
      date_kind: "planned_start",
    }));
    renderBar({ route: "/statistics/changes" });

    await userEvent.click(bar(BAR.changes));

    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("CHG0000001");
    expect(within(dialog).getByText("ממתין לביצוע")).toBeInTheDocument();
    expect(
      within(dialog)
        .getAllByRole("columnheader")
        .map((header) => header.textContent?.trim()),
    ).toEqual(["מספר", "שם הפעילות", "סטטוס", "צוות", "שירות", "תאריך התחלה", "תאריך סיום"]);
  });
});

describe("the tabs of the dialog", () => {
  const NAMES = ["פעילויות", "טיקטים", "בקשות", "תקלות"];

  it("are the four lists by name, with a mark, in the order of the Cloud Statistics menu", async () => {
    answer(() => page([row(1)]));
    renderBar({ route: "/statistics/requests" });

    await userEvent.click(bar(BAR.requests));

    const dialog = await screen.findByRole("dialog");
    const tabs = within(within(dialog).getByRole("tablist", { name: "סוג הרשומות" })).getAllByRole(
      "tab",
    );
    expect(tabs.map((tab) => tab.textContent?.trim())).toEqual(NAMES);
    expect(tabs.map((tab) => tab.getAttribute("aria-selected"))).toEqual([
      "false",
      "false",
      "true",
      "false",
    ]);
    for (const tab of tabs) expect(tab.querySelector("svg")).not.toBeNull();
  });

  it("switch the list, from its first page, and keep what was typed", async () => {
    answer((url) => page([row(1)], 1, url.searchParams.get("q") ?? ""));
    renderBar({ route: "/statistics/incidents" });
    await userEvent.click(bar(BAR.incidents));
    await userEvent.type(await screen.findByRole("searchbox"), "disk");
    await waitFor(() => expect(seen.some((path) => path.includes("q=disk"))).toBe(true), {
      timeout: 3000,
    });

    await userEvent.click(screen.getByRole("tab", { name: "תקלות" }));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("tab", { name: "תקלות" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(within(dialog).getByRole("searchbox")).toHaveValue("disk");
    await waitFor(
      () =>
        expect(seen).toContain(
          `/api/analytics/problems/search-records?${new URLSearchParams({
            q: "disk",
            offset: "0",
            limit: "10",
          })}`,
        ),
      { timeout: 3000 },
    );
  });

  it("show every list in one dialog of one size", async () => {
    answer(() => page([row(1)]));
    renderBar({ route: "/statistics/problems" });

    await userEvent.click(bar(BAR.problems));

    const dialog = await screen.findByRole("dialog");
    for (const name of NAMES) {
      await userEvent.click(within(dialog).getByRole("tab", { name }));
      expect(screen.getByRole("dialog").className).toBe(
        "modal-dialog ops-records ops-records--search",
      );
    }
  });
});

describe("the title of a page", () => {
  it.each([
    ["/statistics/changes", "פעילויות", "changes", "כל הפעילויות"],
    ["/statistics/incidents", "טיקטים", "incidents", "כל הטיקטים"],
    ["/statistics/requests", "בקשות", "requests", "כל הבקשות"],
    ["/statistics/problems", "תקלות", "problems", "כל התקלות"],
  ] as const)(
    "%s: a click on the word opens the search on that page's records",
    async (route, word, list, title) => {
      answer((url) => (url.pathname.includes("search-records") ? page([row(1)]) : {}));
      renderWithProviders(<App />, { route });
      const heading = await screen.findByRole("heading", { level: 1 });

      await userEvent.click(within(heading).getByRole("button", { name: word }));

      const dialog = await screen.findByRole("dialog");
      expect(within(dialog).getByText(title)).toBeInTheDocument();
      expect(within(dialog).getByRole("tab", { name: word, selected: true })).toBeInTheDocument();
      expect(seen).toContain(`/api/analytics/${list}/search-records?q=&offset=0&limit=10`);
    },
  );

  it("says which search it opens", async () => {
    answer(() => ({}));
    renderWithProviders(<App />, { route: "/statistics/incidents" });
    const heading = await screen.findByRole("heading", { level: 1 });

    expect(within(heading).getByRole("button", { name: "טיקטים" })).toHaveAttribute(
      "title",
      "חיפוש טיקטים בServiceNow",
    );
  });

  it("is plain text on a page that has no list of records", async () => {
    answer(() => ({}));
    renderWithProviders(<App />, { route: "/dci" });
    const heading = await screen.findByRole("heading", { level: 1 });

    expect(within(heading).queryByRole("button")).not.toBeInTheDocument();
  });
});
