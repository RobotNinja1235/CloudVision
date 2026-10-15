/**
 * The Requests dashboard.
 *
 * What these pin: that there are exactly four cards and each is one resource, that a request which
 * did not ask for a resource is never drawn as an allocation of zero, that every card says how many
 * of the period's requests its figure rests on, that a unit is stated and never mixed, and that
 * Impact - the catalogue's urgent-production-issue answer - narrows every panel the same way.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import {
  REQUEST_BOARD,
  TEAM_OPTIONS,
  UI_CONFIG,
  manyRecords,
  params,
  resource,
  statusRecords,
  stubApi,
} from "./dashboardKit";
import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/requests";

const CARDS = [
  ["block_storage", "הפרויקטים עם הביקוש Block Storage הגבוה ביותר", "TB"],
  ["object_storage", "הפרויקטים עם הביקוש Object Storage הגבוה ביותר", "TB"],
  ["cpu", "הפרויקטים עם הביקוש CPU הגבוהה ביותר", "GB"],
  ["memory", "הפרויקטים עם הביקוש זיכרון הגבוהה ביותר", "GB"],
] as const;

function routes(overrides: Record<string, unknown> = {}) {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/requests/teams": TEAM_OPTIONS,
    "/analytics/requests/board": REQUEST_BOARD,
    ...Object.fromEntries(
      CARDS.map(([kind, , unit]) => [
        `/analytics/requests/resources/${kind}`,
        resource(kind, unit),
      ]),
    ),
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
  const region = await screen.findByRole("region", { name: "מצב הבקשות" });
  await waitFor(() => expect(region.querySelector(".lifecycle__count")?.textContent).not.toBe("…"));
  return region;
}

function cards() {
  return Array.from(document.querySelectorAll(".ops-grid > .panel"));
}

describe("the header", () => {
  it("names the page and says what it is for", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findByRole("heading", { level: 1, name: /בקשות/ })).toBeInTheDocument();
    expect(
      screen.getByText("מעקב וניתוח בקשות משאבי ענן לפי פרויקטים וצוותים"),
    ).toBeInTheDocument();
  });

  it("links the title mark to the whole request-item list", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const link = await screen.findByRole("link", { name: "פתח את כל הבקשות ב-ServiceNow" });

    expect(link).toHaveAttribute("href", "https://example.service-now.com/sc_req_item_list.do");
  });

  it("offers Normal and Urgent, and only those", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const chips = within(screen.getByRole("list", { name: "רמות Impact שנבחרו" }));
    expect(chips.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Normal",
      "Urgent",
    ]);
  });
});

describe("the status rail", () => {
  it("names the four statuses and ends in the closed circle", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const stages = Array.from((await rail()).querySelectorAll(".lifecycle__stage"));

    expect(stages.map((stage) => stage.querySelector(".lifecycle__label")?.textContent)).toEqual([
      "נפתחה",
      "ממתין לפונה",
      "בטיפול",
      'סה"כ נסגרו',
    ]);
    expect(stages.map((stage) => stage.querySelector(".lifecycle__count")?.textContent)).toEqual([
      "4",
      "6",
      "7",
      "3",
    ]);
    expect(stages[3]).toHaveClass("lifecycle__stage--terminal");
  });

  it("draws no share on the shapes: each says its name and its count", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const strip = await rail();

    expect(strip.querySelectorAll(".lifecycle__percent")).toHaveLength(0);
  });

  it("draws red, yellow, blue and green", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const tones = Array.from((await rail()).querySelectorAll(".lifecycle__shape")).map((shape) =>
      shape.getAttribute("data-tone"),
    );

    expect(tones).toEqual(["red", "yellow", "blue", "green"]);
  });

  it("says how many requests have no new status", async () => {
    stubApi(
      routes({
        "/analytics/requests/board": {
          ...REQUEST_BOARD,
          unclassified_count: 21,
          unsupported_count: 0,
        },
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("21 רשומות ללא סטטוס חדש אינן מוצגות בציר."),
    ).toBeInTheDocument();
  });
});

describe("the four cards", () => {
  it("are exactly four, one per resource, right-hand card first on an RTL page", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    await waitFor(() => expect(cards()).toHaveLength(4));
    expect(cards().map((card) => card.getAttribute("aria-label"))).toEqual(
      CARDS.map(([, title]) => title),
    );
  });

  it("have nothing under them", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();
    await waitFor(() => expect(cards()).toHaveLength(4));

    const main = document.querySelector("main") as HTMLElement;
    const last = cards()[3] as HTMLElement;
    expect(main.lastElementChild?.contains(last)).toBe(true);
    expect(document.querySelectorAll("main > .panel").length).toBe(1); // the rail alone
  });

  it.each(CARDS)("%s holds its chart and its table in one card", async (_kind, title) => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = await screen.findByRole("region", { name: title });
    await within(card).findByRole("table", { name: /בקשות/ });

    expect(card.querySelector(".chart")).not.toBeNull();
    expect(card.querySelector(".top-panel")).not.toBeNull();
  });

  it.each(CARDS)(
    "%s states its unit under the plot and beside every value",
    async (_kind, title, unit) => {
      renderWithProviders(<App />, { route: ROUTE });

      const card = within(await screen.findByRole("region", { name: title }));

      // The caption under the plot, and the same words naming the table behind it.
      expect((await card.findAllByText(new RegExp(`\\(${unit}\\)$`))).length).toBeGreaterThan(0);
      const data = card.getAllByRole("table")[0] as HTMLElement;
      expect(within(data).getByText(new RegExp(`20 ${unit}`))).toBeInTheDocument();
    },
  );

  it("puts a request with no project in a bucket of its own, not under a project it does not have", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[1][1] }));
    const data = (await card.findAllByRole("table"))[0] as HTMLElement;

    expect(within(data).getByRole("rowheader", { name: "ללא פרויקט" })).toBeInTheDocument();
    expect(within(data).getByRole("rowheader", { name: "Data Lake" })).toBeInTheDocument();
  });

  it("lists the biggest requests with a link, the quantity in its unit and the date", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[1][1] }));
    const table = await card.findByRole("table", { name: "הבקשות הגדולות ביותר לObject Storage" });

    expect(within(table).getByRole("link", { name: "RITM0010081" })).toHaveAttribute(
      "href",
      "https://example.service-now.com/sc_req_item.do?sys_id=q1",
    );
    expect(within(table).getByText("10 TB")).toBeInTheDocument();
    // The date column is when the request was opened (ServiceNow holds no planned date), in the
    // application timezone and without the year.
    expect(within(table).getByText("12/06 12:30")).toBeInTheDocument();
    // A request with no opening time has none, and says so.
    expect(within(table).getAllByText("—").length).toBeGreaterThanOrEqual(1);
  });

  it("names a request's status, and shows one the page does not know as it is stored", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[1][1] }));
    const table = await card.findByRole("table", { name: "הבקשות הגדולות ביותר לObject Storage" });

    expect(within(table).getByText("בטיפול")).toBeInTheDocument();
    expect(within(table).getByText("mystery")).toBeInTheDocument();
  });

  it("states how many of the period's requests asked for the resource", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    expect(
      await screen.findByText("2 מתוך 6 בקשות שנפתחו בטווח ביקשו Object Storage."),
    ).toBeInTheDocument();
    expect(screen.getByText("2 מתוך 6 בקשות שנפתחו בטווח ביקשו CPU.")).toBeInTheDocument();
  });

  it("never draws a request that did not ask as an allocation of zero", async () => {
    stubApi(
      routes({
        "/analytics/requests/resources/memory": resource("memory", "GB", {
          projects: [],
          requests: [],
          measured_count: 0,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[3][1] }));

    expect(await card.findByText("אף אחת מ6 הבקשות לא ביקשה זיכרון.")).toBeInTheDocument();
    expect(card.queryByRole("table", { name: /בקשות/ })).not.toBeInTheDocument();
  });

  it("says the one request in the range did not ask, not that none of 1 did", async () => {
    stubApi(
      routes({
        "/analytics/requests/resources/block_storage": resource("block_storage", "TB", {
          projects: [],
          requests: [],
          measured_count: 0,
          population_count: 1,
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[0][1] }));

    expect(
      await card.findByText("הבקשה היחידה שקיימת בטווח לא ביקשה Block Storage."),
    ).toBeInTheDocument();
  });

  it("says a quiet period is quiet", async () => {
    stubApi(
      routes({
        "/analytics/requests/resources/cpu": resource("cpu", "GB", {
          projects: [],
          requests: [],
          measured_count: 0,
          // population 0 is the only quiet period.
        }),
      }),
    );
    const api = stubApi({
      ...routes(),
      "/analytics/requests/resources/cpu": {
        ...resource("cpu", "GB", { projects: [], requests: [], measured_count: 0 }),
        population_count: 0,
      },
    });
    renderWithProviders(<App />, { route: ROUTE });

    expect(await screen.findAllByText("לא נפתחו בקשות בטווח שנבחר.")).not.toHaveLength(0);
    void api;
  });

  it("fails one card alone", async () => {
    stubApi(
      routes({ "/analytics/requests/resources/cpu": () => jsonResponse({ detail: "boom" }, 500) }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const failed = await screen.findByRole("region", { name: CARDS[2][1] });
    expect(await within(failed).findByRole("alert")).toBeInTheDocument();
    const fine = screen.getByRole("region", { name: CARDS[0][1] });
    expect(await within(fine).findByRole("table", { name: /בקשות/ })).toBeInTheDocument();
  });
});

describe("the cards' marks and the CPU", () => {
  it("gives each of the four cards a mark of its own, one for what it is about", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();
    await waitFor(() => expect(cards()).toHaveLength(4));

    const marks = cards().map((card) => card.querySelector(".panel__mark")?.innerHTML ?? "");

    expect(marks.every((mark) => mark.length > 0)).toBe(true);
    expect(new Set(marks).size).toBe(4);
  });

  it("calls the CPU card CPU, in GB, and never vCPU", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[2][1] }));

    expect((await card.findAllByText("כמות מבוקשת (GB)")).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/vCPU/);
  });

  it("writes the CPU quantity in GB beside every request", async () => {
    stubApi(
      routes({
        "/analytics/requests/resources/cpu": resource("cpu", "GB", {
          requests: [
            {
              ...(resource("cpu", "GB").requests[0] as object),
              sys_id: "c1",
              number: "RITM0010101",
              quantity: 64,
            },
          ],
        }),
      }),
    );
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[2][1] }));
    const table = await card.findByRole("table", { name: "הבקשות הגדולות ביותר להגדלת הCPU" });

    expect(within(table).getByText("64 GB")).toBeInTheDocument();
  });

  it("never cuts a column heading short with dots", async () => {
    renderWithProviders(<App />, { route: ROUTE });

    const card = within(await screen.findByRole("region", { name: CARDS[1][1] }));
    const table = await card.findByRole("table", { name: "הבקשות הגדולות ביותר לObject Storage" });

    for (const header of within(table).getAllByRole("columnheader")) {
      expect(header.textContent).not.toMatch(/…|\.\.\./);
    }
    expect(within(table).getByRole("columnheader", { name: "נפח מבוקש" })).toBeInTheDocument();
  });
});

describe("the type of requester", () => {
  it("is a field of the filter card with three values: everyone, the customers, the supporters", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const select = screen.getByLabelText("סוג פונה");

    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["כולם", "רק הלקוחות", "רק התומכים"]);
    expect(select).toHaveValue("all");
  });

  it("asks for no restriction while it is everyone", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const [url] = api.to("/analytics/requests/board").slice(-1);
    expect(params(url as string).has("requester")).toBe(false);
  });

  it("puts the choice in the address and sends it with every panel", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();
    await waitFor(() => expect(cards()).toHaveLength(4));

    await user.selectOptions(screen.getByLabelText("סוג פונה"), "supporters");

    await waitFor(() => {
      for (const panel of [
        "board",
        "resources/object_storage",
        "resources/block_storage",
        "resources/memory",
        "resources/cpu",
      ]) {
        const [url] = api.to(`/analytics/requests/${panel}`).slice(-1);
        expect(params(url as string).get("requester"), panel).toBe("supporters");
      }
    });
  });

  it("is restored from the address", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?requester=customers` });
    await rail();

    expect(screen.getByLabelText("סוג פונה")).toHaveValue("customers");
    const [url] = api.to("/analytics/requests/board").slice(-1);
    expect(params(url as string).get("requester")).toBe("customers");
  });

  it("ignores a word it does not know, rather than send it", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?requester=partners` });
    await rail();

    expect(screen.getByLabelText("סוג פונה")).toHaveValue("all");
    const [url] = api.to("/analytics/requests/board").slice(-1);
    expect(params(url as string).has("requester")).toBe(false);
  });

  it("goes with the list a rail shape opens, because the number was counted with it", async () => {
    const user = userEvent.setup();
    const api = stubApi(
      routes({
        "/analytics/requests/status-records": statusRecords({
          status_key: "open",
          status_label: "נפתחה",
          total: 4,
          records: manyRecords(4),
        }),
      }),
    );
    renderWithProviders(<App />, { route: `${ROUTE}?requester=supporters&impact=urgent` });

    await user.click(within(await rail()).getByRole("button", { name: /נפתחה: 4 רשומות/ }));
    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByText("INC0000001")).toBeInTheDocument();
    const asked = params(api.to("/analytics/requests/status-records").slice(-1)[0] as string);
    expect(asked.get("requester")).toBe("supporters");
    expect(asked.getAll("impact")).toEqual(["urgent"]);
    expect(asked.get("status")).toBe("open");
  });
});

describe("the filters", () => {
  it("send the same range, team and impact with every panel", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?team=${"t".repeat(32)}&impact=urgent` });
    await rail();
    await waitFor(() => expect(cards()).toHaveLength(4));

    for (const panel of [
      "board",
      "resources/object_storage",
      "resources/block_storage",
      "resources/memory",
      "resources/cpu",
    ]) {
      await waitFor(() => expect(api.to(`/analytics/requests/${panel}`).length).toBeGreaterThan(0));
      const [url] = api.to(`/analytics/requests/${panel}`).slice(-1);
      const query = params(url as string);
      expect(query.getAll("impact"), panel).toEqual(["urgent"]);
      expect(query.get("team"), panel).toBe("t".repeat(32));
      expect(query.get("timezone"), panel).toBe("Asia/Jerusalem");
    }
  });

  it("ask for no restriction when both levels are selected", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    const [url] = api.to("/analytics/requests/board").slice(-1);
    expect(params(url as string).has("impact")).toBe(false);
  });

  it("narrow every panel to Urgent when Normal is removed", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: ROUTE });
    await rail();

    await user.click(screen.getByRole("button", { name: "הסר Normal" }));

    await waitFor(() => {
      for (const panel of ["board", "resources/cpu", "resources/memory"]) {
        const [url] = api.to(`/analytics/requests/${panel}`).slice(-1);
        expect(params(url as string).getAll("impact"), panel).toEqual(["urgent"]);
      }
    });
  });

  it("offer no level a request cannot have", async () => {
    const api = stubApi(routes());
    renderWithProviders(<App />, { route: `${ROUTE}?impact=high,low` });
    await rail();

    const [url] = api.to("/analytics/requests/board").slice(-1);
    expect(params(url as string).has("impact")).toBe(false);
  });
});
