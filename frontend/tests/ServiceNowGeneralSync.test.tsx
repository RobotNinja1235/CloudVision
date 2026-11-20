import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeSourcesButton, POPUP_TITLE } from "@/features/ai/KnowledgeSources";
import { QUERIES_TITLE } from "@/features/ai/ServiceNowQueries";
import type {
  DatabaseTables,
  GeneralSync,
  GeneralSyncTable,
  KnowledgeSources,
  ServiceNowOutput,
  ServiceNowQueries,
  ServiceNowQuery,
} from "@/types/sessions";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The window's three lists (2026-11-10): the hourly pull (as it was), the general sync - the system's
 * first sync, with its own request for each table - and the tables of the database with their row
 * counts. What must be right: each list shows its own things and only its own, the database list is
 * asked for only when it is opened, and nothing here ever asks ServiceNow.
 */

const INCIDENT_URL =
  "https://dev285329.service-now.com/api/now/table/incident" +
  "?sysparm_query=sys_updated_on>=2026-10-28 01:05:09^sys_updated_on<=2026-10-28 02:06:11" +
  "^ORDERBYsys_updated_on^ORDERBYsys_id&sysparm_limit=2000";

const GENERAL_URL =
  "https://dev285329.service-now.com/api/now/table/incident" +
  "?sysparm_query=sys_created_on>=2025-10-28 02:06:11^sys_created_on<=2026-10-28 02:06:11" +
  "^ORDERBYsys_created_on^ORDERBYsys_id&sysparm_limit=1000";

function query(overrides: Partial<ServiceNowQuery> = {}): ServiceNowQuery {
  return {
    table: "incident",
    url: INCIDENT_URL,
    requested_at: "2026-10-28T02:06:11+00:00",
    status_code: 200,
    result_rows: 0,
    purpose: "delta_scan",
    context: "scheduled",
    error: null,
    has_output: true,
    duration_ms: 420,
    depends_on: null,
    link: null,
    family: overrides.table ?? "incident",
    role: "independent",
    depth: 0,
    decision: null,
    decision_reason: null,
    cadence: "hourly",
    every_hours: null,
    derived_from: [],
    derived_at: null,
    ...overrides,
  };
}

function general(overrides: Partial<GeneralSyncTable> = {}): GeneralSyncTable {
  return {
    ...query({
      url: GENERAL_URL,
      purpose: "general_sync",
      context: "manual",
      result_rows: 1000,
      duration_ms: 1800,
      cadence: "general",
      ...(overrides as Partial<ServiceNowQuery>),
    }),
    status: "handed_over",
    expected_rows: 17000,
    requests: 17,
    rows_received: 17000,
    rows_written: 17000,
    rows_failed: 0,
    started_at: "2026-10-28T02:06:11+00:00",
    finished_at: "2026-10-28T02:30:00+00:00",
    handed_over_at: "2026-10-28T02:30:00+00:00",
    reason: null,
    failure: null,
    ...overrides,
  };
}

function pass(overrides: Partial<GeneralSync> = {}): GeneralSync {
  return {
    state: "succeeded",
    run_id: 7,
    months: 12,
    window_from: "2025-10-28T02:06:11+00:00",
    anchor_at: "2026-10-28T02:06:11+00:00",
    handover_at: "2026-10-28T02:06:09+00:00",
    started_at: "2026-10-28T02:06:11+00:00",
    finished_at: "2026-10-28T02:46:11+00:00",
    note: null,
    waiting: null,
    tables: [general()],
    ...overrides,
  };
}

function queries(overrides: Partial<ServiceNowQueries> = {}): ServiceNowQueries {
  return {
    generated_at: "2026-10-28T02:10:00+00:00",
    interval_minutes: 60,
    keeps_answers: true,
    next_round_at: "2026-10-28T03:06:11+00:00",
    query_literal_zone: "UTC",
    rules: { quiet_enabled: true },
    tables: [query(), query({ table: "problem", result_rows: 3 })],
    general: pass(),
    ...overrides,
  };
}

function database(overrides: Partial<DatabaseTables> = {}): DatabaseTables {
  return {
    generated_at: "2026-10-28T02:10:00+00:00",
    database: "cloudvision",
    total_tables: 4,
    total_rows: 215_412,
    tables: [
      { name: "alembic_version", rows: 1, approximate: false },
      { name: "incident", rows: 17_000, approximate: false },
      { name: "search_chunks", rows: 198_411, approximate: true },
      { name: "whatsapp_messages", rows: 0, approximate: false },
    ],
    ...overrides,
  };
}

function sources(): KnowledgeSources {
  return {
    generated_at: "2026-10-28T02:10:00+00:00",
    whatsapp: { status: "ready", export_contains_through: null, imported_at: null },
    servicenow: { status: "ready", last_successful_sync_at: "2026-10-28T02:06:00+00:00" },
    grafana_dci: { status: "not_connected", last_successful_sync_at: null },
  };
}

const CONFIG = {
  timezone: "Asia/Jerusalem",
  servicenow_base_url: "https://dev285329.service-now.com",
};

interface World {
  list?: ServiceNowQueries;
  tables?: DatabaseTables | Error;
  outputs?: Record<string, ServiceNowOutput>;
}

function serve(world: World = {}): void {
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    if (url.includes("/ui-config")) return jsonResponse(CONFIG);
    if (url.includes("/servicenow/database-tables")) {
      const found = world.tables ?? database();
      return found instanceof Error ? jsonResponse({ detail: "no" }, 500) : jsonResponse(found);
    }
    const asked = /\/servicenow\/queries\/([^/?]+)\/output(\?phase=(\w+))?$/.exec(url);
    if (asked) {
      const key = `${asked[3] ?? "hourly"}:${decodeURIComponent(asked[1] as string)}`;
      const found = world.outputs?.[key];
      return found
        ? jsonResponse(found)
        : jsonResponse({
            table: asked[1],
            requested_at: "2026-10-28T02:06:11+00:00",
            result_rows: 0,
            output: '{"result":[]}',
            output_bytes: 13,
            omitted: 0,
          });
    }
    if (url.includes("/servicenow/queries")) return jsonResponse(world.list ?? queries());
    return jsonResponse(sources());
  });
}

function asked(): string[] {
  return vi.mocked(fetch).mock.calls.map((call) => String(call[0]));
}

async function openQueries() {
  renderWithProviders(<KnowledgeSourcesButton />);
  await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));
  const popup = await screen.findByRole("dialog", { name: POPUP_TITLE });
  await userEvent.click(await within(popup).findByRole("button", { name: QUERIES_TITLE }));
  return screen.findByRole("dialog", { name: QUERIES_TITLE });
}

async function openTab(dialog: HTMLElement, name: string) {
  await userEvent.click(within(dialog).getByRole("tab", { name: new RegExp(name) }));
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  serve();
});

describe("the window's three lists", () => {
  it("has the hourly list, the general sync and the database, and opens on the hourly one", async () => {
    const dialog = await openQueries();

    const tabs = within(dialog).getAllByRole("tab");

    expect(tabs.map((tab) => tab.textContent?.replace(/\d+$/, ""))).toEqual([
      "סנכרון שעתי",
      "סנכרון כללי",
      "טבלאות מהDB",
    ]);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(tabs[1]).toHaveAttribute("aria-selected", "false");
    // The hourly pull is what it was: its tables, and nothing of the general sync.
    expect(await within(dialog).findByText("incident", { selector: "code" })).toBeInTheDocument();
    expect(within(dialog).queryByText(/הסנכרון הכללי הוא הסנכרון הראשון/)).toBeNull();
  });

  it("says how many tables each list has", async () => {
    const dialog = await openQueries();
    await within(dialog).findByText("incident", { selector: "code" });

    const [hourly, generalTab] = within(dialog).getAllByRole("tab");

    expect(within(hourly as HTMLElement).getByText("2")).toBeInTheDocument();
    expect(within(generalTab as HTMLElement).getByText("1")).toBeInTheDocument();
  });

  it("keeps the list that belongs to the chosen tab in a panel the tab names", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const panel = within(dialog).getByRole("tabpanel");

    expect(panel).toHaveAttribute(
      "aria-labelledby",
      within(dialog).getByRole("tab", { name: /סנכרון כללי/ }).id,
    );
  });

  it("moves between the tabs with the arrow keys, the page running right to left", async () => {
    const dialog = await openQueries();
    const first = within(dialog).getByRole("tab", { name: /סנכרון שעתי/ });
    first.focus();

    await userEvent.keyboard("{ArrowLeft}");

    const second = within(dialog).getByRole("tab", { name: /סנכרון כללי/ });
    expect(second).toHaveAttribute("aria-selected", "true");
    expect(second).toHaveFocus();

    await userEvent.keyboard("{ArrowRight}");

    expect(first).toHaveAttribute("aria-selected", "true");
  });
});

describe("the general sync", () => {
  it("says what the pass read, when it ended and where the hourly sync took over", async () => {
    const dialog = await openQueries();

    await openTab(dialog, "סנכרון כללי");

    const summary = await within(dialog).findByRole("region", { name: "הסנכרון הכללי" });
    expect(within(summary).getByText("הסתיים בהצלחה")).toBeInTheDocument();
    expect(summary).toHaveTextContent("12 החודשים האחרונים");
    expect(summary).toHaveTextContent("טווח");
    expect(summary).toHaveTextContent("הסתיים");
    expect(summary).toHaveTextContent("הסנכרון השעתי ממשיך מ");
    // The hand-over is the moment the pass read up to, and the window says why.
    expect(summary).toHaveTextContent("רגע הקריאה, ולא רגע הסיום");
    expect(summary).toHaveAttribute("data-state", "succeeded");
  });

  it("lists each table with the request the pass sent for it and how far it came", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const row = (await within(dialog).findByText("incident", { selector: "code" })).closest(
      "li",
    ) as HTMLElement;

    expect(row.querySelector(".sn-query__url")).toHaveTextContent("sys_created_on>=2025-10-28");
    expect(row.querySelector(".sn-query__url")).not.toHaveTextContent("sys_updated_on");
    expect(within(row).getByText("נמסרה לסנכרון השעתי")).toBeInTheDocument();
    expect(row).toHaveTextContent("נקראו 17,000 רשומות ב17 בקשות");
    // A request run by hand is not "replaced by the next round": no origin chip.
    expect(within(row).queryByText("ידני")).toBeNull();
  });

  it("does not show the general sync's tables in the hourly list", async () => {
    const dialog = await openQueries();
    await within(dialog).findByText("incident", { selector: "code" });

    expect(dialog.querySelectorAll(".sn-query")).toHaveLength(2); // the hourly pair
    expect(dialog.querySelector(".sn-query__url")).toHaveTextContent("sys_updated_on");
  });

  it("asks for the answer to the general request, not to the hourly one", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");
    const row = (await within(dialog).findByText("incident", { selector: "code" })).closest(
      "li",
    ) as HTMLElement;

    await userEvent.click(within(row).getByRole("button", { name: /output/ }));

    await waitFor(() =>
      expect(
        asked().some((url) => url.endsWith("/servicenow/queries/incident/output?phase=general")),
      ).toBe(true),
    );
    expect(asked().filter((url) => url.endsWith("/queries/incident/output"))).toEqual([]);
  });

  it("says a table failed, why, and that running it again goes on from where it stopped", async () => {
    serve({
      list: queries({
        general: pass({
          state: "partial",
          tables: [
            general({ table: "incident", family: "incident" }),
            general({
              table: "change_request",
              family: "change_request",
              status: "failed",
              url: null,
              status_code: null,
              result_rows: null,
              failure: "403 Forbidden",
              rows_received: 120,
              rows_written: 120,
              expected_rows: 500,
            }),
          ],
        }),
      }),
    });
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const failed = (
      await within(dialog).findByText("change_request", { selector: "code" })
    ).closest("li") as HTMLElement;

    expect(within(failed).getByText("נכשלה")).toBeInTheDocument();
    expect(failed).toHaveTextContent("403 Forbidden");
    expect(failed).toHaveTextContent("לא נשלחה בקשה לטבלה הזו בסנכרון הכללי");
    const summary = within(dialog).getByRole("region", { name: "הסנכרון הכללי" });
    expect(summary).toHaveTextContent("הסתיים חלקית");
    expect(summary).toHaveTextContent("python -m app.jobs.servicenow_general_sync --confirm");
  });

  it("says why a table was not read", async () => {
    serve({
      list: queries({
        general: pass({
          tables: [
            general({
              table: "sys_journal_field",
              family: "incident",
              role: "dependent",
              depends_on: "incident",
              link: "journal",
              depth: 1,
              status: "skipped",
              url: null,
              status_code: null,
              result_rows: null,
              reason: "no Urgent ticket of the window is owed a first response",
              rows_received: 0,
              rows_written: 0,
              expected_rows: null,
              requests: 0,
            }),
          ],
        }),
      }),
    });
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const row = (
      await within(dialog).findByText("sys_journal_field", { selector: "code" })
    ).closest("li") as HTMLElement;

    expect(within(row).getByText("לא נקראה")).toBeInTheDocument();
    expect(row).toHaveTextContent("no Urgent ticket of the window is owed a first response");
    expect(within(row).getByText(/תלוי בטבלת/)).toBeInTheDocument();
  });

  it("says what a table that has not begun is waiting for", async () => {
    serve({
      list: queries({
        general: pass({
          state: "partial",
          tables: [
            general({
              table: "sys_journal_field",
              family: "incident",
              role: "dependent",
              depends_on: "incident",
              link: "journal",
              depth: 1,
              status: "pending",
              url: null,
              status_code: null,
              result_rows: null,
              reason: "waits for incident",
              rows_received: 0,
              rows_written: 0,
              expected_rows: null,
              requests: 0,
            }),
          ],
        }),
      }),
    });
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const row = (
      await within(dialog).findByText("sys_journal_field", { selector: "code" })
    ).closest("li") as HTMLElement;

    expect(within(row).getByText("ממתינה לתורה")).toBeInTheDocument();
    expect(row).toHaveTextContent("waits for incident");
  });

  it("before any pass says so, how to run it, and that the hourly rounds wait", async () => {
    serve({
      list: queries({
        general: {
          state: "not_run",
          run_id: null,
          months: null,
          window_from: null,
          anchor_at: null,
          handover_at: null,
          started_at: null,
          finished_at: null,
          note: null,
          waiting: "general_sync_not_begun",
          tables: [],
        },
      }),
    });
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const summary = await within(dialog).findByRole("region", { name: "הסנכרון הכללי" });

    expect(within(summary).getByText("עוד לא הורץ")).toBeInTheDocument();
    expect(summary).toHaveTextContent("הסבבים השעתיים ממתינים");
    expect(
      within(summary).getByText("python -m app.jobs.servicenow_general_sync --confirm"),
    ).toBeInTheDocument();
    expect(dialog.querySelectorAll(".sn-query")).toHaveLength(0);
  });

  it("is told, by an older backend that sends no general sync, that it was not run", async () => {
    const older: ServiceNowQueries = { ...queries() };
    delete older.general;
    serve({ list: older });
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    expect(await within(dialog).findByText("עוד לא הורץ")).toBeInTheDocument();
  });

  it("says the hourly rounds wait while a pass is running", async () => {
    serve({
      list: queries({
        general: pass({ state: "running", finished_at: null, waiting: "general_sync_running" }),
      }),
    });
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");

    const summary = await within(dialog).findByRole("region", { name: "הסנכרון הכללי" });

    expect(within(summary).getByText("רץ עכשיו")).toBeInTheDocument();
    expect(summary).toHaveTextContent("הסבבים השעתיים ממתינים עד שהסנכרון הכללי יסתיים");
  });
});

describe("the tables of the database", () => {
  it("asks for the counts only when the list is opened", async () => {
    const dialog = await openQueries();
    await within(dialog).findByText("incident", { selector: "code" });

    expect(asked().some((url) => url.includes("/database-tables"))).toBe(false);

    await openTab(dialog, "טבלאות מהDB");

    await within(dialog).findByText("search_chunks");
    expect(asked().filter((url) => url.endsWith("/servicenow/database-tables"))).toHaveLength(1);
  });

  it("lists every table with how many rows it holds, and the totals", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "טבלאות מהDB");

    await within(dialog).findByText("search_chunks");

    const names = Array.from(dialog.querySelectorAll(".sn-dbtables__name")).map(
      (el) => el.textContent,
    );
    expect(names).toEqual(["alembic_version", "incident", "search_chunks", "whatsapp_messages"]);
    const counts = Array.from(dialog.querySelectorAll(".sn-dbtables__rows")).map(
      (el) => el.textContent,
    );
    expect(counts).toEqual(["1", "17,000", "~198,411", "0"]);
    expect(within(dialog).getByTestId("db-total")).toHaveTextContent("4 טבלאות · 215,412 רשומות");
  });

  it("marks an estimate as one, and a table that could not be counted as such", async () => {
    serve({
      tables: database({
        tables: [
          { name: "big_table", rows: 5_000_000, approximate: true },
          { name: "locked_table", rows: null, approximate: false },
        ],
        total_tables: 2,
        total_rows: 5_000_000,
      }),
    });
    const dialog = await openQueries();
    await openTab(dialog, "טבלאות מהDB");

    const big = (await within(dialog).findByText("big_table")).closest("li") as HTMLElement;
    const locked = within(dialog).getByText("locked_table").closest("li") as HTMLElement;

    expect(big.querySelector(".sn-dbtables__rows")).toHaveAttribute(
      "title",
      expect.stringContaining("הערכה"),
    );
    expect(locked).toHaveTextContent("לא נספרה");
  });

  it("is filtered by the name and ordered by the size on request", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "טבלאות מהDB");
    await within(dialog).findByText("search_chunks");

    await userEvent.click(within(dialog).getByRole("button", { name: "לפי כמות" }));
    const bySize = Array.from(dialog.querySelectorAll(".sn-dbtables__name")).map(
      (el) => el.textContent,
    );
    expect(bySize).toEqual(["search_chunks", "incident", "alembic_version", "whatsapp_messages"]);

    await userEvent.type(
      within(dialog).getByRole("searchbox", { name: "סינון לפי שם טבלה" }),
      "chunk",
    );

    expect(
      Array.from(dialog.querySelectorAll(".sn-dbtables__name")).map((el) => el.textContent),
    ).toEqual(["search_chunks"]);
    expect(within(dialog).getByText(/טבלה אחת מתאימות/)).toBeInTheDocument();
  });

  it("says when no table has that name", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "טבלאות מהDB");
    await within(dialog).findByText("search_chunks");

    await userEvent.type(
      within(dialog).getByRole("searchbox", { name: "סינון לפי שם טבלה" }),
      "zzz",
    );

    expect(within(dialog).getByText("אין טבלה בשם הזה.")).toBeInTheDocument();
  });

  it("says it could not load, and tries again", async () => {
    serve({ tables: new Error("down") });
    const dialog = await openQueries();
    await openTab(dialog, "טבלאות מהDB");

    expect(await within(dialog).findByText(/לא ניתן לטעון את רשימת הטבלאות/)).toBeInTheDocument();

    serve();
    await userEvent.click(within(dialog).getByRole("button", { name: "ניסיון נוסף" }));

    expect(await within(dialog).findByText("search_chunks")).toBeInTheDocument();
  });

  it("never asks ServiceNow for anything", async () => {
    const dialog = await openQueries();
    await openTab(dialog, "סנכרון כללי");
    await openTab(dialog, "טבלאות מהDB");
    await within(dialog).findByText("search_chunks");

    expect(asked().filter((url) => url.includes("service-now.com"))).toEqual([]);
  });
});
