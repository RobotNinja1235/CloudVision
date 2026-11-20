/**
 * Every record's details are a place of their own: the address names the record that is open.
 *
 * Opening a ticket, a request, a problem or an activity in its dialog writes its identity into the
 * address (`?problem=<sys_id>`), as an entry in the history; a link to that address opens the same
 * record over the same page; Back closes it and Forward opens it again; and a record reached from a
 * list or from another record has a way back to where it came from. The page behind the dialog is
 * whatever page the reader was on, with its filters.
 */

import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import {
  kindsLeftToShell,
  kindsOwnedBy,
  parseRecordParams,
  RECORD_KINDS,
} from "@/features/dashboards/recordParams";

import {
  NATURE,
  PROBLEM_BOARD,
  REQUEST_BOARD,
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  duration,
  falseUrgent,
  manyRecords,
  resource,
  statusRecords,
  stubApi,
  team,
} from "./dashboardKit";
import { createTestQueryClient } from "./testUtils";

afterEach(() => {
  vi.unstubAllGlobals();
});

let go: NavigateFunction;

function Probe() {
  const location = useLocation();
  go = useNavigate();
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

const address = () => screen.getByTestId("address").textContent ?? "";
const search = () => new URLSearchParams(address().split("?")[1] ?? "");

function problem(sysId: string, overrides: Record<string, unknown> = {}) {
  return {
    ...team("Network"),
    kind: "problem",
    sys_id: sysId,
    number: `PRB-${sysId}`,
    short_description: `תקלה ${sysId}`,
    description: "תיאור התקלה",
    status_key: "investigating",
    status_label: "בתחקור",
    status_value: "101",
    service: "DNS",
    opened_at: "2026-10-04T10:13:39Z",
    resolved_at: null,
    nature_label: "כשל תשתית",
    similar: null,
    ...overrides,
  };
}

function ticket(sysId: string) {
  return {
    ...team("Network"),
    kind: "incident",
    sys_id: sysId,
    number: "INC0010186",
    short_description: "שגיאות גישה לשירות API Gateway",
    description: "הטקסט המלא של הטיקט",
    status_key: "in_progress",
    status_label: "בטיפול",
    status_value: "in_progress",
    impact: "high",
    impact_label: "High",
    service: "PostgreSQL",
    project: "Atlas",
    opened_at: "2026-10-04T10:13:39Z",
  };
}

function request(sysId: string) {
  return {
    ...team("Network"),
    kind: "request",
    sys_id: sysId,
    number: "RITM0010081",
    short_description: "בקשה",
    description: null,
    status_key: "closed",
    status_label: "נסגרה",
    status_value: "3",
    impact: "normal",
    impact_label: "Normal",
    opened_at: "2026-10-04T10:13:39Z",
  };
}

const TEAMS_ONE = [{ ...team("Network"), average_seconds: 6 * 3600, count: 2 }];

function problemRoutes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/problems/teams": TEAM_OPTIONS,
    "/analytics/problems/board": PROBLEM_BOARD,
    "/analytics/problems/resolution-duration": duration({ teams: TEAMS_ONE }),
    "/analytics/problems/investigation-duration": duration({ teams: TEAMS_ONE }),
    "/analytics/problems/nature": NATURE,
    ...overrides,
  };
}

function ticketRoutes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/false-urgent": falseUrgent(),
    "/analytics/incidents/first-response": duration({ teams: TEAMS_ONE }),
    "/analytics/incidents/handling-duration": duration({ teams: TEAMS_ONE }),
    ...overrides,
  };
}

const PROBLEMS = "/statistics/problems?range=last-month";

describe("the address helpers", () => {
  const q = (text: string) => new URLSearchParams(text);

  it("names the record by the kind of record, and its identity", () => {
    expect(parseRecordParams(q("problem=c10d71510deb000d0000000000000006"))).toEqual({
      kind: "problem",
      sysId: "c10d71510deb000d0000000000000006",
    });
    expect(parseRecordParams(q("range=last-month&incident=abc123"))).toEqual({
      kind: "incident",
      sysId: "abc123",
    });
    expect(parseRecordParams(q("request=r1"))?.kind).toBe("request");
    // The name the coordination page has always used.
    expect(parseRecordParams(q("activity=a1"))?.kind).toBe("activity");
  });

  it("says nothing for nothing, and for what cannot be an identity", () => {
    expect(parseRecordParams(q(""))).toBeNull();
    expect(parseRecordParams(q("range=last-month"))).toBeNull();
    expect(parseRecordParams(q("problem="))).toBeNull();
    expect(parseRecordParams(q("problem=%20%20"))).toBeNull();
    expect(parseRecordParams(q("problem=a%20b"))).toBeNull();
    expect(parseRecordParams(q(`problem=${"x".repeat(65)}`))).toBeNull();
  });

  it("opens one record at a time: when several are named, the first of the kinds' order", () => {
    expect(parseRecordParams(q("problem=p1&incident=i1"))).toEqual({
      kind: "incident",
      sysId: "i1",
    });
    expect(RECORD_KINDS).toEqual(["incident", "request", "problem", "activity"]);
  });

  it("gives every page the kind it is for, and the shell the rest", () => {
    expect(kindsOwnedBy("/statistics/incidents")).toEqual(["incident"]);
    expect(kindsOwnedBy("/statistics/requests")).toEqual(["request"]);
    expect(kindsOwnedBy("/statistics/problems")).toEqual(["problem"]);
    expect(kindsOwnedBy("/statistics/changes")).toEqual(["activity"]);
    expect(kindsOwnedBy("/coordination")).toEqual(["activity"]);
    expect(kindsOwnedBy("/ai")).toEqual([]);

    expect(kindsLeftToShell("/statistics/problems")).toEqual(["incident", "request", "activity"]);
    expect(kindsLeftToShell("/ai")).toEqual(RECORD_KINDS);
    // Every kind is drawn by exactly one of the page and the shell.
    for (const path of ["/statistics/problems", "/statistics/changes", "/dci", "/ai"]) {
      expect([...kindsOwnedBy(path), ...kindsLeftToShell(path)].sort()).toEqual(
        [...RECORD_KINDS].sort(),
      );
    }
  });
});

describe("a row of a page opens its record, and the address says which", () => {
  it("writes the problem into the address, keeps the range, and opens the dialog", async () => {
    const user = userEvent.setup();
    stubApi(problemRoutes({ "/analytics/problems/record/r1": problem("r1") }));
    mount(PROBLEMS);

    const card = within(await screen.findByRole("region", { name: "זמן ממוצע עד פתרון לפי צוות" }));
    const table = await card.findByRole("table", { name: /התקלות עם משך הטיפול הארוך ביותר/ });
    expect(search().has("problem")).toBe(false);

    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(search().get("problem")).toBe("r1");
    // A link to the problem is a link to the page it was opened over, with the filters it had.
    expect(search().get("range")).toBe("last-month");
  });

  it("writes the ticket's into the address under its own name", async () => {
    const user = userEvent.setup();
    stubApi(ticketRoutes({ "/analytics/incidents/record/r1": ticket("r1") }));
    mount("/statistics/incidents?range=last-month");

    const card = within(await screen.findByRole("region", { name: "זמן טיפול ממוצע לפי צוות" }));
    const table = await card.findByRole("table", { name: "טיקטים עם זמן הטיפול הארוך ביותר" });
    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));

    await screen.findByRole("dialog");
    expect(search().get("incident")).toBe("r1");
  });

  it("writes the request's into the address under its own name", async () => {
    const user = userEvent.setup();
    stubApi({
      "/ui-config": UI_CONFIG,
      "/analytics/requests/teams": TEAM_OPTIONS,
      "/analytics/requests/board": REQUEST_BOARD,
      "/analytics/requests/resources/block_storage": resource("block_storage", "TB"),
      "/analytics/requests/resources/object_storage": resource("object_storage", "TB"),
      "/analytics/requests/resources/memory": resource("memory", "GB"),
      "/analytics/requests/resources/cpu": resource("cpu", "GB"),
      "/analytics/requests/record/q1": request("q1"),
    });
    mount("/statistics/requests?range=last-month");

    const card = within(
      await screen.findByRole("region", { name: "הפרויקטים עם הביקוש Object Storage הגבוה ביותר" }),
    );
    const table = await card.findByRole("table", { name: /הבקשות הגדולות/ });
    await user.click(within(table).getAllByText("Data Lake")[0]!);

    await screen.findByRole("dialog");
    expect(search().get("request")).toBe("q1");
  });
});

describe("a link to a record opens it", () => {
  it("opens the problem the address names, over the page and its range, asking for that one record", async () => {
    const api = stubApi(problemRoutes({ "/analytics/problems/record/r9": problem("r9") }));
    mount(`${PROBLEMS}&problem=r9`);

    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByText("תיאור התקלה")).toBeInTheDocument();
    expect(api.to("/analytics/problems/record/r9")).toHaveLength(1);
    // The page is behind it, with the range the link carried.
    expect(search().get("range")).toBe("last-month");
    expect(await screen.findByRole("region", { name: "מצב התקלות" })).toBeInTheDocument();
  });

  it("opens even where the range cannot be resolved: the record does not depend on it", async () => {
    stubApi(problemRoutes({ "/analytics/problems/record/r9": problem("r9") }));
    mount("/statistics/problems?range=custom&from=2026-10-09&to=2026-10-01&problem=r9");

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("opens a problem found on another page, in the shell: a problem over the Tickets page", async () => {
    stubApi(
      ticketRoutes({
        "/analytics/problems/record/r9": problem("r9"),
        "/analytics/problems/teams": TEAM_OPTIONS,
      }),
    );
    mount("/statistics/incidents?range=last-month&problem=r9");

    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByText("תיאור התקלה")).toBeInTheDocument();
    // The Tickets page is still behind it.
    expect(await screen.findByRole("region", { name: "מצב הטיקטים" })).toBeInTheDocument();
  });

  it("opens a ticket over a page that has no records of its own: the AI page", async () => {
    stubApi({ "/ui-config": UI_CONFIG, "/analytics/incidents/record/r1": ticket("r1") });
    mount("/ai?incident=r1");

    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByText("הטקסט המלא של הטיקט")).toBeInTheDocument();
  });

  it("draws one dialog, not two, where the page and the shell could both draw it", async () => {
    stubApi(problemRoutes({ "/analytics/problems/record/r9": problem("r9") }));
    mount(`${PROBLEMS}&problem=r9`);

    await screen.findByRole("dialog");

    expect(screen.getAllByRole("dialog")).toHaveLength(1);
  });

  it("ignores an address that names no record, rather than draw an empty dialog", async () => {
    stubApi(problemRoutes());
    mount(`${PROBLEMS}&problem=a%20b`);

    await screen.findByRole("region", { name: "מצב התקלות" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("leaving the record", () => {
  it("is Back, when the page opened it: the reader is where they were, and Forward reopens it", async () => {
    const user = userEvent.setup();
    stubApi(problemRoutes({ "/analytics/problems/record/r1": problem("r1") }));
    mount(PROBLEMS);

    const card = within(await screen.findByRole("region", { name: "זמן ממוצע עד פתרון לפי צוות" }));
    const table = await card.findByRole("table", { name: /התקלות עם משך הטיפול הארוך ביותר/ });
    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));
    await screen.findByRole("dialog");
    expect(search().get("problem")).toBe("r1");

    await user.click(await screen.findByRole("button", { name: "סגירה" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(search().has("problem")).toBe(false);

    go(1);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(search().get("problem")).toBe("r1");
  });

  it("closes with Back from the browser, too: the address is the dialog", async () => {
    const user = userEvent.setup();
    stubApi(problemRoutes({ "/analytics/problems/record/r1": problem("r1") }));
    mount(PROBLEMS);

    const card = within(await screen.findByRole("region", { name: "זמן ממוצע עד פתרון לפי צוות" }));
    const table = await card.findByRole("table", { name: /התקלות עם משך הטיפול הארוך ביותר/ });
    await user.click(within(table).getByText("שגיאות גישה לשירות API Gateway"));
    await screen.findByRole("dialog");

    go(-1);

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("takes the record out of the address in place when it was reached by a link", async () => {
    const user = userEvent.setup();
    stubApi(problemRoutes({ "/analytics/problems/record/r9": problem("r9") }));
    mount(`${PROBLEMS}&problem=r9`);

    await user.click(await screen.findByRole("button", { name: "סגירה" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(search().has("problem")).toBe(false);
    // The range, and the page, are what the reader is left on.
    expect(search().get("range")).toBe("last-month");
    expect(address().startsWith("/statistics/problems")).toBe(true);
  });

  it("closes with Escape, as every dialog does", async () => {
    const user = userEvent.setup();
    stubApi(problemRoutes({ "/analytics/problems/record/r9": problem("r9") }));
    mount(`${PROBLEMS}&problem=r9`);
    await screen.findByRole("dialog");

    await user.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(search().has("problem")).toBe(false);
  });
});

describe("a record opened from a list", () => {
  function listRoutes() {
    return problemRoutes({
      "/analytics/problems/status-records": statusRecords({
        status_key: "investigating",
        status_label: "בתחקור",
        total: 2,
        records: manyRecords(2),
      }),
      "/analytics/problems/record/m1": problem("m1"),
    });
  }

  async function openList(user: ReturnType<typeof userEvent.setup>) {
    const rail = await screen.findByRole("region", { name: "מצב התקלות" });
    await user.click(await within(rail).findByRole("button", { name: /בתחקור: 7 רשומות/ }));
    return await screen.findByRole("dialog");
  }

  it("puts the record in the list's place, with the list's address behind it", async () => {
    const user = userEvent.setup();
    stubApi(listRoutes());
    mount(PROBLEMS);
    const list = await openList(user);
    expect(search().get("records")).toBe("investigating");

    await user.click(await within(list).findByText("רשומה 1"));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("תיאור התקלה")).toBeInTheDocument();
    expect(search().get("problem")).toBe("m1");
    expect(search().get("records")).toBe("investigating");
    // One dialog: the record has taken the list's place.
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
  });

  it("goes back to the list with its way back, and the list is as it was", async () => {
    const user = userEvent.setup();
    stubApi(listRoutes());
    mount(PROBLEMS);
    const list = await openList(user);
    await user.click(await within(list).findByText("רשומה 1"));
    const back = await screen.findByRole("button", { name: "חזרה לרשימה" });

    await user.click(back);

    expect(await screen.findByText("רשומה 2")).toBeInTheDocument();
    expect(search().has("problem")).toBe(false);
    expect(search().get("records")).toBe("investigating");
  });

  it("closes the list too when the dialog is closed with Escape", async () => {
    const user = userEvent.setup();
    stubApi(listRoutes());
    mount(PROBLEMS);
    const list = await openList(user);
    await user.click(await within(list).findByText("רשומה 1"));
    await screen.findByRole("button", { name: "חזרה לרשימה" });

    await user.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(search().has("problem")).toBe(false);
    expect(search().has("records")).toBe(false);
  });

  it("is a link too: the record and its list reopen from the address", async () => {
    stubApi(listRoutes());
    mount(`${PROBLEMS}&records=investigating&problem=m1`);

    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByText("תיאור התקלה")).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    // The way back is to the list, which is there to go back to.
    expect(await screen.findByRole("button", { name: "חזרה לרשימה" })).toBeInTheDocument();
  });
});

describe("a problem opened from another problem", () => {
  const precedent = {
    ...team("Network"),
    sys_id: "p2",
    number: "PRB-p2",
    short_description: "תקלה קודמת",
    started_at: "2026-10-01T08:00:00Z",
    status_key: "resolved",
    status_label: "נפתר",
  };

  it("is its own place in the history, and its way back is to the problem before it", async () => {
    const user = userEvent.setup();
    stubApi(
      problemRoutes({
        "/analytics/problems/record/p1": problem("p1", {
          similar: {
            state: "found",
            reason: null,
            window_start: "2026-08-04T00:00:00Z",
            window_end: "2026-10-04T00:00:00Z",
            total: 1,
            items: [precedent],
          },
        }),
        "/analytics/problems/record/p2": problem("p2", { short_description: "תקלה קודמת" }),
      }),
    );
    mount(`${PROBLEMS}&problem=p1`);

    await user.click(await screen.findByRole("button", { name: "תקלה קודמת" }));

    await waitFor(() => expect(search().get("problem")).toBe("p2"));
    const back = await screen.findByRole("button", { name: "חזרה לרשומה הקודמת" });
    expect(screen.getAllByRole("dialog")).toHaveLength(1);

    await user.click(back);

    await waitFor(() => expect(search().get("problem")).toBe("p1"));
    expect(await screen.findByRole("button", { name: "תקלה קודמת" })).toBeInTheDocument();
  });
});
