/**
 * The page's search, as a person uses it.
 *
 * What is pinned: the words typed are looked up after a pause - not on every key - and a
 * hit says where it matched with the words marked; a hit opens its activity; a search that
 * finds nothing, fails, or is too short says so rather than showing an empty list; Escape
 * and a click away close the list; and the search is the address bar's, so it is still there
 * after a reload.
 */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

import { parseSearch } from "@/api/coordination";
import { ActivitySearch, SEARCH_DELAY_MS } from "@/features/coordination/ActivitySearch";
import { highlightSegments, queryWords } from "@/features/coordination/searchHighlight";

import { SYS } from "./coordinationFixtures";
import { createTestQueryClient, jsonResponse } from "./testUtils";

function hit(
  n: number,
  title: string,
  matches: { field: string; label: string; snippet: string }[],
) {
  return {
    sys_id: SYS(n),
    number: `CHG00300${String(n).padStart(2, "0")}`,
    title,
    team: "Network",
    planned_start: "2026-09-23T04:46:13+00:00",
    planned_end: "2026-09-23T05:46:13+00:00",
    state_label: "ממתין לביצוע",
    type_label: null,
    matches,
  };
}

function answer(query: string, items: ReturnType<typeof hit>[], total = items.length) {
  return {
    query,
    terms: query.split(" "),
    total,
    items,
    truncated: total > items.length,
  };
}

let fetchMock: ReturnType<typeof vi.fn>;
let respond: (url: URL) => Response;

beforeEach(() => {
  respond = (url) =>
    jsonResponse(
      answer(url.searchParams.get("q") ?? "", [
        hit(1, "עדכון Firewall Rules", [
          {
            field: "short_description",
            label: "Short description",
            snippet: "עדכון Firewall Rules",
          },
          { field: "file", label: "קבצים מצורפים", snippet: "firewall-plan.pdf" },
        ]),
        hit(2, "Firewall וירטואלי", []),
      ]),
    );
  fetchMock = vi.fn(async (input: unknown) => respond(new URL(String(input), "http://x")));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function searches(): string[] {
  return fetchMock.mock.calls
    .map(([url]) => new URL(String(url), "http://x"))
    .filter((url) => url.pathname.endsWith("/activity-coordination/search"))
    .map((url) => url.searchParams.get("q") ?? "");
}

/** The search as the page hosts it: the query is the address bar's. */
function Host({ onOpen, start = "" }: { onOpen: (id: string) => void; start?: string }) {
  const [query, setQuery] = useState(start);
  return (
    <>
      <ActivitySearch
        query={query}
        onQueryChange={setQuery}
        onOpen={onOpen}
        timeZone="Asia/Jerusalem"
      />
      <output data-testid="address">{query}</output>
      <button type="button">elsewhere</button>
    </>
  );
}

function draw(onOpen: (id: string) => void = () => undefined, start = "") {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <Host onOpen={onOpen} start={start} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const box = () => screen.getByRole("combobox", { name: "חיפוש פעילות" });
const type = (value: string) => fireEvent.change(box(), { target: { value } });

describe("typing", () => {
  it("looks up the words after a pause, not on every key", async () => {
    draw();

    for (const value of ["f", "fi", "fir", "fire", "firew"]) type(value);
    await waitFor(() => expect(searches()).toEqual(["firew"]), { timeout: SEARCH_DELAY_MS * 4 });
    expect(screen.getByTestId("address").textContent).toBe("firew");
  });

  it("asks for nothing until there are two characters, and says so", async () => {
    draw();

    type("f");
    expect(await screen.findByText("הקלידו לפחות 2 תווים")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, SEARCH_DELAY_MS + 100));
    expect(searches()).toEqual([]);
  });

  it("treats whitespace as one separator and looks up the words", async () => {
    draw();

    type("  firewall    data ");
    await waitFor(() => expect(searches()).toEqual(["firewall data"]));
  });

  it("asks again for a different query but not for the same one twice", async () => {
    draw();

    type("firewall");
    await waitFor(() => expect(searches()).toEqual(["firewall"]));
    type("firewall ");
    await new Promise((resolve) => setTimeout(resolve, SEARCH_DELAY_MS + 100));
    expect(searches()).toEqual(["firewall"]);
  });
});

describe("what a hit shows", () => {
  it("names the activity, where it matched and the words around the match, marked", async () => {
    draw();
    type("firewall");

    const list = await screen.findByRole("listbox", { name: "תוצאות החיפוש" });
    const first = within(list).getAllByRole("option")[0]!;

    expect(within(first).getByText("CHG0030001")).toBeInTheDocument();
    expect(within(first).getByText("Short description")).toBeInTheDocument();
    expect(within(first).getByText("קבצים מצורפים")).toBeInTheDocument();
    const marked = [...first.querySelectorAll("mark")].map((m) => m.textContent);
    expect(marked.length).toBeGreaterThanOrEqual(3);
    expect(new Set(marked.map((m) => m?.toLowerCase()))).toEqual(new Set(["firewall"]));
  });

  it("says how many were found, and when there are more than are shown", async () => {
    respond = (url) =>
      jsonResponse(answer(url.searchParams.get("q") ?? "", [hit(1, "One", [])], 250));
    draw();
    type("one");

    expect(
      await screen.findByText(/מוצגות 1 מתוך 250 פעילויות\. כדי לצמצם, הוסיפו מילים לחיפוש/),
    ).toBeInTheDocument();
  });

  it("says plainly that nothing was found, with the words searched", async () => {
    respond = (url) => jsonResponse(answer(url.searchParams.get("q") ?? "", []));
    draw();
    type("zzz");

    expect(await screen.findByText('לא נמצאו פעילויות עבור "zzz"')).toBeInTheDocument();
  });

  it("says the search failed, and tries again on request", async () => {
    let fail = true;
    respond = (url) =>
      fail
        ? jsonResponse({ detail: "boom" }, 500)
        : jsonResponse(answer(url.searchParams.get("q") ?? "", [hit(1, "One", [])]));
    draw();
    type("one");

    expect(await screen.findByText("החיפוש נכשל")).toBeInTheDocument();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "נסה שוב" }));
    expect(await screen.findByRole("listbox")).toBeInTheDocument();
  });

  it("shows a malformed answer as a failure, never as results", async () => {
    respond = () => jsonResponse({ items: "nope" });
    draw();
    type("one");

    expect(await screen.findByText("החיפוש נכשל")).toBeInTheDocument();
  });
});

describe("choosing", () => {
  it("opens the activity that was clicked and closes the list", async () => {
    const opened: string[] = [];
    draw((id) => opened.push(id));
    type("firewall");

    fireEvent.click((await screen.findAllByRole("option"))[1]!);

    expect(opened).toEqual([SYS(2)]);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box()).toHaveValue("firewall"); // the search stays, for the next one
  });

  it("walks the list with the arrow keys and opens the active one with Enter", async () => {
    const opened: string[] = [];
    draw((id) => opened.push(id));
    type("firewall");
    await screen.findAllByRole("option");

    fireEvent.keyDown(box(), { key: "ArrowDown" });
    fireEvent.keyDown(box(), { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(box(), { key: "ArrowUp" });
    fireEvent.keyDown(box(), { key: "Enter" });

    expect(opened).toEqual([SYS(1)]);
  });

  it("opens the first hit with Enter when none is active", async () => {
    const opened: string[] = [];
    draw((id) => opened.push(id));
    type("firewall");
    await screen.findAllByRole("option");

    fireEvent.keyDown(box(), { key: "Enter" });

    expect(opened).toEqual([SYS(1)]);
  });
});

describe("closing and clearing", () => {
  it("closes on Escape, and clears on a second Escape", async () => {
    draw();
    type("firewall");
    await screen.findByRole("listbox");

    fireEvent.keyDown(box(), { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box()).toHaveValue("firewall");

    fireEvent.keyDown(box(), { key: "Escape" });
    expect(box()).toHaveValue("");
  });

  it("closes on a click away and opens again when the box is entered", async () => {
    draw();
    type("firewall");
    await screen.findByRole("listbox");

    fireEvent.pointerDown(screen.getByRole("button", { name: "elsewhere" }));
    expect(screen.queryByRole("listbox")).toBeNull();

    fireEvent.focus(box());
    expect(await screen.findByRole("listbox")).toBeInTheDocument();
  });

  it("clears with its button, at once, and puts the cursor back in the box", async () => {
    draw();
    type("firewall");
    await screen.findByRole("listbox");

    fireEvent.click(screen.getByRole("button", { name: "ניקוי החיפוש" }));

    expect(box()).toHaveValue("");
    expect(screen.getByTestId("address").textContent).toBe("");
    expect(box()).toHaveFocus();
  });
});

describe("the address bar", () => {
  it("starts from the search it was given and shows its results", async () => {
    draw(() => undefined, "firewall data");

    expect(box()).toHaveValue("firewall data");
    fireEvent.focus(box());
    expect(await screen.findByRole("listbox")).toBeInTheDocument();
    expect(searches()).toEqual(["firewall data"]);
  });
});

describe("marking the words", () => {
  it("marks every occurrence of every word, ignoring case", () => {
    expect(highlightSegments("Firewall rules for firewall DATA", ["firewall", "data"])).toEqual([
      { text: "Firewall", hit: true },
      { text: " rules for ", hit: false },
      { text: "firewall", hit: true },
      { text: " ", hit: false },
      { text: "DATA", hit: true },
    ]);
  });

  it("marks inside a word, as the server matches", () => {
    expect(highlightSegments("Firewall", ["ewal"])).toEqual([
      { text: "Fir", hit: false },
      { text: "ewal", hit: true },
      { text: "l", hit: false },
    ]);
  });

  it("looks for the characters as written, not as a pattern", () => {
    expect(highlightSegments("raise to 50% (a_b) [x]", ["50%", "(a_b)", "[x]"])).toEqual([
      { text: "raise to ", hit: false },
      { text: "50%", hit: true },
      { text: " ", hit: false },
      { text: "(a_b)", hit: true },
      { text: " ", hit: false },
      { text: "[x]", hit: true },
    ]);
    expect(highlightSegments("anything", [".*"])).toEqual([{ text: "anything", hit: false }]);
  });

  it("prefers the longer word where two overlap", () => {
    expect(highlightSegments("firewall", ["fire", "firewall"])).toEqual([
      { text: "firewall", hit: true },
    ]);
  });

  it("returns the text unmarked when there is nothing to mark", () => {
    expect(highlightSegments("abc", [])).toEqual([{ text: "abc", hit: false }]);
    expect(highlightSegments("", ["a"])).toEqual([{ text: "", hit: false }]);
  });

  it("splits a query into words as the server does", () => {
    expect(queryWords("  a   b\tc ")).toEqual(["a", "b", "c"]);
    expect(queryWords("   ")).toEqual([]);
  });
});

describe("the answer's shape", () => {
  it("is read field by field", () => {
    const parsed = parseSearch(answer("a b", [hit(1, "T", [])], 1));

    expect(parsed.items[0]).toMatchObject({ sys_id: SYS(1), team: "Network", matches: [] });
    expect(parsed.terms).toEqual(["a", "b"]);
  });

  it.each([
    ["no body", null],
    ["items not a list", { items: 1, terms: [], total: 0, truncated: false, query: "x" }],
    ["no total", { items: [], terms: [], truncated: false, query: "x" }],
    ["no truncated", { items: [], terms: [], total: 0, query: "x" }],
    [
      "a hit without matches",
      { items: [{ sys_id: "a" }], terms: [], total: 1, truncated: false, query: "x" },
    ],
  ])("refuses %s", (_name, body) => {
    expect(() => parseSearch(body)).toThrow(/Malformed coordination response/);
  });
});
