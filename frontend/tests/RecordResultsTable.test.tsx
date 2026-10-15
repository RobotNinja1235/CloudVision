import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChatMessage } from "@/features/ai/ChatMessage";
import { RecordResultsTable } from "@/features/ai/RecordResultsTable";
import { nameSegments, readableAnswer, splitAnswer } from "@/features/ai/recordResults";
import type { AssistantSource } from "@/types/assistant";

import { jsonResponse, readsAs, renderWithProviders } from "./testUtils";

const source: AssistantSource = {
  evidence_id: "Q1",
  evidence_type: "structured",
  operation: "list_records",
  source_table: "incident",
  contributing_count: 31,
  value: [
    {
      sys_id: "a".repeat(32),
      number: "INC0000123",
      short_description: "בעיית DNS",
      description: "פרטי הטיפול כפי שתועדו ברשומה",
      service: "Redis",
      team: "Data",
      opened_at: "2026-10-10T21:30:00+00:00",
    },
    {
      sys_id: "b".repeat(32),
      number: "INC0000124",
      short_description: "בדיקת קישוריות",
      opened_at: "2026-10-10T22:00:00+00:00",
    },
  ],
};

describe("assistant record presentation", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          timezone: "Asia/Jerusalem",
          servicenow_base_url: "https://servicenow.example.test",
          grafana_dashboard_url: null,
        }),
      ),
    );
  });

  it("shows no rating control under an answer", () => {
    // The owner had the "was this helpful" line, the five stars and the correctness form taken
    // out of the page (2026-10-12). What stores a rating stays; nothing on the page asks for one.
    renderWithProviders(
      <ChatMessage
        turn={{
          key: "answer",
          role: "assistant",
          content: "תשובה מבוססת",
          messageId: 17,
          conversationId: 9,
          sources: [],
        }}
      />,
    );
    expect(screen.queryByText("התשובה עזרה?")).not.toBeInTheDocument();
    expect(screen.queryByText("הוסף משוב על נכונות התשובה")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /דירוג \d מתוך 5/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("דירוג התשובה")).not.toBeInTheDocument();
    expect(document.querySelector(".chat-message__rating, .chat-message__star")).toBeNull();
  });

  it("shows one row per record, a truthful total and a safe ServiceNow link", () => {
    render(
      <RecordResultsTable
        source={source}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl="https://servicenow.example.test"
      />,
    );
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(screen.getByText("מוצגות 1–2 מתוך 31 טיקטים")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "INC0000123" })).toHaveAttribute(
      "href",
      `https://servicenow.example.test/incident.do?sys_id=${"a".repeat(32)}`,
    );
  });

  it("shows only the record's name, in bold, and never the description under it", () => {
    render(
      <RecordResultsTable source={source} timezone="Asia/Jerusalem" serviceNowBaseUrl={null} />,
    );
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "שם" })).toBeInTheDocument();
    expect(within(table).queryByRole("columnheader", { name: "תיאור" })).not.toBeInTheDocument();
    expect(within(table).getByText("בעיית DNS").closest("strong")).not.toBeNull();
    expect(within(table).queryByText("פרטי הטיפול כפי שתועדו ברשומה")).not.toBeInTheDocument();
    expect(table.querySelector("small")).toBeNull();
  });

  it("says the day and then the hour, each read left to right, so they never reorder in Hebrew", () => {
    render(
      <RecordResultsTable source={source} timezone="Asia/Jerusalem" serviceNowBaseUrl={null} />,
    );
    const first = screen.getAllByRole("row")[1] as HTMLElement;
    const moment = first.querySelector("time") as HTMLElement;
    expect(moment).toHaveAttribute("dir", "ltr");
    expect(moment).toHaveAttribute("datetime", "2026-10-10T21:30:00.000Z");
    expect(moment.children).toHaveLength(2);
    expect(moment.children[0]).toHaveTextContent("2026");
    expect(moment.children[1]?.textContent).toMatch(/^\d{1,2}:\d{2}$/);
  });

  it("says so with a dash when a record has no date", () => {
    render(
      <RecordResultsTable
        source={{ ...source, value: [{ number: "INC0000125", short_description: "ללא מועד" }] }}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
      />,
    );
    const row = screen.getAllByRole("row")[1] as HTMLElement;
    expect(row.querySelector("time")).toBeNull();
    expect(within(row).getAllByText("—").length).toBeGreaterThan(0);
  });

  describe("a search by name", () => {
    const searched = (
      names: NonNullable<AssistantSource["filters"]>["names"],
      shortDescription = "החלפת צומת בשרת A",
    ): AssistantSource => ({
      ...source,
      source_table: "change_request",
      filters: { names },
      value: [{ number: "CHG0000001", short_description: shortDescription }],
    });

    it("marks the words the search matched, and only those", () => {
      render(
        <RecordResultsTable
          source={searched([{ mode: "starts", term: "החלפת צומת" }])}
          timezone="Asia/Jerusalem"
          serviceNowBaseUrl={null}
        />,
      );
      const marks = document.querySelectorAll("mark.assistant-record-results__match");
      expect(marks).toHaveLength(1);
      expect(marks[0]).toHaveTextContent("החלפת צומת");
      expect(screen.getByText("בשרת A", { exact: false })).toBeInTheDocument();
    });

    it("marks nothing for a listing that was not asked about names", () => {
      render(
        <RecordResultsTable
          source={{ ...searched([]), filters: null }}
          timezone="Asia/Jerusalem"
          serviceNowBaseUrl={null}
        />,
      );
      expect(document.querySelector("mark")).toBeNull();
    });

    it("marks nothing for a search that left names out, which has no words to point at", () => {
      render(
        <RecordResultsTable
          source={searched([{ mode: "contains", term: "צומת", negate: true }])}
          timezone="Asia/Jerusalem"
          serviceNowBaseUrl={null}
        />,
      );
      expect(document.querySelector("mark")).toBeNull();
    });
  });

  it("does not invent a link for an invalid identity", () => {
    render(
      <RecordResultsTable
        source={{ ...source, value: [{ number: "INC0000123", sys_id: "not-a-sys-id" }] }}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl="https://servicenow.example.test"
      />,
    );
    expect(screen.getByText("INC0000123")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("marks the number column as tight and the service and team columns as larger, in every table", () => {
    for (const table of ["change_request", "incident", "problem", "sc_req_item"]) {
      const { unmount } = render(
        <RecordResultsTable
          source={{ ...source, source_table: table }}
          timezone="Asia/Jerusalem"
          serviceNowBaseUrl={null}
        />,
      );
      for (const heading of ["מספר"]) {
        expect(screen.getByRole("columnheader", { name: heading })).toHaveClass(
          "assistant-record-results__number",
        );
      }
      for (const heading of ["שירות", "צוות"]) {
        expect(screen.getByRole("columnheader", { name: heading })).toHaveClass(
          "assistant-record-results__label",
        );
      }
      const first = screen.getAllByRole("row")[1] as HTMLElement;
      const cells = within(first).getAllByRole("cell");
      expect(cells[0]).toHaveClass("assistant-record-results__number");
      expect(cells[3]).toHaveClass("assistant-record-results__label");
      expect(cells[4]).toHaveClass("assistant-record-results__label");
      unmount();
    }
  });

  it("has a status column in every table, in the words the dashboards use", () => {
    const rows = [
      { number: "X1", state: 1, state_label: "חדש" },
      { number: "X2", state: 6, state_label: "נפתר" },
    ];
    for (const table of ["change_request", "incident", "problem"]) {
      const { unmount } = render(
        <RecordResultsTable
          source={{ ...source, source_table: table, value: rows }}
          timezone="Asia/Jerusalem"
          serviceNowBaseUrl={null}
        />,
      );
      expect(screen.getByRole("columnheader", { name: "סטטוס" })).toBeInTheDocument();
      expect(screen.getByText("חדש")).toBeInTheDocument();
      expect(screen.getByText("נפתר")).toBeInTheDocument();
      unmount();
    }
  });

  it("shows a request's status as the original ServiceNow number, as its dashboard does", () => {
    render(
      <RecordResultsTable
        source={{
          ...source,
          source_table: "sc_req_item",
          value: [{ number: "RITM0010080", state: 1 }],
        }}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
      />,
    );
    const status = screen.getByText("1");
    expect(status).toHaveClass("assistant-record-results__status--raw");
    expect(status).toHaveAttribute("title", "המספר המקורי מ-ServiceNow");
  });

  it("keeps a status breakdown in the prose and removes only the rows the table shows", () => {
    const answer = [
      "נציג את הטיקטים לפי סטטוס:",
      "- חדש: 1",
      "- נפתר: 1",
      "",
      "- INC0000123: בעיית DNS · סטטוס: חדש",
      "- INC0000124: בדיקת קישוריות · סטטוס: נפתר",
    ].join("\n");
    expect(readableAnswer(answer, [source])).toBe(
      "נציג את הטיקטים לפי סטטוס:\n- חדש: 1\n- נפתר: 1",
    );
  });

  it("splits an answer into the line above its table and the summary below it", () => {
    const answer = [
      "מצב הטיקטים של הלקוחות:",
      "- INC0000123: בעיית DNS · סטטוס: חדש",
      "- INC0000124: בדיקת קישוריות · סטטוס: נפתר",
      "",
      "נציג את הטיקטים לפי סטטוס:",
      "- חדש: 1",
      "- נפתר: 1 [Q2]",
    ].join("\n");
    expect(splitAnswer(answer, [source])).toEqual({
      before: "מצב הטיקטים של הלקוחות:",
      after: "נציג את הטיקטים לפי סטטוס:\n- חדש: 1\n- נפתר: 1",
    });
  });

  it("keeps the notes after the rows with the summary, not above the table", () => {
    const answer = [
      "נמצאו 2 טיקטים:",
      "- INC0000123: בעיית DNS",
      "- INC0000124: בדיקת קישוריות",
      "שימו לב: זו התאמה לפי אזכור.",
      "",
      "לפי סטטוס: חדש (2).",
    ].join("\n");
    expect(splitAnswer(answer, [source])).toEqual({
      before: "נמצאו 2 טיקטים:",
      after: "שימו לב: זו התאמה לפי אזכור.\n\nלפי סטטוס: חדש (2).",
    });
  });

  it("leaves an answer with no table as it is, without its citations", () => {
    expect(splitAnswer("Redis הוא מאגר בזיכרון [S1].", [])).toEqual({
      before: "Redis הוא מאגר בזיכרון.",
      after: "",
    });
  });

  it.each([
    ["change_request", "פעילויות", "התחלה מתוכננת"],
    ["problem", "תקלות", "מועד פתיחה"],
    ["sc_req_item", "בקשות", "מועד פתיחה"],
  ])("renders %s as a record table with its own date meaning", (table, title, dateHeading) => {
    render(
      <RecordResultsTable
        source={{ ...source, source_table: table }}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
      />,
    );
    expect(screen.getByRole("region", { name: `רשימת ${title}` })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: dateHeading })).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(3);
  });

  it("keeps evidence IDs in metadata while removing them and duplicate rows from visible prose", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <ChatMessage
        turn={{
          key: "assistant-1",
          role: "assistant",
          route: "structured",
          status: "answered",
          content:
            "נמצאו 31 טיקטים. להלן 2 האחרונים:\n- INC0000123: בעיית DNS\n- INC0000124: בדיקת קישוריות\nאפשר לצמצם את הטווח. [Q1]",
          sources: [source],
        }}
      />,
    );
    expect(screen.getByText(readsAs("נמצאו 31 טיקטים. להלן 2 האחרונים:"))).toBeInTheDocument();
    expect(screen.getByText(/אפשר לצמצם את הטווח/)).toBeInTheDocument();
    expect(screen.queryByText(/\[Q1\]/)).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("פירוט מקורות לבדיקה: 1 חישוב מהמסד")).toBeInTheDocument();
    expect(screen.queryByText("מקורות (1)")).not.toBeInTheDocument();
    await user.click(screen.getByText("פירוט מקורות לבדיקה: 1 חישוב מהמסד"));
    // Once, in the card the sources open to. The answer's own signature no longer carries it.
    expect(screen.getAllByText("חישוב מהמסד")).toHaveLength(1);
  });

  it("does not suppress a non-list answer or make a semantic hit into a record table", () => {
    const semantic = { ...source, evidence_type: "semantic", operation: null };
    expect(readableAnswer("Redis הוא מאגר בזיכרון [S1].", [semantic])).toBe(
      "Redis הוא מאגר בזיכרון.",
    );
    render(
      <RecordResultsTable source={semantic} timezone="Asia/Jerusalem" serviceNowBaseUrl={null} />,
    );
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("reads as the line, then the table, then the summary", () => {
    const answer = [
      "נמצאו 31 טיקטים:",
      "- INC0000123: בעיית DNS · סטטוס: חדש",
      "- INC0000124: בדיקת קישוריות · סטטוס: חדש",
      "",
      "כל הטיקטים בסטטוס 'חדש'. [Q1]",
    ].join("\n");
    renderWithProviders(
      <ChatMessage
        turn={{
          key: "assistant-2",
          role: "assistant",
          route: "structured",
          status: "answered",
          content: answer,
          sources: [source],
        }}
      />,
    );
    const line = screen.getByText(readsAs("נמצאו 31 טיקטים:"));
    const table = screen.getByRole("table");
    const summary = screen.getByText("כל הטיקטים בסטטוס 'חדש'.");
    expect(line.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(table.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText(/INC0000123: בעיית DNS/)).not.toBeInTheDocument();
  });
});

describe("the part of a name a search matched", () => {
  const cut = (name: string, ...matches: Parameters<typeof nameSegments>[1]) =>
    nameSegments(name, matches).map((segment) =>
      segment.matched ? `[${segment.text}]` : segment.text,
    );

  it("marks the start for 'starts', the end for 'ends' and the first occurrence for 'contains'", () => {
    expect(cut("החלפת צומת A", { mode: "starts", term: "החלפת צומת" })).toEqual([
      "[החלפת צומת]",
      " A",
    ]);
    expect(cut("ביצוע החלפת צומת", { mode: "ends", term: "החלפת צומת" })).toEqual([
      "ביצוע ",
      "[החלפת צומת]",
    ]);
    expect(cut("ביצוע החלפת צומת B", { mode: "contains", term: "החלפת צומת" })).toEqual([
      "ביצוע ",
      "[החלפת צומת]",
      " B",
    ]);
  });

  it("does not tell upper case from lower case, as the query does not", () => {
    expect(cut("Redis TIMEOUT", { mode: "contains", term: "timeout" })).toEqual([
      "Redis ",
      "[TIMEOUT]",
    ]);
  });

  it("marks the whole name for 'equals'", () => {
    expect(cut("Redis", { mode: "equals", term: "REDIS" })).toEqual(["[Redis]"]);
  });

  it("marks nothing it cannot find, rather than guess where the words are", () => {
    expect(cut("Redis", { mode: "starts", term: "edis" })).toEqual(["Redis"]);
    expect(cut("Redis", { mode: "contains", term: "Kafka" })).toEqual(["Redis"]);
    expect(cut("Redis")).toEqual(["Redis"]);
  });

  it("joins two searches that overlap into one mark", () => {
    expect(
      cut(
        "החלפת צומת ראשי",
        { mode: "starts", term: "החלפת צומת" },
        { mode: "contains", term: "צומת ראשי" },
      ),
    ).toEqual(["[החלפת צומת ראשי]"]);
  });

  it("leaves a name whose letters change length when lowered unmarked", () => {
    expect(cut("İstanbul", { mode: "contains", term: "stan" })).toEqual(["İstanbul"]);
  });
});

describe("paging a table of records", () => {
  const pageOf = (start: number, count: number, state = 1, label = "חדש") =>
    Array.from({ length: count }, (_, index) => ({
      sys_id: String(start + index).padStart(32, "0"),
      number: `INC${String(start + index).padStart(7, "0")}`,
      short_description: `רשומה ${start + index}`,
      state,
      state_label: label,
      opened_at: "2026-10-10T21:30:00+00:00",
    }));

  const longSource: AssistantSource = {
    ...source,
    contributing_count: 25,
    value: pageOf(24, 10).reverse(),
  };

  function renderPaged(fetchMock: ReturnType<typeof vi.fn>, listing: AssistantSource = longSource) {
    vi.stubGlobal("fetch", fetchMock);
    return renderWithProviders(
      <RecordResultsTable
        source={listing}
        timezone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
        conversationId={9}
        messageId={17}
      />,
    );
  }

  it("shows the ten the answer carries, with the arrows for the rest", () => {
    renderPaged(vi.fn());
    expect(screen.getAllByRole("row")).toHaveLength(11);
    expect(screen.getByText("מוצגות 1–10 מתוך 25 טיקטים")).toBeInTheDocument();
    expect(screen.getByText("עמוד 1 מתוך 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "העמוד הקודם" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "העמוד הבא" })).toBeEnabled();
  });

  it("asks the server for the next page by the answer and the evidence, never by what to find", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({ rows: pageOf(4, 10, 6, "נפתר"), offset: 10, page_size: 10, total: 25 }),
    );
    const user = userEvent.setup();
    renderPaged(fetchMock);

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));

    expect(await screen.findByText("מוצגות 11–20 מתוך 25 טיקטים")).toBeInTheDocument();
    expect(screen.getByText("עמוד 2 מתוך 3")).toBeInTheDocument();
    expect(screen.getAllByText("נפתר")).toHaveLength(10);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit | undefined];
    expect(url).toContain("/ai/sessions/9/messages/17/sources/Q1/rows?offset=10");
    expect(init?.body).toBeUndefined();
  });

  it("keeps the page it was showing until the next one arrives, so the page below does not move", async () => {
    let release: (value: Response) => void = () => undefined;
    const fetchMock = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          release = resolve;
        }),
    );
    const user = userEvent.setup();
    renderPaged(fetchMock);

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));

    // Waiting for the server: the ten rows are still there and the table is marked busy.
    expect(screen.getAllByRole("row")).toHaveLength(11);
    expect(screen.getByText("מוצגות 1–10 מתוך 25 טיקטים")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "רשימת טיקטים" })).toHaveAttribute(
      "aria-busy",
      "true",
    );

    release(jsonResponse({ rows: pageOf(4, 10, 6, "נפתר"), offset: 10, page_size: 10, total: 25 }));
    expect(await screen.findByText("מוצגות 11–20 מתוך 25 טיקטים")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(11);
  });

  it("goes back to the answer's own page without asking again", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({ rows: pageOf(4, 10, 6, "נפתר"), offset: 10, page_size: 10, total: 25 }),
    );
    const user = userEvent.setup();
    renderPaged(fetchMock);

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));
    await screen.findByText("עמוד 2 מתוך 3");
    await user.click(screen.getByRole("button", { name: "העמוד הקודם" }));

    expect(screen.getByText("עמוד 1 מתוך 3")).toBeInTheDocument();
    expect(screen.queryByText("נפתר")).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("stops at the last page, which is the short one", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const offset = Number(new URL(String(input), "http://x").searchParams.get("offset"));
      return jsonResponse({
        rows: pageOf(0, offset === 20 ? 5 : 10),
        offset,
        page_size: 10,
        total: 25,
      });
    });
    const user = userEvent.setup();
    renderPaged(fetchMock);

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));
    await screen.findByText("עמוד 2 מתוך 3");
    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));

    expect(await screen.findByText("מוצגות 21–25 מתוך 25 טיקטים")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "העמוד הבא" })).toBeDisabled();
  });

  it("says so when a page could not be read, and still lets the reader go back", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ detail: "listing not found" }, 404));
    const user = userEvent.setup();
    renderPaged(fetchMock);

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));

    expect(await screen.findByText("הרשומות לא נטענו")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "העמוד הקודם" }));
    expect(screen.getByText("מוצגות 1–10 מתוך 25 טיקטים")).toBeInTheDocument();
  });

  it("keeps the arrows visible but disabled when everything fits on one page", () => {
    renderPaged(vi.fn(), { ...longSource, contributing_count: 10 });
    expect(screen.getByRole("navigation", { name: "דפדוף בטבלה" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "העמוד הקודם" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "העמוד הבא" })).toBeDisabled();
    expect(screen.getByText("מוצגות 10 מתוך 10 טיקטים")).toBeInTheDocument();
  });

  it("shows only the stored rows when the table cannot fetch more", () => {
    render(
      <RecordResultsTable source={longSource} timezone="Asia/Jerusalem" serviceNowBaseUrl={null} />,
    );
    expect(screen.getByRole("navigation", { name: "דפדוף בטבלה" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "העמוד הבא" })).toBeDisabled();
    expect(screen.getByText("מוצגות 1–10 מתוך 25 טיקטים")).toBeInTheDocument();
  });

  it("splits an older answer's thirty stored rows into pages of ten", async () => {
    const fetchMock = vi.fn();
    const user = userEvent.setup();
    renderPaged(fetchMock, { ...longSource, contributing_count: 30, value: pageOf(0, 30) });
    expect(screen.getAllByRole("row")).toHaveLength(11);
    expect(screen.getByText("עמוד 1 מתוך 3")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));
    expect(screen.getAllByRole("row")).toHaveLength(11);
    expect(screen.getByText("מוצגות 11–20 מתוך 30 טיקטים")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["change_request", "incident", "problem", "sc_req_item"])(
    "paginates %s when there is only one row beyond ten",
    async (table) => {
      const user = userEvent.setup();
      renderPaged(vi.fn(), {
        ...longSource,
        source_table: table,
        contributing_count: 11,
        value: pageOf(0, 11),
      });
      expect(screen.getAllByRole("row")).toHaveLength(11);
      expect(screen.getByText("עמוד 1 מתוך 2")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "העמוד הבא" }));
      expect(screen.getAllByRole("row")).toHaveLength(2);
      expect(screen.getByText("עמוד 2 מתוך 2")).toBeInTheDocument();
    },
  );

  it("loads the eleventh row when the answer stored only the first ten", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({ rows: pageOf(10, 1), offset: 10, page_size: 10, total: 11 }),
    );
    const user = userEvent.setup();
    renderPaged(fetchMock, { ...longSource, contributing_count: 11 });

    await user.click(screen.getByRole("button", { name: "העמוד הבא" }));

    expect(await screen.findByText("מוצגות 11–11 מתוך 11 טיקטים")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows a shorter stored first page without fetching it again", () => {
    const fetchMock = vi.fn();
    renderPaged(fetchMock, { ...longSource, contributing_count: 31, value: pageOf(0, 2) });
    expect(screen.getAllByRole("row")).toHaveLength(3);
    expect(screen.getByText("עמוד 1 מתוך 4")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
