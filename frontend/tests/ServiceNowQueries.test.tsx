import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeSourcesButton, POPUP_TITLE } from "@/features/ai/KnowledgeSources";
import { QUERIES_TITLE } from "@/features/ai/ServiceNowQueries";
import { splitAddress, windowOfAddress } from "@/features/ai/queryAddress";
import type {
  KnowledgeSources,
  ServiceNowOutput,
  ServiceNowQueries,
  ServiceNowQuery,
  ServiceNowQueryRules,
} from "@/types/sessions";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The window of the last request sent to ServiceNow for each table.
 *
 * What it must get right is small and exact: the address on the screen is the address the backend
 * stored, character for character; opening it shows all of it and closing it hides nothing; copying
 * puts exactly that address on the clipboard, or says plainly that it could not; and opening the
 * window never sends anything to ServiceNow (it asks the backend, which reads its own records).
 */

const INCIDENT_URL =
  "https://dev285329.service-now.com/api/now/table/incident" +
  "?sysparm_query=sys_updated_on>=2026-10-28 01:05:09^sys_updated_on<=2026-10-28 02:06:11" +
  "^ORDERBYsys_updated_on^ORDERBYsys_id" +
  "&sysparm_fields=priority,urgency,impact,opened_at,caller_id.name,u_custom_variable_2" +
  "&sysparm_limit=2000&sysparm_display_value=all";

const PROBLEM_URL =
  "https://dev285329.service-now.com/api/now/table/problem" +
  "?sysparm_query=sys_updated_on>=2026-10-28 01:05:09^sys_updated_on<=2026-10-28 02:06:11" +
  "&sysparm_limit=2000";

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
    // A table that hangs on nothing is a family of its own, named for itself.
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

/** What the backend says of the waiting rule: a table waits for its parent. */
const RULES: ServiceNowQueryRules = { quiet_enabled: true };

/** A dependent of `parent`: the family is the parent's, one step deeper. */
function dependent(table: string, parent: string, link: string, family = parent): ServiceNowQuery {
  return query({
    table,
    url: null,
    purpose: "delta_scan",
    depends_on: parent,
    link,
    family,
    role: "dependent",
    depth: 1,
  });
}

function queries(overrides: Partial<ServiceNowQueries> = {}): ServiceNowQueries {
  return {
    generated_at: "2026-10-28T02:10:00+00:00",
    interval_minutes: 60,
    keeps_answers: true,
    next_round_at: "2026-10-28T03:06:11+00:00",
    query_literal_zone: "UTC",
    rules: RULES,
    tables: [query(), query({ table: "problem", url: PROBLEM_URL, result_rows: 3 })],
    ...overrides,
  };
}

function output(overrides: Partial<ServiceNowOutput> = {}): ServiceNowOutput {
  return {
    table: "incident",
    requested_at: "2026-10-28T02:06:11+00:00",
    result_rows: 0,
    output: '{"result":[]}',
    output_bytes: 13,
    omitted: 0,
    ...overrides,
  };
}

function sources(overrides: Partial<KnowledgeSources> = {}): KnowledgeSources {
  return {
    generated_at: "2026-10-28T02:10:00+00:00",
    whatsapp: { status: "ready", export_contains_through: null, imported_at: null },
    servicenow: { status: "ready", last_successful_sync_at: "2026-10-28T02:06:00+00:00" },
    grafana_dci: { status: "not_connected", last_successful_sync_at: null },
    ...overrides,
  };
}

const CONFIG = {
  timezone: "Asia/Jerusalem",
  servicenow_base_url: "https://dev285329.service-now.com",
};

function serve(
  body: ServiceNowQueries | Error = queries(),
  popup: KnowledgeSources = sources(),
  outputs: Record<string, ServiceNowOutput | Error> = {},
): void {
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    if (url.includes("/ui-config")) return jsonResponse(CONFIG);
    const asked = /\/servicenow\/queries\/([^/]+)\/output$/.exec(url);
    if (asked) {
      const table = decodeURIComponent(asked[1] as string);
      const answer = outputs[table] ?? output({ table });
      if (answer instanceof Error) return jsonResponse({ detail: "no" }, 500);
      return jsonResponse(answer);
    }
    if (url.includes("/servicenow/queries")) {
      if (body instanceof Error) return jsonResponse({ detail: "no" }, 500);
      return jsonResponse(body);
    }
    return jsonResponse(popup);
  });
}

function asked(): string[] {
  return vi.mocked(fetch).mock.calls.map((call) => String(call[0]));
}

async function openPopup() {
  await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));
  return screen.findByRole("dialog", { name: POPUP_TITLE });
}

async function openQueries() {
  const popup = await openPopup();
  await userEvent.click(await within(popup).findByRole("button", { name: QUERIES_TITLE }));
  return screen.findByRole("dialog", { name: QUERIES_TITLE });
}

async function rowOf(dialog: HTMLElement, table: string): Promise<HTMLElement> {
  const name = await within(dialog).findByText(table, { selector: "code" });
  return name.closest("li") as HTMLElement;
}

function addressIn(row: HTMLElement): HTMLElement {
  return row.querySelector(".sn-query__url") as HTMLElement;
}

/** The group names: no request, built from the records of the three record tables. */
function groupNames(overrides: Partial<ServiceNowQuery> = {}): ServiceNowQuery {
  return query({
    table: "sys_user_group",
    url: null,
    requested_at: null,
    status_code: null,
    result_rows: null,
    purpose: null,
    context: null,
    has_output: false,
    family: "reference",
    role: "reference",
    cadence: "derived",
    derived_from: ["incident", "problem", "sc_req_item"],
    derived_at: "2026-10-28T02:08:00+00:00",
    ...overrides,
  });
}

/** The service catalogue: read once a week. */
function catalogue(overrides: Partial<ServiceNowQuery> = {}): ServiceNowQuery {
  return query({
    table: "cmdb_ci_service",
    url: PROBLEM_URL.replace("problem", "cmdb_ci_service"),
    requested_at: "2026-10-26T02:06:11+00:00",
    family: "reference",
    role: "reference",
    cadence: "periodic",
    every_hours: 168,
    ...overrides,
  });
}

describe("the ServiceNow queries window", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("the mark beside the link to the instance", () => {
    it("is on the ServiceNow card, and only there", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const popup = await openPopup();

      const card = (await within(popup).findByText("ServiceNow")).closest("li") as HTMLElement;
      expect(within(card).getByRole("button", { name: QUERIES_TITLE })).toBeInTheDocument();
      expect(
        within(card).getByRole("link", { name: "פתיחת ServiceNow בלשונית חדשה" }),
      ).toBeInTheDocument();

      const others = ["WhatsApp", "Grafana DCI Dashboard"].map(
        (name) => screen.getByText(name).closest("li") as HTMLElement,
      );
      for (const other of others) {
        expect(within(other).queryByRole("button", { name: QUERIES_TITLE })).toBeNull();
      }
    });

    it("is not offered where ServiceNow is not configured", async () => {
      serve(
        queries(),
        sources({ servicenow: { status: "not_configured", last_successful_sync_at: null } }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const popup = await openPopup();

      await within(popup).findByText("ServiceNow");

      expect(within(popup).queryByRole("button", { name: QUERIES_TITLE })).toBeNull();
    });

    it("asks for nothing until it is used", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      await openPopup();
      await screen.findByText("ServiceNow");

      expect(asked().some((url) => url.includes("/servicenow/queries"))).toBe(false);
    });
  });

  describe("the window", () => {
    it("is a modal dialog with the title, listing every table", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await openQueries();

      expect(dialog).toHaveAttribute("aria-modal", "true");
      expect(within(dialog).getByRole("heading", { name: QUERIES_TITLE })).toBeInTheDocument();
      expect(await rowOf(dialog, "incident")).toBeInTheDocument();
      expect(await rowOf(dialog, "problem")).toBeInTheDocument();
      expect(within(dialog).getByText("2 טבלאות")).toBeInTheDocument();
      expect(within(dialog).getByText("סבב כל שעה")).toBeInTheDocument();
    });

    it("sends nothing to ServiceNow: it asks the backend, which reads its own records", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      await openQueries();

      const urls = asked();
      expect(urls.some((url) => url.endsWith("/servicenow/queries"))).toBe(true);
      expect(urls.some((url) => url.includes("service-now.com"))).toBe(false);
    });

    it("shows the address exactly as the backend sent it", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "incident");

      // Every character, including the ones the wire form hides: >= <= ^ and the space of a date.
      expect(addressIn(row).textContent).toBe(INCIDENT_URL);
      expect(addressIn(row).textContent).toContain("sys_updated_on>=2026-10-28 01:05:09^");
    });

    it("says why each table is read, when, how it ended and what the answer held", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const incident = await rowOf(dialog, "incident");
      expect(within(incident).queryByText("פיד שעתי")).toBeNull();
      expect(within(incident).getByText("200")).toBeInTheDocument();
      expect(within(incident).getByRole("button", { name: /^output ריק/ })).toHaveAttribute(
        "title",
        expect.stringContaining('{"result": []}'),
      );

      const problem = await rowOf(dialog, "problem");
      expect(
        within(problem).getByRole("button", { name: /^output · 3 רשומות/ }),
      ).toBeInTheDocument();
      expect(within(problem).queryByRole("button", { name: /^output ריק/ })).toBeNull();
    });

    it("tells a failure from a quiet window", async () => {
      serve(
        queries({
          tables: [
            query({ table: "incident", status_code: 503, result_rows: null }),
            query({
              table: "problem",
              url: PROBLEM_URL,
              status_code: null,
              error: "ConnectError",
              result_rows: null,
            }),
            query({ table: "sc_req_item", status_code: null, error: null, result_rows: null }),
            query({ table: "change_request", result_rows: 1 }),
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      expect(within(await rowOf(dialog, "incident")).getByText("503")).toHaveClass(
        "sn-query__chip--bad",
      );
      expect(within(await rowOf(dialog, "problem")).getByText("ConnectError")).toHaveClass(
        "sn-query__chip--bad",
      );
      expect(within(await rowOf(dialog, "sc_req_item")).getByText("ללא תשובה")).toBeInTheDocument();
      expect(
        within(await rowOf(dialog, "change_request")).getByText("output · רשומה אחת"),
      ).toBeInTheDocument();
    });

    it("lists a table whose address is not stored yet, without buttons that would do nothing", async () => {
      serve(
        queries({
          tables: [
            query({
              table: "sys_user_group",
              url: null,
              requested_at: null,
              status_code: null,
              result_rows: null,
            }),
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "sys_user_group");

      expect(within(row).getByText(/טרם נשמרה בקשה לטבלה הזו/)).toBeInTheDocument();
      expect(within(row).queryByRole("button")).toBeNull();
    });

    it("says when the next round starts, so there is something to wait for", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      await rowOf(dialog, "incident");

      const clock = new Date("2026-10-28T03:06:11+00:00").toLocaleTimeString("he-IL", {
        hour: "2-digit",
        minute: "2-digit",
      });

      expect(within(dialog).getByText(/הסבב הבא ב-/)).toHaveTextContent(`הסבב הבא ב-${clock}`);
    });

    it("says nothing of a next round before a scheduler has run", async () => {
      serve(queries({ next_round_at: null }));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      await rowOf(dialog, "incident");

      expect(within(dialog).queryByText(/הסבב הבא ב-/)).toBeNull();
    });

    it("marks a request that a command sent by hand, and leaves the schedule's own unmarked", async () => {
      serve(
        queries({
          tables: [
            query({ table: "incident", context: "manual" }),
            query({ table: "problem", url: PROBLEM_URL, context: "scheduled" }),
            query({ table: "sc_req_item", context: "startup" }),
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const manual = within(await rowOf(dialog, "incident")).getByText("ידני");
      expect(manual).toHaveAttribute("title", expect.stringContaining("הסבב הבא יחליף אותה"));
      expect(within(await rowOf(dialog, "problem")).queryByText("ידני")).toBeNull();
      expect(
        within(await rowOf(dialog, "sc_req_item")).getByText("בעליית המערכת"),
      ).toBeInTheDocument();
    });

    it("shows what is known of a table asked before addresses were kept", async () => {
      serve(
        queries({
          tables: [
            query({
              table: "sys_journal_field",
              url: null,
              status_code: 200,
              result_rows: null,
              purpose: "feed_sync",
            }),
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "sys_journal_field");

      expect(within(row).getByText("200")).toBeInTheDocument();
      expect(within(row).getByText(/הבקשה האחרונה יצאה לפני שהכתובות נשמרו/)).toBeInTheDocument();
      expect(within(row).queryByText(/טרם נשמרה בקשה/)).toBeNull();
      expect(within(row).queryByRole("button")).toBeNull();
    });

    it("says so when no request has been stored at all", async () => {
      serve(queries({ tables: [] }));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      expect(await within(dialog).findByText(/עדיין לא נשמרה אף בקשה/)).toBeInTheDocument();
    });

    it("says so when the list cannot be loaded, and offers another try", async () => {
      serve(new Error("down"));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      expect(await within(dialog).findByRole("alert")).toHaveTextContent("לא ניתן לטעון");
      expect(within(dialog).getByRole("button", { name: "ניסיון נוסף" })).toBeInTheDocument();
    });

    it("looks again when asked to", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      await rowOf(dialog, "incident");
      const before = asked().filter((url) => url.endsWith("/servicenow/queries")).length;

      await userEvent.click(within(dialog).getByRole("button", { name: "רענון" }));

      await waitFor(() =>
        expect(asked().filter((url) => url.endsWith("/servicenow/queries")).length).toBe(
          before + 1,
        ),
      );
    });
  });

  describe("which table depends on which (2026-11-07)", () => {
    function family() {
      return queries({
        tables: [
          query({ table: "change_request", family: "change_request", role: "parent" }),
          dependent("u_risk_management", "change_request", "related_rows"),
          dependent("sys_attachment", "change_request", "files"),
          query({ table: "incident", family: "incident", role: "parent" }),
          dependent("sys_journal_field", "incident", "journal"),
          query({ table: "problem", family: "problem", role: "independent" }),
          catalogue(),
        ],
      });
    }

    it("draws a family at a time, under a heading that names it", async () => {
      serve(family());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      await rowOf(dialog, "change_request");

      const families = Array.from(dialog.querySelectorAll<HTMLElement>("li.sn-family"));

      expect(families.map((item) => item.dataset.family)).toEqual([
        "change_request",
        "incident",
        "problem",
        "reference",
      ]);
      const first = families[0] as HTMLElement;
      expect(within(first).getByText("פעילויות")).toBeInTheDocument();
      expect(within(first).getByText("3 טבלאות")).toBeInTheDocument();
      // The parent first, then what hangs on it, in the order the backend sent.
      expect(
        Array.from(first.querySelectorAll<HTMLElement>("li.sn-query")).map(
          (row) => row.querySelector("code.sn-query__table")?.textContent,
        ),
      ).toEqual(["change_request", "u_risk_management", "sys_attachment"]);
    });

    it("gives every family its own colour and the same colour to all of its tables", async () => {
      serve(family());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      await rowOf(dialog, "change_request");

      const hues = Array.from(dialog.querySelectorAll<HTMLElement>("li.sn-family")).map((item) =>
        Array.from(item.classList).find((name) => /^sn-family--\d$/.test(name)),
      );

      expect(new Set(hues).size).toBe(4);
      expect(hues).toEqual(["sn-family--1", "sn-family--2", "sn-family--3", "sn-family--5"]);
    });

    it("says on a dependent's row what it depends on, and on the parent's that others do", async () => {
      serve(family());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const related = await rowOf(dialog, "u_risk_management");
      expect(related).toHaveAttribute("data-depth", "1");
      expect(related).toHaveAttribute("data-role", "dependent");
      const mark = within(related).getByText(/^תלוי ב/);
      expect(mark.textContent).toBe("תלוי בטבלת change_request");
      expect(mark).toHaveAttribute("title", expect.stringContaining("טבלת פירוט של הפעילות"));

      const files = await rowOf(dialog, "sys_attachment");
      expect(within(files).getByText(/^תלוי ב/)).toHaveAttribute(
        "title",
        expect.stringContaining("רשימת הקבצים"),
      );

      const parent = await rowOf(dialog, "change_request");
      expect(parent).toHaveAttribute("data-role", "parent");
      expect(within(parent).getByText("טבלת אב")).toBeInTheDocument();
      expect(within(parent).queryByText(/^תלוי ב/)).toBeNull();
      // No tick in a row any more: the sentence under the address says what the round did.
      expect(within(related).queryByRole("checkbox")).toBeNull();
    });

    it("keeps a table that hangs on nothing apart, and the catalogue under a family of its own", async () => {
      serve(family());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const alone = await rowOf(dialog, "problem");
      expect(within(alone).queryByText(/^תלוי ב/)).toBeNull();
      expect(within(alone).queryByText("טבלת אב")).toBeNull();

      const reference = (await rowOf(dialog, "cmdb_ci_service")).closest("li.sn-family");
      expect(within(reference as HTMLElement).getByText("קטלוג השירותים")).toBeInTheDocument();
    });

    it("says what the last round decided about a read, and why", async () => {
      serve(
        queries({
          tables: [
            query({ table: "change_request", family: "change_request", role: "parent" }),
            {
              ...dependent("u_roll_back", "change_request", "related_rows"),
              decision: "skipped",
              decision_reason: "quiet",
            },
            {
              ...dependent("u_perform_change", "change_request", "related_rows"),
              decision: "sent",
              decision_reason: "parent_moved",
            },
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const skipped = await rowOf(dialog, "u_roll_back");
      const chip = within(skipped).getByText(
        (_text, node) =>
          node?.classList.contains("sn-query__round") === true &&
          node.textContent === "לא נשלפה בסבב האחרון כי הoutput של טבלת change_request ריק.",
      );
      expect(chip.className).not.toContain("sn-query__round--pulled"); // grey
      // Resting the pointer on it says when the table was really pulled.
      expect(chip).toHaveAttribute(
        "title",
        expect.stringMatching(/^נמשכה לאחרונה \d\d\.\d\d\.\d{4}/),
      );
      // The table's name in the sentence is drawn on its own, left to right.
      expect(chip.querySelector("bdi")?.textContent).toBe("change_request");

      const sent = await rowOf(dialog, "u_perform_change");
      const sentChip = within(sent).getByText(
        (_text, node) =>
          node?.classList.contains("sn-query__round") === true &&
          node.textContent === "נשלפה בסבב האחרון כי הoutput של טבלת change_request לא ריק.",
      );
      expect(sentChip.className).toContain("sn-query__round--pulled"); // the family's own colour
      expect(sentChip).toHaveAttribute("title", expect.stringContaining("נמשכה לאחרונה"));
      expect(within(sent).queryByText(/^לא נשלפה/)).toBeNull();
      // The status and the answer's chip are one joined control on the line of the sentence, not up
      // in the head; the time the request took stands beside it, with its clock.
      const answer = within(sent).getByText(/^output/);
      const segment = answer.closest(".sn-query__segment") as HTMLElement;
      expect(segment.closest(".sn-query__foot")).not.toBeNull();
      expect(segment.closest(".sn-query__head")).toBeNull();
      expect(within(segment).getByText("200")).toBeInTheDocument();
      expect(sent.querySelector(".sn-query__duration")?.textContent).toBe("0.4 שניות");
      // The head says when it was pulled, in plain words.
      expect(sent.querySelector(".sn-query__head time")?.textContent).toMatch(/^נשלפה לאחרונה /);
    });

    describe("a child no cycle writes a decision for (the journal, the SLA reads)", () => {
      const sentence = (row: HTMLElement) =>
        (row.querySelector(".sn-query__round")?.textContent ?? "").replace(/[\u2066\u2069]/g, "");

      function incidentFamily(...children: ServiceNowQuery[]) {
        return queries({
          tables: [query({ table: "incident", family: "incident", role: "parent" }), ...children],
        });
      }

      it("says it was pulled because its parent's output was not empty, when it was pulled in the last round", async () => {
        serve(incidentFamily(dependent("sys_journal_field", "incident", "journal")));
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        const row = await rowOf(dialog, "sys_journal_field");

        expect(sentence(row)).toBe("נשלפה בסבב האחרון כי הoutput של טבלת incident לא ריק.");
        expect(row.querySelector(".sn-query__round--pulled")).not.toBeNull();
      });

      it("says the company's first-answer SLA read waits for its tickets like the journal (2026-11-19)", async () => {
        const old = "2026-10-27T20:06:11+00:00"; // a day before the list was produced
        serve(
          incidentFamily({
            ...dependent("task_sla", "incident", "sla_answers"),
            requested_at: old,
          }),
        );
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        expect(sentence(await rowOf(dialog, "task_sla"))).toBe(
          "לא נשלפה בסבב האחרון כי הoutput של טבלת incident ריק.",
        );
      });

      it("says the first-answer SLA read was pulled because a ticket moved, and the staged SLA read is still every round", async () => {
        serve(
          incidentFamily(
            dependent("task_sla", "incident", "sla_answers"),
            dependent("contract_sla", "task_sla", "sla_definitions"),
          ),
        );
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        expect(sentence(await rowOf(dialog, "task_sla"))).toBe(
          "נשלפה בסבב האחרון כי הoutput של טבלת incident לא ריק.",
        );
        // The staged feed's definitions table is asked every round, whatever its parent said.
        expect(sentence(await rowOf(dialog, "contract_sla"))).toBe(
          "נשלפה בסבב האחרון: קריאת ה-SLA נשלפת בכל סבב, גם כשהoutput של טבלת task_sla ריק.",
        );
      });

      it("says it was not pulled because its parent's output was empty, when it was not", async () => {
        const old = "2026-10-27T20:06:11+00:00"; // a day before the list was produced
        serve(
          incidentFamily({
            ...dependent("sys_journal_field", "incident", "journal"),
            requested_at: old,
          }),
        );
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        const row = await rowOf(dialog, "sys_journal_field");

        expect(sentence(row)).toBe("לא נשלפה בסבב האחרון כי הoutput של טבלת incident ריק.");
        expect(row.querySelector(".sn-query__round--pulled")).toBeNull();
      });

      it("judges by the start of the last round, not by how old the request is", async () => {
        // The round began at 19:06; the journal was last asked at 18:08, 72 minutes before the list
        // was produced - young enough to look recent, but it was not asked in the last round.
        serve(
          queries({
            generated_at: "2026-11-09T19:20:00+00:00",
            next_round_at: "2026-11-09T20:06:11+00:00",
            tables: [
              query({ table: "incident", family: "incident", role: "parent" }),
              {
                ...dependent("sys_journal_field", "incident", "journal"),
                requested_at: "2026-11-09T18:08:41+00:00",
              },
            ],
          }),
        );
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        expect(sentence(await rowOf(dialog, "sys_journal_field"))).toBe(
          "לא נשלפה בסבב האחרון כי הoutput של טבלת incident ריק.",
        );
      });

      it("does not blame the parent for a request that failed", async () => {
        serve(
          incidentFamily({
            ...dependent("sys_journal_field", "incident", "journal"),
            status_code: 503,
          }),
        );
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        expect(sentence(await rowOf(dialog, "sys_journal_field"))).toBe("הבקשה בסבב האחרון נכשלה.");
      });

      it("says an SLA read is asked every round, whatever its parent's output", async () => {
        serve(incidentFamily(dependent("task_sla", "incident", "sla")));
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        expect(sentence(await rowOf(dialog, "task_sla"))).toBe(
          "נשלפה בסבב האחרון: קריאת ה-SLA נשלפת בכל סבב, גם כשהoutput של טבלת incident ריק.",
        );
      });
    });

    it("puts the mark of the table at the far end of the head, to the right of when it was last pulled", async () => {
      serve(family());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      for (const [table, mark] of [
        ["change_request", "טבלת אב"],
        ["u_risk_management", "תלוי בטבלת change_request"],
      ] as const) {
        const head = (await rowOf(dialog, table)).querySelector(".sn-query__head") as HTMLElement;
        const tail = head.querySelector(".sn-query__tail") as HTMLElement;
        const [first, second] = Array.from(tail.children) as HTMLElement[];

        // The first child is the one on the right on this page: the mark, then the time.
        expect(first?.textContent?.replace(/[\u2066\u2069]/g, "")).toBe(mark);
        expect(second?.querySelector("time")?.textContent).toMatch(/^נשלפה לאחרונה /);
        expect(head.querySelector("code.sn-query__table")?.nextElementSibling).toBe(tail);
      }
    });

    describe("two kinds of request: every round, and weekly (2026-11-09)", () => {
      function sections(dialog: HTMLElement) {
        return {
          hourly: dialog.querySelector('section[data-cadence="hourly"]') as HTMLElement,
          weekly: dialog.querySelector('section[data-cadence="weekly"]') as HTMLElement,
        };
      }

      it("puts the tables read in every round under one heading and the weekly ones under another", async () => {
        serve(
          queries({
            tables: [
              query({ table: "change_request", family: "change_request", role: "parent" }),
              dependent("u_risk_management", "change_request", "related_rows"),
              catalogue({ table: "kb_category" }),
            ],
          }),
        );
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();
        await rowOf(dialog, "kb_category");

        const { hourly, weekly } = sections(dialog);

        expect(within(hourly).getByRole("heading", { name: /בקשות כל שעה/ })).toBeInTheDocument();
        expect(within(weekly).getByRole("heading", { name: /בקשות שבועיות/ })).toBeInTheDocument();
        const tablesOf = (section: HTMLElement) =>
          Array.from(section.querySelectorAll("code.sn-query__table")).map((el) => el.textContent);
        expect(tablesOf(hourly)).toEqual(["change_request", "u_risk_management"]);
        expect(tablesOf(weekly)).toEqual(["kb_category"]);
        expect(within(hourly).getByText("2")).toBeInTheDocument();
        expect(within(weekly).getByText("1")).toBeInTheDocument();
      });

      it("says so under the weekly heading when no weekly request has been stored yet", async () => {
        serve(queries());
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();
        await rowOf(dialog, "incident");

        const { weekly } = sections(dialog);

        expect(within(weekly).getByText(/עדיין לא נשמרה בקשה שבועית/)).toBeInTheDocument();
        expect(weekly.querySelector("li.sn-query")).toBeNull();
      });
    });

    it("says nothing about a read nobody decides about", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "incident");

      // A table nobody decides about still says what the last round did with it - and says it as
      // the others do, in one sentence on the line under its address.
      expect(row.querySelector(".sn-query__round")?.textContent).toBe("נשלפת בכל סבב של הסנכרון.");
    });

    it("says that the time of a request is not measured yet, when it is not", async () => {
      serve(queries({ tables: [query({ table: "incident", duration_ms: null })] }));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "incident");

      expect(row.querySelector(".sn-query__duration")?.textContent).toBe("טרם נמדד");
    });
  });

  describe("how each table is read (2026-11-07)", () => {
    function rows(...extra: ServiceNowQuery[]) {
      return queries({
        tables: [
          query({ table: "change_request", family: "change_request", role: "parent" }),
          dependent("u_risk_management", "change_request", "related_rows"),
          dependent("sys_journal_field", "incident", "journal"),
          ...extra,
        ],
      });
    }

    const MARK = "איך קוראים את החלון";

    /** The window, opened, with the mark that shows the explanation (not yet used). */
    async function opened(body: ServiceNowQueries) {
      serve(body);
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      await rowOf(dialog, "change_request");
      return dialog;
    }

    /** The explanation, shown by resting the pointer on its mark. */
    async function guideOf(body: ServiceNowQueries) {
      const dialog = await opened(body);
      await userEvent.hover(within(dialog).getByRole("button", { name: MARK }));
      return dialog.querySelector(".sn-guide") as HTMLElement;
    }

    function item(guide: HTMLElement, kind: string): HTMLElement | null {
      return guide.querySelector<HTMLElement>(`[data-kind="${kind}"]`);
    }

    it("draws no row for a table built from the records: there is no request to show", async () => {
      const dialog = await opened(rows(groupNames()));

      expect(within(dialog).queryByText("sys_user_group", { selector: "code" })).toBeNull();
      expect(dialog.querySelector(".sn-query--reference")).toBeNull();
      // The summary counts the tables that are asked for: the three of the fixture, not four.
      expect(within(dialog).getByText("3 טבלאות")).toBeInTheDocument();
    });

    it("calls the feed of the weekly catalogue weekly, and says when it is read next", async () => {
      serve(rows(catalogue()));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "cmdb_ci_service");

      expect(within(row).getByText("פיד שבועי")).toBeInTheDocument();
      expect(within(row).queryByText("פיד שעתי")).toBeNull();
      const line = row.querySelector(".sn-query__cadence") as HTMLElement;
      expect(line.textContent).toContain("נקראת פעם בשבוע");
      expect(line.textContent).toContain("הסבבים שבין לבין מדלגים עליה");
      // Last read on 26 October at 02:06, a week later is 2 November: after the list's own moment.
      expect(line.textContent).toContain("הקריאה הבאה בערך ב-02.11");
      // It is still a request, so its address is there to copy.
      expect(row.querySelector(".sn-query__url")).not.toBeNull();
    });

    it.each([
      [
        "failed",
        { status_code: 503, result_rows: null },
        "הקריאה האחרונה נכשלה - תנוסה שוב בסבב הבא.",
      ],
      [
        "never read",
        { requested_at: null, status_code: null, result_rows: null, url: null },
        "טרם נקראה - תיקרא בסבב הבא.",
      ],
      ["due already", { requested_at: "2026-10-01T02:06:11+00:00" }, "הגיע זמנה - תיקרא בסבב הבא."],
    ])("says the next round reads a catalogue whose last read %s", async (_why, change, said) => {
      serve(rows(catalogue(change)));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const line = (await rowOf(dialog, "cmdb_ci_service")).querySelector(".sn-query__cadence");

      expect(line?.textContent).toContain(said);
      expect(line?.textContent).not.toContain("הקריאה הבאה בערך");
    });

    it("says nothing of a rhythm on a table read in every round", async () => {
      serve(rows());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "change_request");

      expect(row.querySelector(".sn-query__cadence")).toBeNull();
      expect(within(row).queryByText("פיד שעתי")).toBeNull();
    });

    describe("the short explanation", () => {
      it("is not on the page: it opens from a mark, on hover and on focus, and a press keeps it", async () => {
        const dialog = await opened(rows(catalogue(), groupNames()));
        const mark = within(dialog).getByRole("button", { name: MARK });
        expect(dialog.querySelector(".sn-guide")).toBeNull();
        expect(mark).toHaveAttribute("aria-expanded", "false");

        await userEvent.hover(mark);
        expect(dialog.querySelector(".sn-guide")).not.toBeNull();
        expect(mark).toHaveAttribute("aria-expanded", "true");

        await userEvent.click(mark); // pinned: the pointer may now move
        await userEvent.unhover(mark);
        expect(dialog.querySelector(".sn-guide")).toBeNull();

        fireEvent.focus(mark); // focus reaches it from the keyboard too
        expect(dialog.querySelector(".sn-guide")).not.toBeNull();
        fireEvent.blur(mark);
        expect(dialog.querySelector(".sn-guide")).toBeNull();
      });

      it("has one line for each way a table is read, and names the tables of the rare ones", async () => {
        const guide = await guideOf(rows(catalogue(), groupNames()));

        expect(
          Array.from(guide.querySelectorAll("[data-kind]")).map((node) =>
            node.getAttribute("data-kind"),
          ),
        ).toEqual(["hourly", "waiting", "periodic", "derived"]);
        expect(item(guide, "hourly")?.textContent).toContain("כל שעה");
        expect(item(guide, "hourly")?.textContent).toContain("בקשה אחת לכל טבלה");
        expect(item(guide, "periodic")?.textContent).toContain("פעם בשבוע");
        expect(item(guide, "periodic")?.textContent).toContain("cmdb_ci_service");
        expect(item(guide, "derived")?.textContent).toContain("בלי בקשה");
        expect(item(guide, "derived")?.textContent).toContain("sys_user_group");
        expect(item(guide, "derived")?.textContent).toContain("incident · problem · sc_req_item");
      });

      it("says the owner's rule plainly: no output from the parent, no request - and nothing is lost", async () => {
        const guide = await guideOf(rows());

        const text = item(guide, "waiting")?.textContent ?? "";
        expect(text).toContain("לא נשלפת כשהפלט של האב ריק");
        expect(text).toContain("הבקשה הבאה לוקחת את כל הפער");
        expect(text).toContain("יימצא כשהאב ישתנה");
        // No longest age, no exception: none of the old numbers is in it.
        expect(text).not.toMatch(/שעתיים|24 שעות|6 שעות|ברציפות/);
      });

      it("leaves the waiting line out when waiting is switched off", async () => {
        const guide = await guideOf({ ...rows(), rules: { quiet_enabled: false } });

        expect(item(guide, "waiting")).toBeNull();
        expect(item(guide, "hourly")).not.toBeNull();
      });

      it("leaves a kind out that no table has", async () => {
        const guide = await guideOf(
          queries({
            tables: [
              query({ table: "change_request", family: "change_request", role: "parent" }),
              query({ table: "problem", family: "problem" }),
            ],
          }),
        );

        expect(item(guide, "waiting")).toBeNull();
        expect(item(guide, "periodic")).toBeNull();
        expect(item(guide, "derived")).toBeNull();
        expect(item(guide, "hourly")).not.toBeNull();
      });

      it("has no mark for an empty list", async () => {
        serve(queries({ tables: [] }));
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();

        await within(dialog).findByText(/עדיין לא נשמרה אף בקשה/);

        expect(within(dialog).queryByRole("button", { name: MARK })).toBeNull();
      });

      it("does not break when the backend sent no rules", async () => {
        const guide = await guideOf({ ...rows(), rules: null });

        expect(item(guide, "waiting")).toBeNull();
        expect(item(guide, "hourly")).not.toBeNull();
      });
    });
  });

  describe("what the requests are called", () => {
    it("calls every request of the pull the hourly feed, whatever it is for", async () => {
      serve(
        queries({
          tables: [
            query({ table: "incident", purpose: "delta_scan" }),
            query({ table: "sys_journal_field", purpose: "feed_sync" }),
            query({ table: "sys_attachment", purpose: "files_window_list" }),
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      for (const table of ["incident", "sys_journal_field", "sys_attachment"]) {
        const row = await rowOf(dialog, table);
        expect(within(row).queryByText(/פיד/)).toBeNull();
      }
      // The three reasons are not three labels any more.
      expect(within(dialog).queryByText("סנכרון שוטף")).toBeNull();
      expect(within(dialog).queryByText("רשימת קבצים")).toBeNull();
    });

    it("keeps the reason a request is made in the label's tooltip", async () => {
      serve(
        queries({
          tables: [
            query({ table: "incident", purpose: "delta_scan" }),
            query({ table: "sys_journal_field", purpose: "feed_sync" }),
            query({ table: "sys_attachment", purpose: "files_window_list" }),
          ],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const hint = async (table: string) =>
        (await rowOf(dialog, table)).querySelector("code.sn-query__table")?.getAttribute("title");

      expect(await hint("incident")).toContain("סנכרון שוטף");
      expect(await hint("sys_journal_field")).toContain("נתוני עזר");
      expect(await hint("sys_attachment")).toContain("רשימת הקבצים");
    });

    it("still says when a request was not the schedule's own, beside the one label", async () => {
      serve(queries({ tables: [query({ table: "incident", context: "manual" })] }));
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      const row = await rowOf(dialog, "incident");

      expect(within(row).queryByText(/פיד/)).toBeNull();
      expect(within(row).getByText("ידני")).toBeInTheDocument();
    });
  });

  describe("the output", () => {
    it("is offered on every row that has a request, and asks for nothing until it is used", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      const row = await rowOf(dialog, "incident");

      const button = within(row).getByRole("button", { name: /^output/ });

      expect(button).toHaveAttribute("aria-expanded", "false");
      expect(asked().some((url) => url.endsWith("/output"))).toBe(false);
    });

    it("shows the empty answer as what it is, indented", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

      const panel = await within(row).findByRole("region", { name: "הפלט של incident" });
      expect(asked().some((url) => url.endsWith("/servicenow/queries/incident/output"))).toBe(true);
      expect(within(panel).getByText("תשובה ריקה")).toBeInTheDocument();
      expect(panel.querySelector("pre")?.textContent).toBe('{\n  "result": []\n}');
    });

    it("opens and closes with the same chip, and says which it is", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");
      const button = within(row).getByRole("button", { name: /^output/ });

      await userEvent.click(button);
      await within(row).findByRole("region", { name: "הפלט של incident" });

      expect(button).toHaveAttribute("aria-expanded", "true");
      expect(button.getAttribute("aria-controls")).toBe(
        within(row).getByRole("region", { name: "הפלט של incident" }).id,
      );

      await userEvent.click(button);

      expect(within(row).queryByRole("region", { name: "הפלט של incident" })).toBeNull();
      expect(button).toHaveAttribute("aria-expanded", "false");
    });

    it("is the answer's own chip - it says output, has an arrow, and there is no other button for it", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      const chip = within(row).getByRole("button", { name: /^output ריק/ });

      expect(chip).toHaveClass("sn-query__chip", "sn-query__chip--quiet");
      expect(chip.querySelector(".sn-query__chip-arrow")).not.toBeNull();
      expect(within(row).queryByRole("button", { name: "הצג output" })).toBeNull();
      expect(within(row).queryByText("תשובה ריקה")).toBeNull();
      // The row's buttons: expand, copy, and the chip - and nothing else until it is opened.
      expect(within(row).getAllByRole("button")).toHaveLength(3);
    });

    it("opens from the chip of an answer with rows as well", async () => {
      serve(queries({ tables: [query({ table: "incident", result_rows: 6 })] }), undefined, {
        incident: output({ result_rows: 6, output: '{"result":[]}' }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      const chip = within(row).getByRole("button", { name: /^output · 6 רשומות/ });
      expect(chip).toHaveClass("sn-query__chip--rows");
      await userEvent.click(chip);

      expect(
        await within(row).findByRole("region", { name: "הפלט של incident" }),
      ).toBeInTheDocument();
    });

    it("has no chip to press when the request ended without an answer", async () => {
      serve(
        queries({
          tables: [query({ table: "incident", status_code: 503, result_rows: null })],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      expect(within(row).queryByRole("button", { name: /^output/ })).toBeNull();
    });

    it("shows what the records said, with each name marked", async () => {
      serve(undefined, undefined, {
        incident: output({
          result_rows: 2,
          output: '{"result":[{"number":"INC001","state":{"value":"2"}},{"number":"INC002"}]}',
          output_bytes: 2048,
        }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

      const panel = await within(row).findByRole("region", { name: "הפלט של incident" });
      expect(within(panel).getByText("2 רשומות")).toBeInTheDocument();
      expect(within(panel).getByText("2.0 KB")).toBeInTheDocument();
      const text = panel.querySelector("pre")?.textContent ?? "";
      expect(text).toContain('"number": "INC001"');
      expect(JSON.parse(text)).toEqual({
        result: [{ number: "INC001", state: { value: "2" } }, { number: "INC002" }],
      });
      expect(
        Array.from(panel.querySelectorAll(".sn-json__key")).map((key) => key.textContent),
      ).toContain('"number"');
    });

    it("says how much was left out when the answer did not fit", async () => {
      serve(undefined, undefined, {
        incident: output({
          result_rows: 10,
          omitted: 3,
          output: '{"result":[{"a":1}]}',
          output_bytes: 200_000,
        }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

      const panel = await within(row).findByRole("region", { name: "הפלט של incident" });
      expect(panel).toHaveTextContent("הפלט נחתך: מוצגות 7 הראשונות, 3 לא נשמרו");
    });

    describe("when there is none to show", () => {
      const none = { output: null, output_bytes: null, result_rows: null };

      it("says the request left before answers were kept, and promises nothing a restart is needed for", async () => {
        serve(undefined, undefined, { incident: output(none) });
        renderWithProviders(<KnowledgeSourcesButton />);
        const row = await rowOf(await openQueries(), "incident");

        await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

        const note = await within(row).findByText(/נשלחה לפני ששמירת הפלטים התחילה/);
        const clock = new Date("2026-10-28T03:06:11+00:00").toLocaleTimeString("he-IL", {
          hour: "2-digit",
          minute: "2-digit",
        });
        expect(note).toHaveTextContent(`הסבב הבא ב-${clock}, אם ה-scheduler הופעל מחדש`);
        expect(within(row).queryByRole("button", { name: /העתק output/ })).toBeNull();
      });

      it("does not say 'the next request will keep it' as if it did so by itself", async () => {
        serve(undefined, undefined, { incident: output(none) });
        renderWithProviders(<KnowledgeSourcesButton />);
        const row = await rowOf(await openQueries(), "incident");

        await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

        const note = await within(row).findByText(/נשלחה לפני ששמירת הפלטים התחילה/);
        expect(note).not.toHaveTextContent("יישמר מהבקשה הבאה");
        expect(note).toHaveTextContent("מבקשה שתישלח מהקוד העדכני");
      });

      it("says the keeping is switched off, and by what, when it is", async () => {
        serve(queries({ keeps_answers: false }), undefined, { incident: output(none) });
        renderWithProviders(<KnowledgeSourcesButton />);
        const row = await rowOf(await openQueries(), "incident");

        await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

        expect(await within(row).findByText(/שמירת הפלט כבויה/)).toHaveTextContent(
          "SERVICENOW_LAST_ANSWER_BYTES=0",
        );
      });
    });

    it("says so when it cannot be loaded, and offers another try", async () => {
      serve(undefined, undefined, { incident: new Error("down") });
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      await userEvent.click(within(row).getByRole("button", { name: /^output/ }));

      expect(await within(row).findByRole("alert")).toHaveTextContent("לא ניתן לטעון את הפלט");
      expect(within(row).getByRole("button", { name: "ניסיון נוסף" })).toBeInTheDocument();
    });

    it("keeps the other rows closed", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      const incident = await rowOf(dialog, "incident");
      const problem = await rowOf(dialog, "problem");

      await userEvent.click(within(incident).getByRole("button", { name: /^output/ }));
      await within(incident).findByRole("region", { name: "הפלט של incident" });

      expect(within(problem).queryByRole("region")).toBeNull();
      expect(asked().filter((url) => url.endsWith("/output"))).toHaveLength(1);
    });

    it("has no button on a row with no request to answer", async () => {
      serve(
        queries({
          tables: [query({ table: "task_sla", url: null, requested_at: null, status_code: null })],
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "task_sla");

      expect(within(row).queryByRole("button", { name: /output/ })).toBeNull();
    });

    describe("copying it", () => {
      const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
      const originalSecure = Object.getOwnPropertyDescriptor(window, "isSecureContext");

      afterEach(() => {
        if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
        else Reflect.deleteProperty(navigator, "clipboard");
        if (originalSecure) Object.defineProperty(window, "isSecureContext", originalSecure);
        else Reflect.deleteProperty(window, "isSecureContext");
      });

      it("puts the answer, as it is shown, on the clipboard", async () => {
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
        Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
        serve(undefined, undefined, {
          incident: output({ result_rows: 1, output: '{"result":[{"number":"INC001"}]}' }),
        });
        renderWithProviders(<KnowledgeSourcesButton />);
        const row = await rowOf(await openQueries(), "incident");
        await userEvent.click(within(row).getByRole("button", { name: /^output/ }));
        const panel = await within(row).findByRole("region", { name: "הפלט של incident" });

        await userEvent.click(within(panel).getByRole("button", { name: "העתק output" }));

        expect(writeText).toHaveBeenCalledExactlyOnceWith(
          '{\n  "result": [\n    {\n      "number": "INC001"\n    }\n  ]\n}',
        );
        expect(await within(panel).findByRole("button", { name: "הועתק" })).toBeInTheDocument();
      });
    });
  });

  describe("opening the whole address", () => {
    it("starts closed, opens with the button, and closes again - the text never changes", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      const row = await rowOf(dialog, "incident");
      const toggle = within(row).getByRole("button", { name: "הצגת כל הכתובת של incident" });

      expect(toggle).toHaveAttribute("aria-expanded", "false");
      expect(addressIn(row)).not.toHaveClass("sn-query__url--open");

      await userEvent.click(toggle);

      expect(toggle).toHaveAttribute("aria-expanded", "true");
      expect(toggle).toHaveAccessibleName("כיווץ הכתובת של incident");
      expect(addressIn(row)).toHaveClass("sn-query__url--open");
      expect(addressIn(row).textContent).toBe(INCIDENT_URL);

      await userEvent.click(toggle);

      expect(toggle).toHaveAttribute("aria-expanded", "false");
      expect(addressIn(row).textContent).toBe(INCIDENT_URL);
    });

    it("points the button at the address it opens", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      const toggle = within(row).getByRole("button", { name: /הצגת כל הכתובת/ });

      expect(toggle.getAttribute("aria-controls")).toBe(addressIn(row).id);
    });

    describe("the button that shows every address in full", () => {
      it("opens every address at once, and the same button closes them all", async () => {
        serve();
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();
        const incident = await rowOf(dialog, "incident");
        const problem = await rowOf(dialog, "problem");
        const all = within(dialog).getByRole("button", { name: "הצג את כל הURLים" });

        expect(all).toHaveAttribute("aria-pressed", "false");
        expect(addressIn(incident)).not.toHaveClass("sn-query__url--open");

        await userEvent.click(all);

        expect(all).toHaveAttribute("aria-pressed", "true");
        expect(all).toHaveAccessibleName("כווץ את כל ה-URLים");
        expect(addressIn(incident)).toHaveClass("sn-query__url--open");
        expect(addressIn(problem)).toHaveClass("sn-query__url--open");
        // Each row's own button says the same: it is open.
        expect(
          within(incident).getByRole("button", { name: "כיווץ הכתובת של incident" }),
        ).toHaveAttribute("aria-expanded", "true");
        // Nothing is added or removed from what is shown.
        expect(addressIn(incident).textContent).toBe(INCIDENT_URL);

        await userEvent.click(all);

        expect(addressIn(incident)).not.toHaveClass("sn-query__url--open");
        expect(addressIn(problem)).not.toHaveClass("sn-query__url--open");
      });

      it("leaves a row its own button: one can be closed while the rest stay open", async () => {
        serve();
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();
        const incident = await rowOf(dialog, "incident");
        const problem = await rowOf(dialog, "problem");
        await userEvent.click(within(dialog).getByRole("button", { name: "הצג את כל הURLים" }));

        await userEvent.click(
          within(incident).getByRole("button", { name: "כיווץ הכתובת של incident" }),
        );

        expect(addressIn(incident)).not.toHaveClass("sn-query__url--open");
        expect(addressIn(problem)).toHaveClass("sn-query__url--open");
      });

      it("takes along the rows touched by hand when it is pressed again", async () => {
        serve();
        renderWithProviders(<KnowledgeSourcesButton />);
        const dialog = await openQueries();
        const incident = await rowOf(dialog, "incident");
        await userEvent.click(
          within(incident).getByRole("button", { name: "הצגת כל הכתובת של incident" }),
        );
        const all = within(dialog).getByRole("button", { name: "הצג את כל הURLים" });

        await userEvent.click(all); // show all: it was open already
        await userEvent.click(all); // collapse all: the hand-opened one closes too

        expect(addressIn(incident)).not.toHaveClass("sn-query__url--open");
      });

      it("is not offered when there is nothing to show", async () => {
        serve(queries({ tables: [] }));
        renderWithProviders(<KnowledgeSourcesButton />);

        const dialog = await openQueries();
        await within(dialog).findByText(/עדיין לא נשמרה אף בקשה/);

        expect(within(dialog).queryByRole("button", { name: /כל הכתובות/ })).toBeNull();
      });
    });

    describe("reading a window back from an address", () => {
      it("reads plain text as UTC and a gs.dateGenerate in the literal zone", () => {
        const plain = windowOfAddress(
          "x?sysparm_query=sys_updated_on>=2026-11-06 15:01:09^sys_updated_on<=2026-11-06 16:06:11",
        );
        const zoned = windowOfAddress(
          "x?sysparm_query=sys_updated_on>=javascript:gs.dateGenerate('2026-11-06','17:01:09')" +
            "^sys_updated_on<=javascript:gs.dateGenerate('2026-11-06','18:06:11')",
          "Asia/Jerusalem",
        );

        expect(plain?.from.toISOString()).toBe("2026-11-06T15:01:09.000Z");
        expect(plain?.utc).toBe(true);
        expect(zoned?.from.toISOString()).toBe("2026-11-06T15:01:09.000Z");
        expect(zoned?.to.toISOString()).toBe("2026-11-06T16:06:11.000Z");
        expect(zoned?.utc).toBe(false);
      });

      it("follows summer time: the same wall clock is one hour earlier in UTC", () => {
        const summer = windowOfAddress(
          "x?sysparm_query=sys_updated_on>=javascript:gs.dateGenerate('2026-07-01','12:00:00')" +
            "^sys_updated_on<=javascript:gs.dateGenerate('2026-07-01','13:00:00')",
          "Asia/Jerusalem",
        );

        expect(summer?.from.toISOString()).toBe("2026-07-01T09:00:00.000Z");
      });

      it("is null for an address that names no window", () => {
        expect(windowOfAddress("x?sysparm_query=sys_idIN" + "a".repeat(32))).toBeNull();
      });

      it("takes the widest window of the dot-walked ones too", () => {
        const widest = windowOfAddress(
          "x?sysparm_query=sys_updated_on>=javascript:gs.dateGenerate('2026-11-06','17:00:00')" +
            "^sys_updated_on<=javascript:gs.dateGenerate('2026-11-06','18:00:00')" +
            "^sc_item_option.sys_updated_on>=javascript:gs.dateGenerate('2026-11-06','16:00:00')" +
            "^sc_item_option.sys_updated_on<=javascript:gs.dateGenerate('2026-11-06','18:00:00')",
          "Asia/Jerusalem",
        );

        expect(widest?.from.toISOString()).toBe("2026-11-06T14:00:00.000Z");
        expect(widest?.to.toISOString()).toBe("2026-11-06T16:00:00.000Z");
      });
    });

    it("sets each parameter on a line of its own, with its name marked", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      const lines = Array.from(row.querySelectorAll(".sn-query__line")).map(
        (line) => line.textContent,
      );

      expect(lines[0]).toBe("https://dev285329.service-now.com/api/now/table/incident");
      expect(lines.slice(1).map((line) => line?.slice(0, 16))).toEqual([
        "?sysparm_query=s",
        "&sysparm_fields=",
        "&sysparm_limit=2",
        "&sysparm_display",
      ]);
      expect(
        Array.from(row.querySelectorAll(".sn-query__param")).map((name) => name.textContent),
      ).toEqual(["sysparm_query", "sysparm_fields", "sysparm_limit", "sysparm_display_value"]);
    });
  });

  describe("copying the address", () => {
    const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    const originalSecure = Object.getOwnPropertyDescriptor(window, "isSecureContext");
    const originalExec = document.execCommand;

    afterEach(() => {
      if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
      else Reflect.deleteProperty(navigator, "clipboard");
      if (originalSecure) Object.defineProperty(window, "isSecureContext", originalSecure);
      else Reflect.deleteProperty(window, "isSecureContext");
      document.execCommand = originalExec;
    });

    function withClipboard(writeText: (text: string) => Promise<void>) {
      Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
      Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    }

    function withoutClipboard() {
      Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
      Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    }

    it("puts exactly that address on the clipboard and says so", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      withClipboard(writeText);
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      await userEvent.click(within(row).getByRole("button", { name: "העתקת הכתובת של incident" }));

      expect(writeText).toHaveBeenCalledExactlyOnceWith(INCIDENT_URL);
      expect(await within(row).findByText("הועתק")).toBeInTheDocument();
      expect(within(row).getByRole("status")).toHaveTextContent("הכתובת של incident הועתקה");
    });

    it("copies the address, not the way it is laid out", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      withClipboard(writeText);
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");
      await userEvent.click(within(row).getByRole("button", { name: /הצגת כל הכתובת/ }));

      await userEvent.click(within(row).getByRole("button", { name: "העתקת הכתובת של incident" }));

      expect(writeText).toHaveBeenCalledWith(INCIDENT_URL);
      expect(INCIDENT_URL).not.toContain("\n");
    });

    it("falls back to a selected text box where the clipboard API is not there", async () => {
      withoutClipboard();
      const exec = vi.fn(() => true);
      document.execCommand = exec;
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");
      const copy = within(row).getByRole("button", { name: "העתקת הכתובת של incident" });

      await userEvent.click(copy);

      expect(exec).toHaveBeenCalledWith("copy");
      expect(await within(row).findByText("הועתק")).toBeInTheDocument();
      // The box is gone, and focus is back on the button that was pressed.
      expect(document.querySelector("body > textarea")).toBeNull();
      expect(copy).toHaveFocus();
    });

    it("does not pretend: when nothing can copy, the whole address is open and selected", async () => {
      withoutClipboard();
      document.execCommand = vi.fn(() => false);
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const row = await rowOf(await openQueries(), "incident");

      await userEvent.click(within(row).getByRole("button", { name: "העתקת הכתובת של incident" }));

      expect(await within(row).findByText(/ההעתקה נחסמה/)).toBeInTheDocument();
      expect(within(row).queryByText("הועתק")).toBeNull();
      expect(addressIn(row)).toHaveClass("sn-query__url--open");
      expect(window.getSelection()?.toString()).toContain("sys_updated_on>=2026-10-28 01:05:09");
      expect(within(row).getByRole("status")).toHaveTextContent("Ctrl+C");
    });
  });

  describe("closing it", () => {
    it("closes with the button and leaves the popup where it was", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();

      await userEvent.click(within(dialog).getByRole("button", { name: "סגירה" }));

      expect(screen.queryByRole("dialog", { name: QUERIES_TITLE })).toBeNull();
      expect(screen.getByRole("dialog", { name: POPUP_TITLE })).toBeInTheDocument();
    });

    it("closes with Escape - the window only, not the popup under it", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      await openQueries();

      await userEvent.keyboard("{Escape}");

      expect(screen.queryByRole("dialog", { name: QUERIES_TITLE })).toBeNull();
      expect(screen.getByRole("dialog", { name: POPUP_TITLE })).toBeInTheDocument();
    });

    it("is not closed by a click inside it, which is outside the popup", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await openQueries();
      const row = await rowOf(dialog, "incident");

      await userEvent.click(within(row).getByRole("button", { name: /הצגת כל הכתובת/ }));
      await userEvent.click(within(dialog).getByRole("heading", { name: QUERIES_TITLE }));

      expect(screen.getByRole("dialog", { name: QUERIES_TITLE })).toBeInTheDocument();
      expect(screen.getByRole("dialog", { name: POPUP_TITLE })).toBeInTheDocument();
    });

    it("lets the popup close the way it did before, once the window is gone", async () => {
      serve();
      renderWithProviders(<KnowledgeSourcesButton />);
      await openQueries();
      await userEvent.keyboard("{Escape}");

      await userEvent.keyboard("{Escape}");

      await waitFor(() => expect(screen.queryByRole("dialog", { name: POPUP_TITLE })).toBeNull());
    });
  });
});

describe("the time of a request is written in the application's zone", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function shownFor(timezone: string): Promise<string> {
    serve();
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) =>
      String(input).includes("/ui-config")
        ? jsonResponse({ ...CONFIG, timezone })
        : base(input, init),
    );
    renderWithProviders(<KnowledgeSourcesButton />);
    const dialog = await openQueries();
    const row = await rowOf(dialog, "incident");
    return row.querySelector(".sn-query__when")?.textContent ?? "";
  }

  it("is Israel's clock when the application is in Israel, whatever the workstation is", async () => {
    // 02:06:11 UTC in late October is 04:06 in Israel (winter time since the 25th).
    expect(await shownFor("Asia/Jerusalem")).toContain("04:06");
  });

  it("follows the application's zone, not the reader's", async () => {
    expect(await shownFor("Asia/Tokyo")).toContain("11:06");
  });
});

describe("splitAddress", () => {
  it("puts the lines end to end back into the address", () => {
    expect(
      splitAddress(INCIDENT_URL)
        .map((line) => line.lead + (line.name ?? "") + line.rest)
        .join(""),
    ).toBe(INCIDENT_URL);
  });

  it("opens the first parameter with ? and the rest with &", () => {
    const leads = splitAddress("https://h/x?a=1&b=2&c").map((line) => line.lead);
    expect(leads).toEqual(["", "?", "&", "&"]);
  });

  it("keeps a parameter with no value as a name alone", () => {
    const [, , last] = splitAddress("https://h/x?a=1&flag");
    expect(last).toEqual({ lead: "&", name: "flag", rest: "" });
  });

  it("keeps an = inside a value in the value", () => {
    const [, first] = splitAddress("https://h/x?sysparm_query=a=b^c=d");
    expect(first).toEqual({ lead: "?", name: "sysparm_query", rest: "=a=b^c=d" });
  });

  it("is one line when there is no query", () => {
    expect(splitAddress("https://h/x")).toEqual([{ lead: "", name: null, rest: "https://h/x" }]);
  });
});
