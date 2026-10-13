/**
 * The Problems dashboard.
 *
 * What these pin: that the rail has two segments and no total, that the page has no Impact (nothing
 * on a problem says one), that the two duration cards are not alike and say so - time to resolution
 * is a completed interval, age in investigation is a running one - and that the nature of the
 * problems is drawn only from what a model classified, keyed to fixed colours, with the unclassified
 * ones counted and never filed under "other".
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { NATURE_COLOURS } from "@/features/dashboards/constants";

import {
  NATURE,
  PROBLEM_BOARD,
  TEAM_OPTIONS,
  UI_CONFIG,
  duration,
  params,
  stubApi,
} from "./dashboardKit";
import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/problems";

function routes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/problems/teams": TEAM_OPTIONS,
    "/analytics/problems/board": PROBLEM_BOARD,
    "/analytics/problems/resolution-duration": duration({
      teams: [
        {
          team_id: "d".repeat(32),
          team_name: "Data",
          mapping_status: "mapped",
          average_seconds: 12.4 * 3600,
          count: 3,
        },
      ],
    }),
    "/analytics/problems/investigation-duration": duration({
      teams: [
        {
          team_id: "n".repeat(32),
          team_name: "Network",
          mapping_status: "mapped",
          average_seconds: 18.6 * 3600,
          count: 3,
        },
      ],
    }),
    "/analytics/problems/nature": NATURE,
    ...overrides,
  };
}

beforeEach(() => {
  stubApi(routes());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function rail() {
  const region = await screen.findByRole("region", { name: "מצב התקלות" });
  await waitFor(() => expect(region.querySelector(".ops-pair__count")?.textContent).not.toBe("…"));
  return region;
}

describe("the header", () => {
  it("names the page and says what it is for", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByRole("heading", { level: 1, name: /תקלות/ })).toBeInTheDocument();
    expect(screen.getByText("מעקב ותחקור תקלות בשירותי הענן המדווחות להנהלה")).toBeInTheDocument();
  });

  it("links the title mark to the whole problem list", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const link = await screen.findByRole("link", { name: "פתח את כל התקלות ב-ServiceNow" });

    expect(link).toHaveAttribute("href", "https://example.service-now.com/problem_list.do");
  });

  it("offers a range and a team and no Impact", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
    expect(await screen.findByLabelText("שם צוות")).toBeInTheDocument();
    expect(screen.queryByText("Impact")).not.toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "רמות Impact שנבחרו" })).not.toBeInTheDocument();
  });

  it("asks for no impact, whatever the address says", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?impact=urgent` });
    await rail();

    for (const panel of ["board", "resolution-duration", "investigation-duration", "nature"]) {
      await waitFor(() => expect(api.to(`/analytics/problems/${panel}`).length).toBeGreaterThan(0));
      const [url] = api.to(`/analytics/problems/${panel}`).slice(-1);
      expect(params(url as string).has("impact"), panel).toBe(false);
    }
  });
});

describe("the rail", () => {
  it("has two segments, investigation first on the right, and no total circle", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    const segments = Array.from(strip.querySelectorAll(".ops-pair__segment"));
    expect(segments.map((segment) => segment.getAttribute("data-status"))).toEqual([
      "investigating",
      "resolved",
    ]);
    expect(
      segments.map((segment) => segment.querySelector(".ops-pair__label")?.textContent),
    ).toEqual(["בתחקור", "נפתר"]);
    expect(
      segments.map((segment) => segment.querySelector(".ops-pair__count")?.textContent),
    ).toEqual(["7", "13"]);
    expect(strip.querySelector(".lifecycle__shape--circle")).toBeNull();
    expect(strip.querySelectorAll(".ops-pair__segment")).toHaveLength(2);
  });

  it("writes each segment's share to one decimal", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    expect(
      Array.from(strip.querySelectorAll(".ops-pair__share")).map((node) => node.textContent),
    ).toEqual(["35.0%", "65.0%"]);
  });

  it("draws investigation orange and resolved green, the colours the owner defined", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    const colours = Array.from(strip.querySelectorAll<HTMLElement>(".ops-pair__segment")).map(
      (segment) => segment.style.getPropertyValue("--segment"),
    );
    expect(colours).toEqual(["#F97316", "#22C55E"]);
  });

  it("says how many problems are outside it", async () => {
    stubApi(
      routes({
        "/analytics/problems/board": {
          ...PROBLEM_BOARD,
          unclassified_count: 40,
          unsupported_count: 1,
        },
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText(
        "40 רשומות ללא סטטוס חדש ו-1 רשומות עם סטטוס לא נתמך אינן מוצגות בציר.",
      ),
    ).toBeInTheDocument();
  });

  it("says it failed, and offers a retry", async () => {
    stubApi(routes({ "/analytics/problems/board": () => jsonResponse({ detail: "boom" }, 500) }));
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא ניתן לטעון את מצב התקלות.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
  });
});

describe("the two duration cards", () => {
  it("put age in investigation on the right and time to resolution on the left", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const cards = Array.from(document.querySelectorAll(".ops-grid > .panel"));
    await waitFor(() => expect(cards.length).toBe(2));
    expect(cards.map((card) => card.getAttribute("aria-label"))).toEqual([
      "גיל ממוצע של תקלות בתחקור לפי צוות",
      "משך ממוצע עד פתרון לפי צוות",
    ]);
  });

  it("call investigation an age, and say it is a running figure and not a completed duration", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(
      await screen.findByRole("region", { name: "גיל ממוצע של תקלות בתחקור לפי צוות" }),
    );

    expect(
      card.getByText(
        "הזמן שחלף מפתיחת התקלה ועד עכשיו, בתקלות שעדיין בתחקור. זה גיל נוכחי, לא משך שהושלם.",
      ),
    ).toBeInTheDocument();
    expect((await card.findAllByText("גיל ממוצע (שעות)")).length).toBeGreaterThan(0);
  });

  it("call resolution a completed interval over the problems that were resolved", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "משך ממוצע עד פתרון לפי צוות" }));

    expect(
      card.getByText(
        "משך הזמן הממוצע מרגע פתיחת התקלה ועד לפתרונה, לפי צוות, בתקלות שנפתחו בטווח ונפתרו.",
      ),
    ).toBeInTheDocument();
  });

  it("write every duration in hours with one decimal, as the design does", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "משך ממוצע עד פתרון לפי צוות" }));
    const data = (await card.findAllByRole("table"))[0] as HTMLElement;

    expect(within(data).getByText("12.4 ש'")).toBeInTheDocument();
  });

  it("list the records, resolved ones with the date they were resolved on", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "משך ממוצע עד פתרון לפי צוות" }));
    const table = await card.findByRole("table", {
      name: "התקלות עם משך הטיפול הארוך ביותר עד לפתרון",
    });

    expect(within(table).getByRole("link", { name: "INC0010186" })).toHaveAttribute(
      "href",
      "https://example.service-now.com/problem.do?sys_id=r1",
    );
    expect(within(table).getByText("04/10/2026 19:13")).toBeInTheDocument();
    expect(within(table).getByText("4.5 ש'")).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: "תאריך פתרון" })).toBeInTheDocument();
  });

  it("list investigated ones with no resolution date at all", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(
      await screen.findByRole("region", { name: "גיל ממוצע של תקלות בתחקור לפי צוות" }),
    );
    const table = await card.findByRole("table", { name: "התקלות הוותיקות ביותר בתחקור" });

    expect(within(table).queryByRole("columnheader", { name: "תאריך פתרון" })).toBeNull();
    expect(within(table).getByRole("columnheader", { name: "זמן בתחקור" })).toBeInTheDocument();
  });

  it("state the population each figure rests on", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("2 מתוך 4 התקלות בתחקור נמדדו.")).toBeInTheDocument();
    expect(screen.getByText("2 מתוך 4 התקלות שנפתרו נמדדו.")).toBeInTheDocument();
  });

  it("say why there is nothing to measure instead of drawing zero", async () => {
    stubApi(
      routes({
        "/analytics/problems/resolution-duration": duration({
          teams: [],
          records: [],
          measured_count: 0,
          population_count: 5,
        }),
        "/analytics/problems/investigation-duration": duration({
          teams: [],
          records: [],
          measured_count: 0,
          population_count: 0,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("ל-5 התקלות שנפתרו אין מועד פתרון במקור, ולכן אין משך למדוד."),
    ).toBeInTheDocument();
    expect(screen.getByText("אין תקלות בתחקור שנפתחו בטווח שנבחר.")).toBeInTheDocument();
  });
});

describe("the nature of the problems", () => {
  it("is a full-width card with the AI mark, after the two duration cards", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = await screen.findByRole("region", { name: "מהות התקלות לפי צוות" });

    expect(within(card).getByText("AI ✦")).toBeInTheDocument();
    expect(card.closest(".ops-grid")).toBeNull();
  });

  it("lists exactly the natures that appear, in the vocabulary's order, with their words", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const legend = await screen.findByRole("list", { name: "מקרא מהות התקלה" });

    expect(
      within(legend)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["זמינות שירות", "רשת ותקשורת"]);
  });

  it("gives a nature the same colour wherever it appears, fixed by its key", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const legend = await screen.findByRole("list", { name: "מקרא מהות התקלה" });

    const swatches = Array.from(legend.querySelectorAll<HTMLElement>(".ops-nature__swatch")).map(
      (swatch) => swatch.style.backgroundColor,
    );
    const expected = ["availability", "network"].map((key) => {
      const probe = document.createElement("span");
      probe.style.backgroundColor = NATURE_COLOURS[key] as string;
      return probe.style.backgroundColor;
    });
    expect(swatches).toEqual(expected);
  });

  it("has a colour for every nature the vocabulary can produce, all different", () => {
    const keys = [
      "availability",
      "performance",
      "network",
      "storage",
      "database",
      "security",
      "identity",
      "configuration",
      "containers",
      "integration",
      "monitoring",
      "application",
      "other",
    ];

    expect(Object.keys(NATURE_COLOURS).sort()).toEqual([...keys].sort());
    expect(new Set(Object.values(NATURE_COLOURS)).size).toBe(keys.length);
  });

  it("gives screen readers the counts behind the bars", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: "מהות התקלות לפי צוות" }));
    const table = await card.findByRole("table", { name: "מהות התקלות לפי צוות" });

    const row = within(table).getByRole("row", { name: /Network/ });
    expect(
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["2", "1"]);
  });

  it("says how many problems have not been classified, and draws them in no bar", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("5 מתוך 7 תקלות סווגו; האחרות טרם סווגו ואינן מופיעות בגרף."),
    ).toBeInTheDocument();
  });

  it("says when nothing has been classified yet, and how many are waiting", async () => {
    stubApi(
      routes({
        "/analytics/problems/nature": {
          ...NATURE,
          natures: [],
          teams: [],
          classified_count: 0,
          unclassified_count: 12,
        },
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("12 התקלות שנפתחו בטווח טרם סווגו, ולכן אין מה להציג עדיין."),
    ).toBeInTheDocument();
  });

  it("says a quiet period is quiet", async () => {
    stubApi(
      routes({
        "/analytics/problems/nature": {
          ...NATURE,
          natures: [],
          teams: [],
          classified_count: 0,
          unclassified_count: 0,
        },
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByText("לא נפתחו תקלות בטווח שנבחר.")).toBeInTheDocument();
  });

  it("rejects a team whose total is not the sum of its natures rather than draw it", async () => {
    const broken = {
      ...NATURE,
      teams: [{ ...(NATURE.teams[0] as object), total: 99 }],
    };
    stubApi(routes({ "/analytics/problems/nature": broken }));
    renderWithProviders(<App />, { route: ROUTE });

    const card = await screen.findByRole("region", { name: "מהות התקלות לפי צוות" });
    expect(await within(card).findByRole("alert")).toBeInTheDocument();
  });

  it("fails alone", async () => {
    stubApi(routes({ "/analytics/problems/nature": () => jsonResponse({ detail: "boom" }, 500) }));
    renderWithProviders(<App />, { route: ROUTE });

    const failed = await screen.findByRole("region", { name: "מהות התקלות לפי צוות" });
    expect(await within(failed).findByRole("alert")).toBeInTheDocument();
    const fine = screen.getByRole("region", { name: "משך ממוצע עד פתרון לפי צוות" });
    expect((await within(fine).findAllByText("משך ממוצע (שעות)")).length).toBeGreaterThan(0);
  });
});

describe("the filters", () => {
  it("send the same range and team with every panel", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?team=${"p".repeat(32)}` });
    await rail();

    for (const panel of ["board", "resolution-duration", "investigation-duration", "nature"]) {
      await waitFor(() => expect(api.to(`/analytics/problems/${panel}`).length).toBeGreaterThan(0));
      const [url] = api.to(`/analytics/problems/${panel}`).slice(-1);
      expect(params(url as string).get("team"), panel).toBe("p".repeat(32));
      expect(params(url as string).get("timezone"), panel).toBe("Asia/Jerusalem");
    }
  });

  it("narrow to one team when one is chosen", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const select = await screen.findByLabelText("שם צוות");
    await waitFor(() => expect(within(select).getAllByRole("option").length).toBeGreaterThan(1));
    await user.selectOptions(select, "Data");

    await waitFor(() => {
      const [url] = api.to("/analytics/problems/board").slice(-1);
      expect(params(url as string).get("team")).toBe(TEAM_OPTIONS.teams[2]?.team_id);
    });
  });
});

describe("the page is not a record viewer any more", () => {
  it("does not mount the drill-down or a record dialog", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText("סגור פירוט")).not.toBeInTheDocument();
  });

  it("keeps the page's own source free of the retired word for a fault", () => {
    const source = readFileSync(join(__dirname, "..", "src", "pages", "ProblemsPage.tsx"), "utf8");

    expect(source).not.toMatch(/בעיות|בעיה/);
  });
});
