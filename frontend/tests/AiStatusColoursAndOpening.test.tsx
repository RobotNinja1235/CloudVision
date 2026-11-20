/**
 * What the owner asked of the AI page's tables on 2026-10-27, second round:
 *
 * - **A status is the colour of its own page.** In every table, and in the chips under it: the
 *   Tickets, Requests and Problems pages' pill for the stage the state is drawn at, the Activities
 *   page's chip for an activity - never a colour chosen here.
 * - **A row opens its record**, in the dialog the Cloud Statistics page of that record opens.
 * - **The statuses under a table are chips**, each pressable: it lists the answer's records that have
 *   that status, in the dialog those pages list their records in.
 * - **The rows move once**, with the answer that was just written - not when a conversation is opened
 *   from the history, and not when the arrows turn a page.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatMessage } from "@/features/ai/ChatMessage";
import { STATUS_COLOURS } from "@/features/dashboards/constants";
import type { AssistantSource, ChatTurn, StatusGroup } from "@/types/assistant";

import { declarations, parseCss, readSheet, splitSelectors } from "./cssSupport";
import { jsonResponse, renderWithProviders } from "./testUtils";

const HERE = dirname(fileURLToPath(import.meta.url));

// --- the answer under test --------------------------------------------------------------------

const sysId = (n: number) => String(n).padStart(32, "0");

function ticket(n: number, state: number, label: string | null, key: string | null) {
  return {
    sys_id: sysId(n),
    number: `INC${String(n).padStart(7, "0")}`,
    short_description: `Ticket ${n}`,
    state,
    state_label: label,
    state_key: key,
    team: "Storage",
    service: "API Gateway",
    project: "Polaris",
    opened_at: "2026-10-17T09:07:42+00:00",
  };
}

function listing(table: string, rows: Record<string, unknown>[], total = rows.length) {
  return {
    evidence_id: "Q1",
    evidence_type: "structured",
    operation: "list_records",
    source_table: table,
    contributing_count: total,
    value: rows,
  } satisfies AssistantSource;
}

function breakdown(table: string, groups: StatusGroup[]) {
  return {
    evidence_id: "Q2",
    evidence_type: "structured",
    operation: "group_count",
    source_table: table,
    unit: "state",
    value: {},
    contributing_count: groups.reduce((sum, group) => sum + group.count, 0),
    groups,
  } satisfies AssistantSource;
}

const TICKET_GROUPS: StatusGroup[] = [
  { label: "חדש", key: "new", states: [1], count: 11 },
  { label: "בטיפול", key: "in_progress", states: [2], count: 2 },
  { label: "נסגר", key: "closed", states: [6, 7], count: 3 },
];

const TEXT_WITH_CHIPS = [
  "נמצאו 16 טיקטים:",
  "- INC0000001: Ticket 1 · סטטוס: חדש",
  "",
  "לפי סטטוס:",
  "- חדש: 11",
  "- בטיפול: 2",
  "- נסגר: 3",
].join("\n");

function turn(
  sources: AssistantSource[],
  extra: Partial<ChatTurn> = {},
  content = TEXT_WITH_CHIPS,
): ChatTurn {
  return {
    key: "answer-1",
    role: "assistant",
    content,
    route: "structured",
    messageId: 17,
    conversationId: 9,
    sources,
    ...extra,
  };
}

const ONE_TICKET = listing("incident", [ticket(1, 1, "חדש", "new")], 16);

// --- the server, as the page sees it ----------------------------------------------------------

let seen: string[] = [];

function answer(
  rows: (url: URL) => unknown = () => ({ rows: [], offset: 0, page_size: 10, total: 0 }),
) {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: unknown) => {
      const url = new URL(String(input), "http://localhost");
      seen.push(`${url.pathname}${url.search}`);
      if (url.pathname.endsWith("/ui-config")) {
        return Promise.resolve(
          jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null }),
        );
      }
      return Promise.resolve(jsonResponse(rows(url)));
    }),
  );
}

beforeEach(() => {
  seen = [];
  answer();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Where the address is now, so a test can read what a press on a row put there. */
function Where() {
  const location = useLocation();
  return <output data-testid="where">{`${location.pathname}${location.search}`}</output>;
}

function draw(sources: AssistantSource[], extra: Partial<ChatTurn> = {}, content?: string) {
  return renderWithProviders(
    <>
      <ChatMessage turn={turn(sources, extra, content)} />
      <Where />
    </>,
  );
}

const where = () => screen.getByTestId("where").textContent ?? "";

// --- the colour of a status --------------------------------------------------------------------

describe("the status of a row, in the colour of its own page", () => {
  const cases: [string, string, string, string | null, string][] = [
    ["incident", "חדש", "new", "new", STATUS_COLOURS.new],
    [
      "incident",
      "ממתין לפונה",
      "awaiting_caller",
      "awaiting_caller",
      STATUS_COLOURS.awaiting_caller,
    ],
    ["incident", "בטיפול", "in_progress", "in_progress", STATUS_COLOURS.in_progress],
    ["incident", "נסגר", "closed", "closed", STATUS_COLOURS.closed],
    ["sc_req_item", "נפתחה", "open", "open", STATUS_COLOURS.open],
    ["sc_req_item", "נסגרה", "closed", "closed", STATUS_COLOURS.closed],
    ["problem", "בתחקור", "investigating", "investigating", STATUS_COLOURS.investigating],
    ["problem", "נפתר", "resolved", "resolved", STATUS_COLOURS.resolved],
  ];

  it.each(cases)("%s: %s is the %s pill", (table, word, _stage, key, colour) => {
    renderWithProviders(
      <ChatMessage
        turn={turn([listing(table, [{ ...ticket(1, 1, word, key), number: "X1" }])], {}, "x")}
      />,
    );

    const pill = screen.getAllByText(word).find((element) => element.closest("td")) as HTMLElement;
    expect(pill).toHaveClass("ops-pill", "ops-pill--status");
    expect(pill.style.getPropertyValue("--pill")).toBe(colour);
    expect(pill).toHaveAttribute("data-status", key as string);
  });

  it("is a plain pill, with its word, for a state no page draws", () => {
    renderWithProviders(
      <ChatMessage turn={turn([listing("incident", [ticket(1, 3, "בהמתנה", null)])], {}, "x")} />,
    );

    const pill = screen.getByText("בהמתנה");
    expect(pill).toHaveClass("ops-pill", "ops-pill--unknown");
    expect(pill).not.toHaveClass("ops-pill--status");
  });

  it("is the Activities page's chip for an activity, whatever its words", () => {
    const row = { sys_id: sysId(5), number: "CHG1", state: -1, state_label: "בביצוע" };
    renderWithProviders(<ChatMessage turn={turn([listing("change_request", [row])], {}, "x")} />);

    expect(screen.getByText("בביצוע")).toHaveClass("coord-state", "coord-state--active");
  });

  it("holds the colours to the ones the dashboards draw", () => {
    // The table never owns a colour: these are the pages' own, so a page that changes one changes it here.
    expect(STATUS_COLOURS).toMatchObject({
      new: "#DC2626",
      open: "#DC2626",
      awaiting_caller: "#FACC15",
      in_progress: "#2563EB",
      closed: "#22C55E",
      investigating: "#F97316",
      resolved: "#22C55E",
    });
  });
});

// --- the chips under the table -----------------------------------------------------------------

describe("the statuses under a table", () => {
  it("are chips, each in the colour of its status, with how many have it", () => {
    draw([ONE_TICKET, breakdown("incident", TICKET_GROUPS)]);

    const chips = [...document.querySelectorAll<HTMLElement>(".status-chip")];
    expect(chips.map((chip) => chip.textContent)).toEqual(["חדש11", "בטיפול2", "נסגר3"]);
    expect(chips.map((chip) => chip.style.getPropertyValue("--pill"))).toEqual([
      STATUS_COLOURS.new,
      STATUS_COLOURS.in_progress,
      STATUS_COLOURS.closed,
    ]);
    for (const chip of chips) expect(chip).toHaveClass("ops-pill", "ops-pill--status");
  });

  it("are the Activities page's chips for activities", () => {
    const groups: StatusGroup[] = [
      { label: "ממתין לביצוע", key: null, states: [-3], count: 5 },
      { label: "בביצוע", key: null, states: [-1], count: 1 },
    ];
    draw(
      [
        listing("change_request", [{ sys_id: sysId(2), number: "CHG1" }]),
        breakdown("change_request", groups),
      ],
      {},
      "נמצאו 6 פעילויות:\n- CHG1: x\n\nלפי סטטוס:\n- ממתין לביצוע: 5\n- בביצוע: 1",
    );

    const chips = [...document.querySelectorAll<HTMLElement>(".status-chip")];
    expect(chips[0]).toHaveClass("coord-state", "coord-state--scheduled");
    expect(chips[1]).toHaveClass("coord-state", "coord-state--active");
  });

  it("stay plain tallies when the count is not a breakdown by status", () => {
    draw(
      [ONE_TICKET],
      {},
      "נמצאו 3 טיקטים:\n- INC0000001: Ticket 1\n\nלפי צוות:\n- Storage: 2\n- Data: 1",
    );

    expect(document.querySelector(".status-chip")).toBeNull();
    expect(document.querySelectorAll(".answer-text__tally")).toHaveLength(2);
  });

  it("are pressable when the answer has a listing to ask, and only read when it has not", () => {
    draw([ONE_TICKET, breakdown("incident", TICKET_GROUPS)]);
    expect(screen.getAllByRole("button", { name: /חדש|בטיפול|נסגר/ })).toHaveLength(3);
  });

  it("are only read when the answer has no address to ask its records by", () => {
    draw([ONE_TICKET, breakdown("incident", TICKET_GROUPS)], {
      messageId: undefined,
      conversationId: undefined,
    });

    expect(document.querySelectorAll(".status-chip")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: /חדש/ })).toBeNull();
  });

  it("are only read for a status with no stored state to narrow to", () => {
    const groups: StatusGroup[] = [{ label: "ללא סטטוס", key: null, states: [], count: 2 }];
    draw(
      [ONE_TICKET, breakdown("incident", groups)],
      {},
      "נמצאו 2:\n- INC0000001: x\n\nלפי סטטוס:\n- ללא סטטוס: 2",
    );

    expect(screen.getByText("ללא סטטוס").closest(".status-chip")?.tagName).toBe("SPAN");
  });

  it("open the answer's records that have the status, in the dialog the pages list theirs in", async () => {
    answer((url) =>
      url.pathname.includes("/rows")
        ? {
            rows: [
              {
                ...ticket(7, 6, "נסגר", "closed"),
                number: "INC0000200",
                short_description: "Closed first",
                impact: "urgent",
                impact_label: "Urgent",
              },
            ],
            offset: 0,
            page_size: 10,
            total: 3,
          }
        : {},
    );
    const user = userEvent.setup();
    draw([ONE_TICKET, breakdown("incident", TICKET_GROUPS)]);

    await user.click(screen.getByRole("button", { name: /נסגר/ }));

    // The records are the answer's own, narrowed to the chip's states - and nothing else is asked.
    await waitFor(() =>
      expect(seen).toContain("/api/ai/sessions/9/messages/17/sources/Q1/rows?offset=0&states=6,7"),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading")).toHaveTextContent("טיקטים · נסגר");
    expect(await within(dialog).findByText("Closed first")).toBeInTheDocument();
    // The page's own headings for its records, and its colours for the status.
    expect(within(dialog).getByRole("columnheader", { name: "שם טיקט" })).toBeInTheDocument();
    expect(within(dialog).getByRole("columnheader", { name: "נפתח בתאריך" })).toBeInTheDocument();
    expect(within(dialog).getByRole("columnheader", { name: "SLA" })).toBeInTheDocument();
    expect(within(dialog).getByText("Urgent")).toBeInTheDocument();
    const pill = within(dialog)
      .getAllByText("נסגר")
      .find((element) => element.closest("td"));
    expect(pill).toHaveClass("ops-pill--status");
  });

  it("list the activities of a chip with the dates the Activities page lists", async () => {
    answer((url) =>
      url.pathname.includes("/rows")
        ? {
            rows: [
              {
                sys_id: sysId(3),
                number: "CHG0030130",
                short_description: "Backup",
                state: -3,
                state_label: "ממתין לביצוע",
                team: "Storage",
                service: "Object Storage",
                planned_start: "2026-11-01T10:00:00+00:00",
                planned_end: "2026-11-02T06:00:00+00:00",
              },
            ],
            offset: 0,
            page_size: 10,
            total: 1,
          }
        : {},
    );
    const user = userEvent.setup();
    const groups: StatusGroup[] = [{ label: "ממתין לביצוע", key: null, states: [-3], count: 1 }];
    draw(
      [
        listing("change_request", [{ sys_id: sysId(3), number: "CHG0030130" }]),
        breakdown("change_request", groups),
      ],
      {},
      "נמצאה פעילות:\n- CHG0030130: x\n\nלפי סטטוס:\n- ממתין לביצוע: 1",
    );

    await user.click(screen.getByRole("button", { name: /ממתין לביצוע/ }));

    await waitFor(() =>
      expect(seen.some((path) => path.endsWith("rows?offset=0&states=-3"))).toBe(true),
    );
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Backup")).toBeInTheDocument();
    for (const heading of ["שם הפעילות", "תאריך התחלה", "תאריך סיום"]) {
      expect(within(dialog).getByRole("columnheader", { name: heading })).toBeInTheDocument();
    }
    expect(within(dialog).getByText("ממתין לביצוע")).toHaveClass("coord-state--scheduled");
  });
});

// --- a row opens its record --------------------------------------------------------------------

describe("a row of the table", () => {
  const OPENED: [string, string][] = [
    ["incident", "incident"],
    ["problem", "problem"],
    ["sc_req_item", "request"],
    ["change_request", "activity"],
  ];

  it.each(OPENED)("%s opens as a %s, named in the address by its identity", async (table, kind) => {
    const user = userEvent.setup();
    draw([listing(table, [{ ...ticket(4, 1, "חדש", "new"), number: "X4" }])], {}, "x");

    await user.click(within(screen.getByRole("table")).getByText("Ticket 4"));

    expect(where()).toContain(`${kind}=${sysId(4)}`);
  });

  it("opens on a press of Enter or Space, from the keyboard", async () => {
    const user = userEvent.setup();
    draw([listing("incident", [ticket(4, 1, "חדש", "new")])], {}, "x");

    const row = screen.getAllByRole("row")[1] as HTMLElement;
    row.focus();
    await user.keyboard("{Enter}");

    expect(where()).toContain(`incident=${sysId(4)}`);
  });

  it("is not opened by following the number's link into ServiceNow", async () => {
    // `serviceNowBaseUrl` comes from the config: give it one so the number is a link.
    answer(() => ({}));
    vi.stubGlobal(
      "fetch",
      vi.fn((input: unknown) => {
        const url = new URL(String(input), "http://localhost");
        return Promise.resolve(
          jsonResponse(
            url.pathname.endsWith("/ui-config")
              ? { timezone: "Asia/Jerusalem", servicenow_base_url: "https://sn.example.test" }
              : {},
          ),
        );
      }),
    );
    const user = userEvent.setup();
    draw([listing("incident", [ticket(4, 1, "חדש", "new")])], {}, "x");

    const link = await screen.findByRole("link", { name: "INC0000004" });
    link.addEventListener("click", (event) => event.preventDefault());
    await user.click(link);

    expect(where()).not.toContain("incident=");
  });

  it("says it can be pressed, and a row with no identity cannot", () => {
    draw(
      [listing("incident", [ticket(4, 1, "חדש", "new"), { number: "INC9", state: 1 }])],
      {},
      "x",
    );

    const [pressable, bare] = screen.getAllByRole("row").slice(1) as HTMLElement[];
    expect(pressable).toHaveClass("assistant-record-results__row--open");
    expect(pressable).toHaveAttribute("tabindex", "0");
    expect(bare).not.toHaveClass("assistant-record-results__row--open");
    expect(bare).not.toHaveAttribute("tabindex");
  });
});

// --- the rows move once ------------------------------------------------------------------------

describe("the rows of a table", () => {
  const MANY = listing(
    "incident",
    Array.from({ length: 10 }, (_, index) => ticket(index + 1, 1, "חדש", "new")),
    25,
  );
  const section = () => document.querySelector(".assistant-record-results") as HTMLElement;

  it("come in with an answer that was just written", () => {
    draw([MANY], { fresh: true }, "x");

    expect(section()).toHaveAttribute("data-enter", "true");
  });

  it("do not move for a conversation opened from the history", () => {
    draw([MANY], { fresh: false }, "x");

    expect(section()).not.toHaveAttribute("data-enter");
  });

  it("stop moving at the first press of an arrow: a page turned is silent", async () => {
    answer((url) =>
      url.pathname.includes("/rows")
        ? {
            rows: [ticket(11, 1, "חדש", "new")],
            offset: 10,
            page_size: 10,
            total: 25,
          }
        : {},
    );
    const user = userEvent.setup();
    draw([MANY], { fresh: true }, "x");
    expect(section()).toHaveAttribute("data-enter", "true");

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));

    await waitFor(() => expect(screen.getByText("Ticket 11")).toBeInTheDocument());
    expect(section()).not.toHaveAttribute("data-enter");
    // And going back to the first page does not bring the movement back.
    await user.click(screen.getByRole("button", { name: "העמוד הקודם" }));
    expect(section()).not.toHaveAttribute("data-enter");
  });
});

// --- what the stylesheets say ------------------------------------------------------------------

function rules(file: string): { selector: string; body: string }[] {
  return parseCss(readSheet(file));
}

function declared(selector: string, file = "global.css"): Map<string, string> {
  const found = new Map<string, string>();
  for (const rule of rules(file)) {
    if (splitSelectors(rule.selector).includes(selector)) {
      for (const [property, value] of declarations(rule.body)) found.set(property, value);
    }
  }
  return found;
}

describe("what the stylesheets say", () => {
  it("makes the table's text a little smaller than the page's", () => {
    const table = declared(".assistant-record-results__table");
    const size = Number.parseFloat(table.get("font-size") ?? "");
    expect(table.get("font-size")).toMatch(/rem$/);
    expect(size).toBeLessThan(1.02);
    expect(size).toBeGreaterThanOrEqual(0.85);
  });

  it("moves a row only inside a table that has just been written", () => {
    const motion = readFileSync(join(HERE, "..", "src", "styles", "ai-motion.css"), "utf8");
    const rowRules = rules("ai-motion.css").filter((rule) =>
      rule.selector.includes("assistant-record-results__table tbody tr"),
    );

    expect(rowRules.length).toBeGreaterThan(0);
    for (const rule of rowRules) {
      expect(rule.selector, rule.selector).toContain('[data-enter="true"]');
    }
    // Nothing is keyed to how a conversation arrived any more: a history is simply there.
    expect(motion).not.toContain("data-arrival");
    expect(motion).not.toContain("ai-from-history");
  });

  it("lets a pressable row show that it is, and a chip show that it is", () => {
    expect(declared(".assistant-record-results__row--open").get("cursor")).toBe("pointer");
    expect(declared(".answer-text button.status-chip").get("cursor")).toBe("pointer");
  });
});
