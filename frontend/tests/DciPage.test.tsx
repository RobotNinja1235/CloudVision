/**
 * The DCI page (Phase 20), against a stubbed Phase 19 API.
 *
 * What these pin is the boundary. The backend decides which pairs exist and
 * what state everything is in; the page draws exactly that - no pair the API
 * did not return, no state it did not send, no number it did not measure - and
 * keeps "now" (the topology and the drawer) apart from "then" (the history the
 * shared range selects).
 *
 * Chart internals are never asserted: jsdom does not lay out SVG. Values are
 * read from the accessible tables each chart ships beside it.
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import type { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { API_BASE_URL } from "@/api/client";
import { dciTopologyKey } from "@/api/dci";
import type { DciPairSummary } from "@/types/dci";

const CSS = readFileSync(join(__dirname, "..", "src", "styles", "global.css"), "utf8");

import {
  ALL_FIVE_STATES,
  AT_RISK_PAIR,
  CRITICAL_PAIR,
  DATA_ONLY_PAIR,
  HEALTHY_PAIR,
  PAIRS,
  PARTIAL_PAIR,
  SITES,
  UNKNOWN_PAIR,
  bucket,
  detailFor,
  family,
  history,
  pair,
  source,
  topology,
} from "./dciFixtures";
import { jsonResponse, renderWithProviders } from "./testUtils";

const UI_CONFIG = { timezone: "Asia/Jerusalem", servicenow_base_url: null };

interface StubApi {
  topology: unknown;
  topologyStatus: number;
  details: Map<string, unknown>;
  /** Pair ids whose detail response waits for the gate to open. */
  gates: Map<string, Promise<void>>;
  history: unknown;
  historyStatus: number;
}

let api: StubApi;

function resetApi() {
  api = {
    topology: topology(),
    topologyStatus: 200,
    details: new Map(PAIRS.map((summary) => [summary.id, detailFor(summary)])),
    gates: new Map(),
    history: history(),
    historyStatus: 200,
  };
}

async function routeFetch(input: RequestInfo | URL): Promise<Response> {
  const url = String(input);
  if (url.includes("/ui-config")) return jsonResponse(UI_CONFIG);
  if (url.includes("/dci/topology")) return jsonResponse(api.topology, api.topologyStatus);
  const pairMatch = /\/dci\/pairs\/([^/?#]+)/.exec(url);
  if (pairMatch) {
    const id = decodeURIComponent(pairMatch[1] as string);
    await api.gates.get(id);
    const body = api.details.get(id);
    return body ? jsonResponse(body) : jsonResponse({ detail: "Pair not found" }, 404);
  }
  if (url.includes("/dci/history")) return jsonResponse(api.history, api.historyStatus);
  return jsonResponse({});
}

function calls(fragment: string): string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes(fragment));
}

/** The client of the page under test, so a test can ask for the minute's refresh. */
let client: QueryClient;

async function renderPage() {
  const user = userEvent.setup();
  ({ queryClient: client } = renderWithProviders(<App />, { route: "/dci" }));
  await screen.findByRole("heading", { name: "קווי הDCI", level: 1 });
  return user;
}

/**
 * The page's own refresh, without waiting out the minute. There is no button for
 * it - the page re-reads what CloudVision stored on its own - so a test asks the
 * query client for exactly what the interval would.
 */
async function refreshTopology() {
  await act(async () => {
    await client.invalidateQueries({ queryKey: dciTopologyKey, exact: true });
  });
}

/**
 * The drawer's accessible name. jsdom's name computation puts a space around
 * each `<bdi>` that a browser does not, so the separator is allowed either way;
 * every word of the name is still matched exactly.
 */
function drawerName(siteA: string, siteB: string): RegExp {
  const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`^קווי DCI בין ${escape(siteA)} ל-\\s?${escape(siteB)}$`);
}

async function map() {
  return screen.findByRole("group", { name: "מפת קישורי DCI" });
}

/**
 * The pair tiles. The map holds two kinds of button - a data centre's card and a
 * connection's tile - and only the second is a pair.
 */
async function tiles() {
  return within(await map())
    .getAllByRole("button")
    .filter((button) => button.hasAttribute("data-dci-pair"));
}

function tileFor(summary: DciPairSummary): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-dci-pair="${summary.id}"]`);
  if (!element) throw new Error(`no tile for ${summary.id}`);
  return element;
}

async function openDrawer(user: ReturnType<typeof userEvent.setup>, summary: DciPairSummary) {
  await map();
  await user.click(tileFor(summary));
  return screen.findByRole("dialog", { name: /^קווי DCI בין/ });
}

function cardFor(siteKey: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-dci-site="${siteKey}"]`);
  if (!element) throw new Error(`no card for ${siteKey}`);
  return element;
}

/** Opens a data centre's drawer; its accessible name is the site's own name. */
async function openSite(user: ReturnType<typeof userEvent.setup>, siteKey: string) {
  await map();
  await user.click(within(cardFor(siteKey)).getByRole("button"));
  const name = SITES.find((site) => site.key === siteKey)?.display_name ?? siteKey;
  return screen.findByRole("dialog", { name });
}

/** The value beside a label in a drawer's facts list. */
function fact(scope: HTMLElement, label: string): string | null {
  return within(scope).getByText(label, { selector: "dt" }).nextElementSibling?.textContent ?? null;
}

/** A connection's row in a site drawer. */
function connection(scope: HTMLElement, summary: DciPairSummary): HTMLElement {
  const button = scope.querySelector(`[data-dci-pair-open="${summary.id}"]`);
  const row = button?.closest("li");
  if (!(row instanceof HTMLElement)) throw new Error(`no connection row for ${summary.id}`);
  return row;
}

/** Every file under a directory, recursively. */
function sources(directory: string): string[] {
  return readdirSync(directory).flatMap((entry) => {
    const path = join(directory, entry);
    return statSync(path).isDirectory() ? sources(path) : [path];
  });
}

/** Six real pairs: every template drawn. Test data only. */
function allSixPairs(): DciPairSummary[] {
  const keys = SITES.map((site) => site.key);
  return keys.flatMap((a, i) =>
    keys
      .slice(i + 1)
      .map((b, j) =>
        pair(`${i}${j}`.padEnd(16, "0"), a, b, family(1), family(1), "HEALTHY", "all_lines_up"),
      ),
  );
}

beforeEach(() => {
  resetApi();
  vi.stubGlobal("fetch", vi.fn(routeFetch));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the page", () => {
  it("replaces the placeholder inside the shared shell", async () => {
    await renderPage();

    expect(screen.getByRole("banner", { name: "כותרת CloudVision" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "מסנן טווח זמן" })).toBeInTheDocument();
    expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
  });

  it("opens with a plain title and a one-line description, and no statistics header", async () => {
    await renderPage();

    expect(screen.getByRole("heading", { name: "קווי הDCI", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("ניטור קווי הDCI בין חוות השרתים")).toBeInTheDocument();
    // The picture above the history is always now, so it has no filter and the
    // page has no band to hold one: the only filters on it are the history's own.
    expect(screen.queryByText("סקירת DCI")).not.toBeInTheDocument();
    expect(screen.getAllByTestId("stats-filters")).toHaveLength(1);
  });

  it("keeps the range and scope filters beside the history heading", async () => {
    await renderPage();
    await map();

    const heading = screen.getByRole("heading", { name: "היסטוריה בטווח שנבחר" });
    const header = heading.closest("header") as HTMLElement;
    expect(within(header).getByTestId("stats-filters")).toBeInTheDocument();
    expect(within(header).getByLabelText("טווח זמן")).toBeInTheDocument();
    expect(within(header).getByLabelText("היקף ההיסטוריה")).toBeInTheDocument();

    // And not beside the topology: nothing there is read over a range.
    const topologySection = screen
      .getByRole("heading", { name: "טופולוגיית DCI" })
      .closest("section") as HTMLElement;
    expect(within(topologySection).queryByTestId("stats-filters")).not.toBeInTheDocument();
    expect(within(topologySection).queryByLabelText("טווח זמן")).not.toBeInTheDocument();
  });

  it("does not bring back the removed overview blocks", async () => {
    await renderPage();
    await map();

    for (const removed of [
      "קיבולת כוללת",
      "ניצול ממוצע",
      "אתרים פעילים",
      "קישורים פעילים",
      "זמן השהייה ממוצע",
      "בריאות DCI",
      "סיכום קישורים",
      "התראות פעילות",
    ]) {
      expect(screen.queryByText(new RegExp(removed))).not.toBeInTheDocument();
    }
  });

  it("talks to the CloudVision API only, never to Grafana", async () => {
    const user = await renderPage();
    await openDrawer(user, PARTIAL_PAIR);
    await screen.findByText("נפילות קווים בטווח");

    const urls = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
    expect(urls.length).toBeGreaterThan(0);
    for (const url of urls) {
      expect(url.startsWith(API_BASE_URL)).toBe(true);
      expect(url.toLowerCase()).not.toContain("grafana");
    }
  });
});

describe("a sparse topology", () => {
  it("draws a card per returned site and a tile per returned pair", async () => {
    await renderPage();
    const group = await map();

    for (const site of SITES) {
      expect(within(group).getByRole("heading", { name: site.display_name })).toBeInTheDocument();
    }
    expect(await tiles()).toHaveLength(PAIRS.length);
    expect(group.querySelectorAll("[data-dci-link]")).toHaveLength(PAIRS.length);
  });

  it("draws nothing at all between two sites with no line", async () => {
    await renderPage();
    const names = (await tiles()).map((tile) => tile.getAttribute("aria-label") ?? "");

    // North and west share no circuit in the fixture.
    expect(names.some((name) => name.includes("מרכז צפון") && name.includes("West DC"))).toBe(
      false,
    );
    expect(names.some((name) => /\b0 קווים/.test(name))).toBe(false);
  });

  it.each([0, 1, 2, 3, 4, 5, 6])("renders exactly %i tiles for %i real pairs", async (count) => {
    api.topology = topology({ pairs: allSixPairs().slice(0, count) });
    await renderPage();
    const group = await map();

    expect(group.querySelectorAll("button[data-dci-pair]")).toHaveLength(count);
    expect(group.querySelectorAll("[data-dci-link]")).toHaveLength(count);
    // The four data centres are always there, with or without a line between them.
    expect(group.querySelectorAll("[data-dci-site]")).toHaveLength(4);
  });

  it("explains a topology whose four sites have no line between them", async () => {
    api.topology = topology({ pairs: [] });
    await renderPage();

    expect(await screen.findByText(/המקור אינו מדווח אף קו DCI בין האתרים/)).toBeInTheDocument();
    expect(within(await map()).getAllByRole("heading", { level: 3 })).toHaveLength(4);
  });

  it("counts each site's real circuits from the pairs the API returned", async () => {
    await renderPage();
    const east = (await map()).querySelector<HTMLElement>('[data-dci-site="site-east"]');

    // East ends three pairs: 4 + 4 + 3 circuits, three of them down.
    expect(within(east as HTMLElement).getByText("3 קישורים · 11 קווים")).toBeInTheDocument();
    expect(within(east as HTMLElement).getByText(/3 למטה/)).toBeInTheDocument();
  });
});

describe("pair tiles", () => {
  it("fills the whole tile with the state the backend sent", async () => {
    api.topology = topology({ pairs: ALL_FIVE_STATES });
    await renderPage();
    await map();

    const expected: [DciPairSummary, string, string][] = [
      [HEALTHY_PAIR, "dci-tile--healthy", "תקין"],
      [PARTIAL_PAIR, "dci-tile--partial", "חלקי"],
      [AT_RISK_PAIR, "dci-tile--at-risk", "בסיכון"],
      [CRITICAL_PAIR, "dci-tile--critical", "השבתה"],
      [UNKNOWN_PAIR, "dci-tile--unknown", "לא ידוע"],
    ];
    for (const [summary, className, word] of expected) {
      const tile = tileFor(summary);
      expect(tile).toHaveClass("dci-tile", className);
      expect(within(tile).getByText(word)).toBeInTheDocument();
    }
  });

  it("calls an outage an outage, and never 'critical'", async () => {
    api.topology = topology({ pairs: ALL_FIVE_STATES });
    await renderPage();
    await map();

    expect(document.body).not.toHaveTextContent("קריטי");
    const legend = screen.getByRole("list", { name: "מקרא מצבי הקישורים" });
    expect(within(legend).getAllByRole("listitem")).toHaveLength(5);
    expect(within(legend).getByText("השבתה")).toBeInTheDocument();
    expect(within(legend).getByText("בסיכון")).toBeInTheDocument();
  });

  it("says how many lines of each family are left, toned by that family's own state", async () => {
    api.topology = topology({ pairs: ALL_FIVE_STATES });
    await renderPage();
    await map();

    const ratio = (summary: DciPairSummary, text: string) =>
      within(tileFor(summary)).getByText(text).closest(".dci-ratio");

    expect(ratio(HEALTHY_PAIR, "DATA 2/2")).toHaveClass("dci-ratio--up");
    expect(ratio(PARTIAL_PAIR, "DATA 2/3")).toHaveClass("dci-ratio--partial");
    expect(ratio(PARTIAL_PAIR, "OOB 1/1")).toHaveClass("dci-ratio--up");
    // One line left of three: the redundancy is gone, and the tile says so.
    expect(ratio(AT_RISK_PAIR, "DATA 1/3")).toHaveClass("dci-ratio--at-risk");
    expect(ratio(CRITICAL_PAIR, "DATA 0/2")).toHaveClass("dci-ratio--down");
    expect(ratio(UNKNOWN_PAIR, "DATA 1/2")).toHaveClass("dci-ratio--unknown");
  });

  it("does not draw a ratio for a family the pair does not have", async () => {
    await renderPage();
    await map();

    const tile = tileFor(DATA_ONLY_PAIR);
    expect(within(tile).getByText("DATA 3/3")).toBeInTheDocument();
    expect(within(tile).queryByText(/OOB/)).not.toBeInTheDocument();
    expect(within(tile).queryByText(/0\/0/)).not.toBeInTheDocument();
  });

  it("names state, lines, what is left and exceptions for assistive technology", async () => {
    await renderPage();

    expect(
      await screen.findByRole("button", {
        name: "DC East-01 ל-מרכז דרום (גיבוי): חלקי, 4 קווים, DATA: 2 מתוך 3 פעילים, OOB: 1 מתוך 1 פעילים, 1 למטה",
      }),
    ).toBeInTheDocument();
    expect(tileFor(CRITICAL_PAIR).getAttribute("aria-label")).toBe(
      "DC East-01 ל-West DC: השבתה, 3 קווים, DATA: 0 מתוך 2 פעילים, OOB: 1 מתוך 1 פעילים, 2 למטה",
    );
    expect(tileFor(UNKNOWN_PAIR).getAttribute("aria-label")).toContain("נתונים לא עדכניים");
  });

  it("uses the backend's state even where the counts might suggest another", async () => {
    // Every line up, and the backend says CRITICAL: the page draws CRITICAL.
    const odd = pair(
      HEALTHY_PAIR.id,
      "site-east",
      "site-north",
      family(2),
      family(2),
      "CRITICAL",
      "all_families_down",
    );
    api.topology = topology({ pairs: [odd] });
    await renderPage();
    await map();

    expect(tileFor(odd)).toHaveClass("dci-tile--critical");
  });

  it("shows a measured zero, and never a zero for a missing measurement", async () => {
    const measured = pair(
      HEALTHY_PAIR.id,
      "site-east",
      "site-north",
      family(2),
      family(2),
      "HEALTHY",
      "all_lines_up",
      {
        throughput: { value: 0, unit: "bps" },
      },
    );
    api.topology = topology({ pairs: [measured, PARTIAL_PAIR] });
    await renderPage();
    await map();

    expect(within(tileFor(measured)).getByText("0 bps")).toBeInTheDocument();
    expect(within(tileFor(PARTIAL_PAIR)).queryByText(/bps|ms|\b0\b/)).not.toBeInTheDocument();
  });
});

describe("the pair drawer", () => {
  it("lists every line of the selected pair, grouped by family", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);

    expect(dialog).toHaveAccessibleName(drawerName("DC East-01", "מרכז דרום (גיבוי)"));
    const data = await within(dialog).findByRole("region", { name: "קווי DATA" });
    const oob = within(dialog).getByRole("region", { name: "קווי OOB" });
    expect(within(data).getAllByRole("listitem")).toHaveLength(3);
    expect(within(oob).getAllByRole("listitem")).toHaveLength(1);
    expect(within(data).getByText("DATA-03").closest("li")).toHaveClass("dci-line--down");
    expect(tileFor(PARTIAL_PAIR)).toHaveAttribute("aria-expanded", "true");
  });

  it("says how many lines of each family are left", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);

    expect(fact(dialog, "קווים")).toBe("4");
    expect(fact(dialog, "DATA פעילים")).toBe("2/3");
    expect(fact(dialog, "OOB פעילים")).toBe("1/1");
    const data = await within(dialog).findByRole("region", { name: "קווי DATA" });
    expect(data.querySelector(".dci-family__chip")).toHaveClass("dci-family__chip--partial");
  });

  it("says since when a line is down, and nothing about how it flapped before", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);
    const data = await within(dialog).findByRole("region", { name: "קווי DATA" });

    // 08:55:00Z is 11:55 in the application zone, and the answer was written 5.5
    // minutes later: the one fact an operator acts on, and where the story ends.
    const fallen = within(data).getByText("DATA-03").closest("li") as HTMLElement;
    expect(within(fallen).getByText("ירד ב-01/10 11:55")).toBeInTheDocument();
    expect(fallen).toHaveTextContent("לפני 5 דק׳");
    expect(within(data).getByText("DATA-01").closest("li")).not.toHaveTextContent("ירד ב-");
    expect(within(dialog).queryByText(/שינוי אחרון/)).not.toBeInTheDocument();
  });

  it("does not call a first sighting a fall", async () => {
    const unconfirmed: DciPairSummary = {
      ...PARTIAL_PAIR,
      down_lines: PARTIAL_PAIR.down_lines.map((line) => ({ ...line, since_confirmed: false })),
    };
    api.topology = topology({
      pairs: PAIRS.map((item) => (item === PARTIAL_PAIR ? unconfirmed : item)),
    });
    api.details.set(unconfirmed.id, detailFor(unconfirmed));
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);
    const data = await within(dialog).findByRole("region", { name: "קווי DATA" });

    const fallen = within(data).getByText("DATA-03").closest("li") as HTMLElement;
    expect(fallen).toHaveTextContent("נצפה לראשונה למטה");
    expect(fallen.querySelector(".dci-line__fell")).toHaveAttribute(
      "title",
      expect.stringContaining("אין תצפית קודמת שבה היה למעלה"),
    );
  });

  it("moves focus into the drawer, and back to the tile on Escape", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);

    await waitFor(() => expect(within(dialog).getByRole("heading", { level: 2 })).toHaveFocus());
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => expect(tileFor(PARTIAL_PAIR)).toHaveFocus());
  });

  it("closes from its close button, and from its tile", async () => {
    const user = await renderPage();
    await openDrawer(user, HEALTHY_PAIR);
    await user.click(screen.getByRole("button", { name: "סגירת פרטי הקישור" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await openDrawer(user, HEALTHY_PAIR);
    await user.click(tileFor(HEALTHY_PAIR));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("treats a family with no lines as absent, not down", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, DATA_ONLY_PAIR);

    expect(await within(dialog).findByText(/אין לזוג הזה קווי OOB/)).toBeInTheDocument();
    expect(within(dialog).queryByText("למטה")).not.toBeInTheDocument();
  });

  it("says why a line is UNKNOWN", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, UNKNOWN_PAIR);

    expect(await within(dialog).findByText(/הדיווח האחרון ישן מסף העדכניות/)).toBeInTheDocument();
  });

  it("does not claim the source said 'unknown' when two directions disagreed", async () => {
    /*
     * Seen live: one of the two rows that describe a circuit was edited in the
     * source and the other was not. Phase 19 maps the disagreement to UNKNOWN
     * and reports it with the same reason as an unrecognised value, so the
     * page cannot tell the two apart - and "the source reported unknown" sent
     * an operator looking for a status that nobody had written. The wording
     * names the possibilities instead of asserting one.
     */
    const lines = detailFor(UNKNOWN_PAIR).lines.map((line) =>
      line.state === "UNKNOWN"
        ? {
            ...line,
            reported_state: "UNKNOWN" as const,
            unknown_reason: "reported_unknown" as const,
            is_stale: false,
            observed_at: "2026-10-01T09:00:00Z",
            age_seconds: 30,
          }
        : line,
    );
    api.details.set(UNKNOWN_PAIR.id, detailFor(UNKNOWN_PAIR, { lines }));
    const user = await renderPage();
    const dialog = await openDrawer(user, UNKNOWN_PAIR);

    expect(
      await within(dialog).findByText(/ששני כיווני הקו מדווחים מצבים שונים/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/המקור דיווח מצב לא ידוע/)).not.toBeInTheDocument();
    // "last reported: unknown" would repeat the state it explains.
    expect(within(dialog).queryByText(/דיווח אחרון: לא ידוע/)).not.toBeInTheDocument();
  });

  it("shows the pair that was chosen last, whatever answers last", async () => {
    let release = () => {};
    api.gates.set(
      PARTIAL_PAIR.id,
      new Promise<void>((resolve) => {
        release = resolve;
      }),
    );
    const user = await renderPage();
    await openDrawer(user, PARTIAL_PAIR);
    await user.click(tileFor(HEALTHY_PAIR));

    const dialog = await screen.findByRole("dialog", {
      name: drawerName("DC East-01", "מרכז צפון"),
    });
    await within(dialog).findByRole("region", { name: "קווי DATA" });
    release();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(screen.getByRole("dialog")).toHaveAccessibleName(drawerName("DC East-01", "מרכז צפון"));
    expect(within(screen.getByRole("dialog")).queryByText(/למטה/)).not.toBeInTheDocument();
  });

  it("closes and says why when the pair leaves the topology", async () => {
    const user = await renderPage();
    await openDrawer(user, HEALTHY_PAIR);

    api.topology = topology({ pairs: PAIRS.filter((item) => item !== HEALTHY_PAIR) });
    await refreshTopology();

    expect(
      await screen.findByText(/אינו מופיע עוד בטופולוגיה הנוכחית, ולכן פרטיו נסגרו/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // Gone is not down: nothing turned red on the way out.
    expect(document.querySelector(`[data-dci-pair="${HEALTHY_PAIR.id}"]`)).toBeNull();
  });

  it("reports a pair the server no longer knows", async () => {
    api.details.delete(CRITICAL_PAIR.id);
    const user = await renderPage();
    const dialog = await openDrawer(user, CRITICAL_PAIR);

    expect(await within(dialog).findByText(/אינו קיים עוד בטופולוגיה הנוכחית/)).toBeInTheDocument();
  });

  it("refuses a detail that contradicts the topology of the same publication", async () => {
    const smaller = pair(
      PARTIAL_PAIR.id,
      "site-east",
      "site-south",
      family(1, 1),
      family(1),
      "AT_RISK",
      "data_family_last_line",
    );
    api.details.set(PARTIAL_PAIR.id, detailFor(smaller));
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);

    expect(
      await within(dialog).findByText(/אינם תואמים את הטופולוגיה של אותו פרסום/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole("region", { name: "קווי DATA" })).not.toBeInTheDocument();
  });

  it("refetches the topology once when the detail describes a newer publication", async () => {
    api.details.set(
      HEALTHY_PAIR.id,
      detailFor(HEALTHY_PAIR, { source: source({ published_run_id: 101 }) }),
    );
    const user = await renderPage();
    await openDrawer(user, HEALTHY_PAIR);

    await waitFor(() => expect(calls("/dci/topology")).toHaveLength(2));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls("/dci/topology")).toHaveLength(2);
  });

  it("says the source reports no measurements, and never shows one as zero", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, PARTIAL_PAIR);

    expect(
      await within(dialog).findByText(/אינו מדווח קיבולת, תעבורה, ניצול או השהייה/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/\b0 (bps|ms)/)).not.toBeInTheDocument();
  });

  it("marks a reported metric that one line lacks as unavailable", async () => {
    api.topology = topology({ available_metrics: ["throughput"] });
    const user = await renderPage();
    const dialog = await openDrawer(user, HEALTHY_PAIR);

    const rows = await within(dialog).findAllByText("תעבורה: לא זמין");
    expect(rows).toHaveLength(HEALTHY_PAIR.line_count);
  });
});

describe("source state", () => {
  it("says when the published data is stale", async () => {
    api.topology = {
      ...topology(),
      source: source({ is_stale: true, age_seconds: 1500, published_at: "2026-10-01T08:35:30Z" }),
    };
    await renderPage();

    expect(await screen.findByText(/הנתונים אינם עדכניים/)).toBeInTheDocument();
  });

  it("says when the source is not configured", async () => {
    api.topology = { ...topology({ pairs: [] }), source: source({ configured: false }) };
    await renderPage();

    expect(await screen.findByText(/מקור ה-DCI אינו מוגדר בשרת/)).toBeInTheDocument();
  });

  it("reports a failed attempt that left older, still fresh data on screen", async () => {
    api.topology = {
      ...topology(),
      source: source({
        last_attempt: {
          run_id: 101,
          status: "failed",
          started_at: "2026-10-01T09:05:00Z",
          finished_at: "2026-10-01T09:05:02Z",
          error_kind: "timeout",
        },
      }),
    };
    await renderPage();

    expect(
      await screen.findByText(/הניסיון האחרון לקרוא את המקור נכשל: Grafana לא ענה בזמן/),
    ).toBeInTheDocument();
  });

  it.each([
    [3, SITES.slice(0, 3), [HEALTHY_PAIR, PARTIAL_PAIR, UNKNOWN_PAIR]],
    [5, [...SITES, { key: "site-extra", display_name: "Extra DC" }], PAIRS],
  ])(
    "shows %i sites as reported, as a list, without inventing or hiding one",
    async (count, sites, pairs) => {
      api.topology = topology({ sites, pairs });
      await renderPage();

      expect(
        await screen.findByText(new RegExp(`המקור מדווח ${count} אתרים, והמערכת מוגדרת לצפות ל-4`)),
      ).toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "מפת קישורי DCI" })).not.toBeInTheDocument();
      expect(
        within(screen.getByRole("list", { name: "אתרים" })).getAllByRole("listitem"),
      ).toHaveLength(count);
      expect(screen.getByRole("button", { name: /מפה/ })).toBeDisabled();
    },
  );

  it("keeps the last topology when a refresh fails, and says so", async () => {
    await renderPage();
    await map();

    api.topologyStatus = 403;
    await refreshTopology();

    expect(await screen.findByText(/הרענון האחרון נכשל/)).toBeInTheDocument();
    expect(await tiles()).toHaveLength(PAIRS.length);
  });

  it("shows an error, not an empty map, when the topology cannot load", async () => {
    api.topologyStatus = 403;
    await renderPage();

    expect(await screen.findByText("לא הצלחתי לטעון את טופולוגיית ה-DCI.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "מפת קישורי DCI" })).not.toBeInTheDocument();
    expect(screen.queryByText(/אין אף קו/)).not.toBeInTheDocument();
    // The history does not depend on the topology and still answers.
    expect(await screen.findByText("נפילות קווים בטווח")).toBeInTheDocument();
  });

  it("refuses a topology that contradicts itself", async () => {
    api.topology = topology({ pairs: [{ ...HEALTHY_PAIR, line_count: 7 }] });
    await renderPage();

    expect(await screen.findByText(/נתוני הטופולוגיה שהתקבלו סותרים את עצמם/)).toBeInTheDocument();
  });
});

describe("the source's age", () => {
  /*
   * Seen live: a card beside the title said the page refreshes every minute and
   * "checked at 00:55", beside a source last read at 00:53. It read as "the
   * source was asked a minute ago" - when the server reads Grafana on its own
   * schedule and the page only re-reads what the server stored. The card and its
   * button are gone; how old the source's reading is gets said once, under the
   * topology it describes.
   */
  it("has no refresh card and no refresh button", async () => {
    await renderPage();
    await map();

    expect(screen.queryByRole("button", { name: "רענון" })).not.toBeInTheDocument();
    for (const gone of [/רענון אוטומטי/, /נבדק ב-/, /הדף מתרענן/, /נתוני Grafana מ-/]) {
      expect(screen.queryByText(gone)).not.toBeInTheDocument();
    }
  });

  it("says when the source was last read, under the topology it describes", async () => {
    await renderPage();

    // Published at 09:00:00Z, which is 12:00:00 in the application zone.
    const meta = await screen.findByText(/פרסום אחרון מהמקור:/);
    expect(meta).toHaveTextContent("פרסום אחרון מהמקור: 12:00:00 (לפני פחות מדקה)");
    const section = meta.closest("section") as HTMLElement;
    expect(within(section).getByRole("heading", { name: "טופולוגיית DCI" })).toBeInTheDocument();
  });

  it("says plainly that no Grafana reading has been published yet", async () => {
    api.topology = {
      ...topology({ pairs: [] }),
      source: source({ published_at: null, published_run_id: null, is_stale: true }),
    };
    await renderPage();

    expect(await screen.findByText("טרם התקבל פרסום מהמקור")).toBeInTheDocument();
  });

  it("refreshes from CloudVision only: the page's own refresh never reaches the source", async () => {
    await renderPage();
    await map();
    const before = vi.mocked(fetch).mock.calls.length;

    await refreshTopology();
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(before));

    const added = vi
      .mocked(fetch)
      .mock.calls.slice(before)
      .map(([url]) => String(url));
    expect(added.length).toBeGreaterThan(0);
    for (const url of added) {
      expect(url.startsWith(API_BASE_URL)).toBe(true);
      expect(url.toLowerCase()).not.toContain("grafana");
    }
  });
});

describe("the site drawer", () => {
  it("opens from a site card and says what is known about that data centre", async () => {
    const user = await renderPage();
    const dialog = await openSite(user, "site-east");

    expect(dialog).toHaveAttribute("aria-modal", "false");
    expect(cardFor("site-east")).toHaveClass("dci-site--selected");
    expect(within(cardFor("site-east")).getByRole("button")).toHaveAttribute(
      "aria-expanded",
      "true",
    );

    // East ends three connections - an outage, a partial one and a healthy one -
    // and the worst of them is the site's state.
    const summary = dialog.querySelector(".dci-drawer__summary") as HTMLElement;
    expect(summary).toHaveClass("dci-drawer__summary--critical");
    expect(within(summary).getByText("השבתה")).toBeInTheDocument();
    expect(fact(dialog, "קישורים")).toBe("3");
    expect(fact(dialog, "קווים")).toBe("11");
    expect(fact(dialog, "קווים שלמטה")).toBe("3");
    expect(summary).toHaveTextContent("פרסום אחרון מהמקור: 12:00 (לפני פחות מדקה)");
  });

  it("lists the connections worst first, with what is left and the lines that are down", async () => {
    const user = await renderPage();
    const dialog = await openSite(user, "site-east");

    const region = within(dialog).getByRole("region", { name: "קישורים של האתר" });
    const order = Array.from(region.querySelectorAll("[data-dci-pair-open]")).map((button) =>
      button.getAttribute("data-dci-pair-open"),
    );
    expect(order).toEqual([CRITICAL_PAIR.id, PARTIAL_PAIR.id, HEALTHY_PAIR.id]);

    const outage = connection(region, CRITICAL_PAIR);
    expect(outage).toHaveClass("dci-connection--critical");
    expect(within(outage).getByText("DATA 0/2")).toBeInTheDocument();
    // Each line that is down, with the one time worth knowing: when it fell.
    const down = within(outage).getByRole("list", { name: "קווים שלמטה" });
    expect(within(down).getAllByRole("listitem")).toHaveLength(2);
    expect(within(down).getAllByText("ירד ב-01/10 11:55")).toHaveLength(2);
    // A connection with nothing down lists nothing.
    expect(
      within(connection(region, HEALTHY_PAIR)).queryByRole("list", { name: "קווים שלמטה" }),
    ).not.toBeInTheDocument();
  });

  it("opens a connection's own drawer from there, one drawer at a time", async () => {
    const user = await renderPage();
    const site = await openSite(user, "site-east");

    await user.click(
      site.querySelector(`[data-dci-pair-open="${PARTIAL_PAIR.id}"]`) as HTMLElement,
    );

    expect(
      await screen.findByRole("dialog", { name: drawerName("DC East-01", "מרכז דרום (גיבוי)") }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(cardFor("site-east")).not.toHaveClass("dci-site--selected");
  });

  it("gives way to a pair's drawer, and takes its place when a card is chosen", async () => {
    const user = await renderPage();
    await openDrawer(user, PARTIAL_PAIR);

    await user.click(within(cardFor("site-north")).getByRole("button"));

    expect(await screen.findByRole("dialog", { name: "מרכז צפון" })).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(tileFor(PARTIAL_PAIR)).toHaveAttribute("aria-expanded", "false");
  });

  it("switches to another site without closing in between", async () => {
    const user = await renderPage();
    await openSite(user, "site-east");

    await user.click(within(cardFor("site-west")).getByRole("button"));

    const dialog = await screen.findByRole("dialog", { name: "West DC" });
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(fact(dialog, "קישורים")).toBe("2");
    expect(cardFor("site-east")).not.toHaveClass("dci-site--selected");
  });

  it("closes from its close button and from its own card", async () => {
    const user = await renderPage();
    await openSite(user, "site-east");
    await user.click(screen.getByRole("button", { name: "סגירת פרטי האתר" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await openSite(user, "site-east");
    await user.click(within(cardFor("site-east")).getByRole("button"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("moves focus into the drawer, and back to the card on Escape", async () => {
    const user = await renderPage();
    const dialog = await openSite(user, "site-east");

    await waitFor(() => expect(within(dialog).getByRole("heading", { level: 2 })).toHaveFocus());
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => expect(within(cardFor("site-east")).getByRole("button")).toHaveFocus());
  });

  it("tones each card by the worst connection that ends there", async () => {
    api.topology = topology({ pairs: ALL_FIVE_STATES });
    await renderPage();
    await map();

    // east: healthy, partial, outage. north: healthy, unknown. south: partial,
    // unknown, at risk. west: outage, at risk.
    expect(cardFor("site-east")).toHaveClass("dci-site--critical");
    expect(cardFor("site-north")).toHaveClass("dci-site--unknown");
    expect(cardFor("site-south")).toHaveClass("dci-site--at-risk");
    expect(cardFor("site-west")).toHaveClass("dci-site--critical");
  });

  it("does not call a data centre with no line healthy", async () => {
    api.topology = topology({ pairs: [] });
    const user = await renderPage();
    await map();

    expect(cardFor("site-west").className).not.toMatch(
      /dci-site--(healthy|partial|at-risk|critical|unknown)/,
    );
    const dialog = await openSite(user, "site-west");
    expect(
      await within(dialog).findByText(/אין כרגע אף קו DCI שמסתיים באתר הזה/),
    ).toBeInTheDocument();
    expect(dialog.querySelector(".dci-drawer__summary")).toBeNull();
    expect(within(dialog).queryByText("תקין")).not.toBeInTheDocument();
  });

  it("closes and says why when the site leaves the topology", async () => {
    const user = await renderPage();
    await openSite(user, "site-west");

    api.topology = topology({
      sites: SITES.slice(0, 3),
      pairs: [HEALTHY_PAIR, PARTIAL_PAIR, UNKNOWN_PAIR],
    });
    await refreshTopology();

    expect(
      await screen.findByText("האתר שנבחר אינו מופיע עוד בטופולוגיה הנוכחית, ולכן פרטיו נסגרו."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("history", () => {
  it("asks for the shared range, and a new range reaches only the history", async () => {
    const user = await renderPage();
    await waitFor(() => expect(calls("/dci/history")).toHaveLength(1));
    const first = new URL(calls("/dci/history")[0] as string);
    expect(first.searchParams.get("timezone")).toBe("Asia/Jerusalem");
    expect(first.searchParams.get("from")).toBeTruthy();
    expect(first.searchParams.get("to")).toBeTruthy();
    expect(first.searchParams.has("pair")).toBe(false);
    const topologyCalls = calls("/dci/topology").length;

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");

    await waitFor(() => expect(calls("/dci/history")).toHaveLength(2));
    const second = new URL(calls("/dci/history")[1] as string);
    expect(second.searchParams.get("from")).not.toBe(first.searchParams.get("from"));
    expect(calls("/dci/topology")).toHaveLength(topologyCalls);
  });

  it("scopes the history to one pair", async () => {
    const user = await renderPage();
    await map();

    await user.selectOptions(screen.getByLabelText("היקף ההיסטוריה"), PARTIAL_PAIR.id);

    await waitFor(() => expect(calls(`pair=${PARTIAL_PAIR.id}`)).toHaveLength(1));
    const heading = screen.getByRole("heading", { name: "היסטוריה בטווח שנבחר" });
    expect(heading.closest("section")).toHaveTextContent("DC East-01 ל-מרכז דרום (גיבוי)");
  });

  it("opens a pair's history from its drawer", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, CRITICAL_PAIR);

    await user.click(within(dialog).getByRole("button", { name: "הצגת ההיסטוריה של הקישור הזה" }));

    await waitFor(() => expect(calls(`pair=${CRITICAL_PAIR.id}`)).toHaveLength(1));
    expect(screen.getByLabelText("היקף ההיסטוריה")).toHaveValue(CRITICAL_PAIR.id);
  });

  it("says when the range is longer than the history serves", async () => {
    api.historyStatus = 422;
    api.history = { detail: "the history range may be at most 93 days" };
    await renderPage();

    expect(await screen.findByText(/מוגשת לטווח של עד 93 ימים/)).toBeInTheDocument();
  });

  it("keeps a period without observations apart from a quiet one", async () => {
    await renderPage();

    expect(await screen.findByText(/יום אחד בטווח ללא אף תצפית/)).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "קווים שנצפו למטה" });
    expect(within(table).getByText("אין תצפיות")).toBeInTheDocument();
    expect(within(table).getByRole("cell", { name: "3" })).toBeInTheDocument();
  });

  it("says so when the range holds no observation at all", async () => {
    api.history = history({
      series: [bucket("2026-09-29T21:00:00Z", "2026-09-30T21:00:00Z")],
      outages: [],
    });
    await renderPage();

    await waitFor(() => expect(screen.getAllByText("אין תצפיות DCI בטווח שנבחר.")).toHaveLength(3));
  });

  it("explains every outage from its evidence", async () => {
    await renderPage();
    const table = await screen.findByRole("table", { name: "נפילות קווים בטווח שנבחר" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(3);

    const [carried, recovered, open] = rows as [HTMLElement, HTMLElement, HTMLElement];
    expect(carried).toHaveTextContent("לפני תחילת הטווח");
    expect(carried).toHaveTextContent("אין עדות מעבר לכך אחרי");
    expect(carried).toHaveTextContent("קישור שאינו בטופולוגיה הנוכחית");

    expect(recovered).toHaveTextContent("מאומת");
    expect(recovered).toHaveTextContent("חזר לפעולה");
    expect(recovered).toHaveTextContent("בין 5 דק׳ ל-15 דק׳");
    // The pair is drawn, not written: each name in its own element with the
    // circuit between them, so the names are what the row says.
    expect(recovered).toHaveTextContent("DC East-01");
    expect(recovered).toHaveTextContent("מרכז דרום (גיבוי)");
    expect(recovered).not.toHaveTextContent("↔");

    expect(open).toHaveTextContent("נצפה לראשונה");
    expect(open).toHaveTextContent("עדיין למטה בסוף הטווח");
    expect(open).toHaveTextContent("לא ידוע");
    expect(open).toHaveTextContent("פער אחד בתצפית");
  });

  it("marks a truncated outage list without shrinking the totals", async () => {
    api.history = history({ outages_truncated: true });
    await renderPage();

    expect(await screen.findByText(/הרשימה חלקית: מוצגות 3 נפילות/)).toBeInTheDocument();
  });

  it("names the metrics the source does not report", async () => {
    await renderPage();
    const card = await screen.findByRole("region", { name: "מדדים שהמקור אינו מדווח" });

    for (const name of ["קיבולת", "תעבורה", "ניצול", "השהייה"]) {
      expect(within(card).getByText(name)).toBeInTheDocument();
    }
  });
});

describe("the list view", () => {
  async function openList() {
    const user = await renderPage();
    await map();
    await user.click(screen.getByRole("button", { name: /רשימה/ }));
    return user;
  }

  it("offers the same pairs as a table and opens the same drawer", async () => {
    const user = await openList();
    const table = screen.getByRole("table", { name: "קישורי DCI במצב הנוכחי" });
    expect(within(table).getAllByRole("row").slice(1)).toHaveLength(PAIRS.length);

    await user.click(
      within(table).getByRole("button", { name: /^DC East-01 ל-מרכז דרום \(גיבוי\): חלקי/ }),
    );
    expect(
      await screen.findByRole("dialog", { name: drawerName("DC East-01", "מרכז דרום (גיבוי)") }),
    ).toBeInTheDocument();
  });

  it("puts the worst connection first and shows what is left of each family", async () => {
    await openList();
    const table = screen.getByRole("table", { name: "קישורי DCI במצב הנוכחי" });
    const rows = within(table).getAllByRole("row").slice(1);

    expect(rows[0]).toHaveTextContent("השבתה");
    const partial = within(table)
      .getByRole("button", { name: /^DC East-01 ל-מרכז דרום \(גיבוי\)/ })
      .closest("tr") as HTMLElement;
    expect(within(partial).getByText("2/3")).toBeInTheDocument();
    expect(within(partial).getByText("1/1")).toBeInTheDocument();
    // The data-only pair has no OOB family, and a dash is not a failure.
    const dataOnly = within(table)
      .getByRole("button", { name: /^מרכז דרום \(גיבוי\) ל-West DC/ })
      .closest("tr") as HTMLElement;
    expect(within(dataOnly).getByText("3/3")).toBeInTheDocument();
    expect(within(dataOnly).getByText("—")).toBeInTheDocument();
  });

  it("opens a data centre's drawer from the site list", async () => {
    const user = await openList();

    await user.click(
      within(screen.getByRole("list", { name: "אתרים" })).getByRole("button", {
        name: "DC East-01",
      }),
    );

    const dialog = await screen.findByRole("dialog", { name: "DC East-01" });
    expect(fact(dialog, "קישורים")).toBe("3");
  });
});

describe("history over hours", () => {
  /** The history request the page sent last, parsed. */
  function lastHistory(): URLSearchParams {
    const urls = calls("/dci/history");
    return new URL(urls[urls.length - 1] as string).searchParams;
  }

  it("offers the hour presets first, and offers them nowhere else", async () => {
    await renderPage();

    const labels = within(screen.getByLabelText("טווח זמן"))
      .getAllByRole("option")
      .map((option) => option.textContent);

    expect(labels.slice(0, 3)).toEqual(["שעה אחרונה", "3 שעות אחרונות", "12 שעות אחרונות"]);
    expect(labels).toContain("שבוע אחרון");
    expect(labels).toContain("טווח מותאם");
    // The shared selector, as every other dashboard mounts it, has no hours.
    expect(labels).toHaveLength(12);
  });

  it("asks for exactly the last hour, ending now", async () => {
    const user = await renderPage();
    await waitFor(() => expect(calls("/dci/history")).toHaveLength(1));

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "last_hour");

    await waitFor(() => expect(calls("/dci/history")).toHaveLength(2));
    const query = lastHistory();
    const from = Date.parse(query.get("from") ?? "");
    const to = Date.parse(query.get("to") ?? "");
    expect(to - from).toBe(3_600_000);
    expect(Date.now() - to).toBeLessThan(10_000);
    expect(Date.now() - to).toBeGreaterThanOrEqual(0);
  });

  it.each([
    ["last_3_hours", 3],
    ["last_12_hours", 12],
  ])("asks for the %s", async (preset, hours) => {
    const user = await renderPage();
    await waitFor(() => expect(calls("/dci/history")).toHaveLength(1));

    await user.selectOptions(screen.getByLabelText("טווח זמן"), preset);

    await waitFor(() => expect(calls("/dci/history")).toHaveLength(2));
    const query = lastHistory();
    expect(Date.parse(query.get("to") ?? "") - Date.parse(query.get("from") ?? "")).toBe(
      hours * 3_600_000,
    );
  });

  it("takes a day and a time in each custom field - in the field, not in a second one", async () => {
    const user = await renderPage();
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");

    const start = screen.getByLabelText("מתאריך");
    const end = screen.getByLabelText("עד תאריך");
    expect(start).toHaveAttribute("type", "datetime-local");
    expect(end).toHaveAttribute("type", "datetime-local");
    // No separate time field beside them.
    expect(document.querySelectorAll('input[type="time"]')).toHaveLength(0);

    fireEvent.change(start, { target: { value: "2026-09-30T13:00" } });
    fireEvent.change(end, { target: { value: "2026-09-30T15:30" } });

    // Israel is UTC+3 in September, and the range is half-open at the end moment.
    await waitFor(() => {
      expect(lastHistory().get("from")).toBe("2026-09-30T10:00:00.000Z");
      expect(lastHistory().get("to")).toBe("2026-09-30T12:30:00.000Z");
    });
  });

  it("says when the end is not after the start, and asks nothing", async () => {
    const user = await renderPage();
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
    fireEvent.change(screen.getByLabelText("מתאריך"), { target: { value: "2026-09-30T10:00" } });
    fireEvent.change(screen.getByLabelText("עד תאריך"), { target: { value: "2026-09-30T12:00" } });
    await waitFor(() => expect(lastHistory().get("to")).toBe("2026-09-30T09:00:00.000Z"));
    const before = calls("/dci/history").length;

    fireEvent.change(screen.getByLabelText("עד תאריך"), { target: { value: "2026-09-30T09:00" } });

    // Said by the selector, where the control is, and by the history section,
    // which has nothing to show - both in the same words.
    const alerts = await screen.findAllByRole("alert");
    expect(alerts.length).toBeGreaterThanOrEqual(1);
    for (const alert of alerts) {
      expect(alert).toHaveTextContent("מועד הסיום חייב להיות אחרי מועד ההתחלה");
    }
    expect(calls("/dci/history")).toHaveLength(before);
  });

  it("names the size of the periods it is counted in, and what an unseen one is", async () => {
    api.history = history({
      bucket: "five_minutes",
      series: [
        bucket("2026-09-30T09:00:00Z", "2026-09-30T09:05:00Z"),
        bucket("2026-09-30T09:05:00Z", "2026-09-30T09:10:00Z", {
          up: 18,
          down: 2,
          lines_observed: 20,
          lines_down: 2,
          outage_starts: 1,
        }),
        bucket("2026-09-30T09:10:00Z", "2026-09-30T09:15:00Z"),
      ],
    });
    await renderPage();

    const section = (await screen.findByRole("heading", { name: "היסטוריה בטווח שנבחר" })).closest(
      "section",
    ) as HTMLElement;
    expect(within(section).getByText("לפי 5 דקות")).toBeInTheDocument();
    expect(await screen.findByText(/2 פרקים של 5 דקות בטווח ללא אף תצפית/)).toBeInTheDocument();
    // The chart's axis says it too.
    expect(
      screen.getByText(/מספר הקווים שנצפו למטה לפחות פעם אחת, לפי 5 דקות/),
    ).toBeInTheDocument();
  });

  it.each([
    ["fifteen_minutes", "לפי רבע שעה", /רבעי שעה בטווח ללא אף תצפית/],
    ["hour", "לפי שעה", /שעות בטווח ללא אף תצפית/],
  ] as const)("says %s as its own words", async (size, chip, note) => {
    api.history = history({
      bucket: size,
      series: [
        bucket("2026-09-30T09:00:00Z", "2026-09-30T10:00:00Z"),
        bucket("2026-09-30T10:00:00Z", "2026-09-30T11:00:00Z", {
          up: 60,
          lines_observed: 20,
        }),
        bucket("2026-09-30T11:00:00Z", "2026-09-30T12:00:00Z"),
        bucket("2026-09-30T12:00:00Z", "2026-09-30T13:00:00Z"),
      ],
      outages: [],
    });
    await renderPage();

    expect(await screen.findByText(note)).toBeInTheDocument();
    expect(screen.getAllByText(chip).length).toBeGreaterThan(0);
  });
});

describe("the summary above the charts", () => {
  async function strip() {
    return within(await screen.findByRole("list", { name: "סיכום ההיסטוריה" }));
  }

  it("adds up what the response holds, and says what each number counts", async () => {
    await renderPage();
    const summary = await strip();

    const cards = summary.getAllByRole("listitem");
    expect(cards).toHaveLength(4);
    // Two outages began in the range (the bucket counts, never the truncated list).
    expect(cards[0]).toHaveTextContent("נפילות שהתחילו");
    expect(cards[0]).toHaveTextContent("2");
    // The most lines seen down in one period, out of the most that were observed.
    expect(cards[1]).toHaveTextContent("שיא קווים שנצפו למטה");
    expect(cards[1]).toHaveTextContent("3");
    expect(cards[1]).toHaveTextContent("מתוך עד 20 קווים שנצפו");
    // A floor, and from the one outage seen at both ends.
    expect(cards[2]).toHaveTextContent("משך נפילות מאומת");
    expect(cards[2]).toHaveTextContent("לפחות 5 דק׳");
    expect(cards[2]).toHaveTextContent("נפילה אחת שנצפו שני קצותיה");
    // One of the two days had anyone watching.
    expect(cards[3]).toHaveTextContent("כיסוי התצפית");
    expect(cards[3]).toHaveTextContent("50%");
    expect(cards[3]).toHaveTextContent("1 מתוך 2 פרקי זמן נצפו");
  });

  it("never shows a line that is still down as good news", async () => {
    // The default fixture has an outage that has not ended.
    await renderPage();
    const summary = await strip();

    const first = summary.getAllByRole("listitem")[0] as HTMLElement;
    expect(first).toHaveClass("dci-kpi--bad");
    expect(first).toHaveTextContent("קו אחד עדיין למטה בסוף הטווח");
  });

  it("says a range with no outage had none - where somebody was looking", async () => {
    api.history = history({
      series: [
        bucket("2026-09-29T21:00:00Z", "2026-09-30T21:00:00Z", {
          up: 5760,
          lines_observed: 20,
        }),
      ],
      outages: [],
    });
    await renderPage();
    const summary = await strip();

    const cards = summary.getAllByRole("listitem");
    expect(cards[0]).toHaveClass("dci-kpi--good");
    expect(cards[0]).toHaveTextContent("לא נצפתה נפילה בטווח");
    // Nothing to measure is a dash, never a zero duration.
    expect(cards[2]).toHaveTextContent("—");
    expect(cards[3]).toHaveTextContent("100%");
  });

  it("is absent when nothing was observed at all", async () => {
    api.history = history({
      series: [bucket("2026-09-29T21:00:00Z", "2026-09-30T21:00:00Z")],
      outages: [],
    });
    await renderPage();

    await waitFor(() => expect(screen.getAllByText("אין תצפיות DCI בטווח שנבחר.")).toHaveLength(3));
    expect(screen.queryByRole("list", { name: "סיכום ההיסטוריה" })).toBeNull();
  });

  it("states what the source cannot report in one line, each metric marked unavailable", async () => {
    await renderPage();
    const card = await screen.findByRole("region", { name: "מדדים שהמקור אינו מדווח" });

    expect(within(card).getAllByText("לא זמין")).toHaveLength(4);
    expect(card).toHaveTextContent("ערך חסר לעולם אינו מוצג כאפס");
  });
});

describe("a circuit between two names", () => {
  it("is drawn with a glyph between the names, never an arrow", async () => {
    await renderPage();
    const table = await screen.findByRole("table", { name: "נפילות קווים בטווח שנבחר" });
    const recovered = within(table).getAllByRole("row")[2] as HTMLElement;

    expect(recovered.querySelector(".dci-pair svg.dci-pair__glyph")).not.toBeNull();
    expect(recovered.querySelector(".dci-pair svg")).toHaveAttribute("aria-hidden", "true");
    expect(recovered.textContent).not.toMatch(/[↔⟷⇄←→]/);
    // What is read between the names is the word the plain text uses.
    expect(recovered.querySelector(".dci-pair .visually-hidden")).toHaveTextContent("ל-");
  });

  it("is drawn the same way in the list view", async () => {
    const user = await renderPage();
    await map();
    await user.click(screen.getByRole("button", { name: /רשימה/ }));
    const table = screen.getByRole("table", { name: "קישורי DCI במצב הנוכחי" });

    expect(table.querySelectorAll(".dci-pair svg.dci-pair__glyph")).toHaveLength(PAIRS.length);
  });

  it("is written in words wherever it can only be text", async () => {
    const user = await renderPage();
    await map();

    // A select's option cannot hold a drawing.
    const option = within(screen.getByLabelText("היקף ההיסטוריה")).getByRole("option", {
      name: "DC East-01 ל-מרכז דרום (גיבוי)",
    });
    expect(option).toBeInTheDocument();
    expect(screen.getByLabelText("היקף ההיסטוריה").textContent).not.toContain("↔");
    await user.click(screen.getByRole("button", { name: /רשימה/ }));
  });
});

describe("the kind of line is a סוג", () => {
  it("heads the outage column with it, and says it nowhere as 'משפחה'", async () => {
    await renderPage();
    const table = await screen.findByRole("table", { name: "נפילות קווים בטווח שנבחר" });

    expect(within(table).getByRole("columnheader", { name: "סוג" })).toBeInTheDocument();
    expect(within(table).queryByRole("columnheader", { name: "משפחה" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/משפח/);
  });

  it("shows the type as a badge in its own column", async () => {
    await renderPage();
    const table = await screen.findByRole("table", { name: "נפילות קווים בטווח שנבחר" });

    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[1]?.querySelector(".dci-type--data")).toHaveTextContent("DATA");
    expect(rows[0]?.querySelector(".dci-type--oob")).toHaveTextContent("OOB");
  });

  it("says it that way in a drawer, in the state notes and in every reason", async () => {
    const user = await renderPage();
    const dialog = await openDrawer(user, CRITICAL_PAIR);

    expect(dialog.textContent).not.toMatch(/משפח/);
  });

  it("is said that way in every DCI source", () => {
    const files = [
      join(__dirname, "..", "src", "pages", "DciPage.tsx"),
      join(__dirname, "..", "src", "api", "dciValidate.ts"),
      join(__dirname, "..", "src", "api", "dci.ts"),
      ...sources(join(__dirname, "..", "src", "features", "dci")),
    ].filter((path) => /\.(ts|tsx)$/.test(path));

    expect(files.length).toBeGreaterThan(8);
    expect(files.filter((path) => readFileSync(path, "utf8").includes("משפח"))).toEqual([]);
  });
});

describe("the lines between the sites", () => {
  const TONES: [DciPairSummary, string][] = [
    [HEALTHY_PAIR, "healthy"],
    [PARTIAL_PAIR, "partial"],
    [AT_RISK_PAIR, "at-risk"],
    [CRITICAL_PAIR, "critical"],
    [UNKNOWN_PAIR, "unknown"],
  ];

  function linkFor(summary: DciPairSummary): Element {
    const element = document.querySelector(`[data-dci-link="${summary.id}"]`);
    if (!element) throw new Error(`no line for ${summary.id}`);
    return element;
  }

  it("is drawn in the colour of the tile on it", async () => {
    api.topology = topology({ pairs: ALL_FIVE_STATES });
    await renderPage();
    await map();

    for (const [summary, tone] of TONES) {
      expect(linkFor(summary)).toHaveClass(`dci-link--${tone}`);
      // The same connection as its tile, so the same state.
      expect(tileFor(summary)).toHaveClass(`dci-tile--${tone}`);
    }
  });

  it("follows the state the backend sent, not a count of lines", async () => {
    // A pair whose counts look healthy but which the backend calls an outage.
    const odd = {
      ...HEALTHY_PAIR,
      state: "CRITICAL" as const,
      reason: "all_families_down" as const,
    };
    api.topology = topology({ pairs: [odd] });
    await renderPage();
    await map();

    expect(linkFor(odd)).toHaveClass("dci-link--critical");
  });

  it("keeps its state colour when it is the one selected", async () => {
    api.topology = topology({ pairs: ALL_FIVE_STATES });
    const user = await renderPage();
    await openDrawer(user, CRITICAL_PAIR);

    const link = linkFor(CRITICAL_PAIR);
    expect(link).toHaveClass("dci-link--critical", "dci-link--selected");
  });

  it("has a colour for every state in the stylesheet, and none of them is the old blue", () => {
    for (const [, tone] of TONES) {
      const rule = new RegExp(
        `\\.dci-link--${tone}\\s*\\{[^}]*color:\\s*var\\(--dci-${tone}-line\\)`,
      );
      expect(CSS, `no line colour for ${tone}`).toMatch(rule);
      expect(CSS).toMatch(new RegExp(`--dci-${tone}-line:\\s*#[0-9a-f]{6}`, "i"));
    }
    // The path takes the group's colour instead of fixing its own.
    expect(CSS).toMatch(/\.dci-link__path\s*\{[^}]*stroke:\s*currentColor/);
  });

  it("draws no evidence as a broken line, and an outage as a heavier one", () => {
    expect(CSS).toMatch(/\.dci-link--unknown\s+\.dci-link__path\s*\{[^}]*stroke-dasharray/);
    expect(CSS).toMatch(/\.dci-link--critical\s+\.dci-link__path\s*\{[^}]*stroke-width:\s*3\./);
  });
});

describe("no demo identity or retired word in production code", () => {
  /** Names from the demo Grafana and the reference images. */
  const DEMO = [
    "TLV-DC1",
    "TLV-DC2",
    "HFA-DC1",
    "JLM-DC1",
    "DCI-001",
    "DATA-01",
    "OOB-01",
    "han62lx",
  ];

  it("names no demo site, line or dashboard anywhere under src", () => {
    const offenders = sources(join(__dirname, "..", "src"))
      .filter((path) => /\.(ts|tsx|css)$/.test(path))
      .filter((path) => DEMO.some((literal) => readFileSync(path, "utf8").includes(literal)));

    expect(offenders).toEqual([]);
  });

  it("never calls an outage 'critical' in the DCI sources", () => {
    const files = [
      join(__dirname, "..", "src", "pages", "DciPage.tsx"),
      ...sources(join(__dirname, "..", "src", "features", "dci")),
    ].filter((path) => /\.(ts|tsx)$/.test(path));

    expect(files.length).toBeGreaterThan(5);
    expect(files.filter((path) => readFileSync(path, "utf8").includes("קריטי"))).toEqual([]);
  });
});
