import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GRAFANA_TITLE, POSTGRES_TITLE } from "@/features/ai/sourcesCatalog";
import { QUERIES_TITLE } from "@/features/ai/ServiceNowQueries";

import { asked, chooseSource, openWindow, serve } from "./sourcesWorld";

/**
 * The window itself (the owner, 2026-11-21): one window, a category for each place the information
 * passes through. What must be right: it opens on the category whose mark was pressed, each category
 * has its own title and asks for its own data only while it is on show, the choice is a real tab list
 * a keyboard can use, the refresh asks again for what is on show and nothing else, and the way back
 * to a category leaves it as it was.
 */

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  serve();
});

const ASKED = {
  servicenow: "/servicenow/queries",
  grafana: "/grafana/overview",
  postgres: "/postgres/overview",
} as const;

function askedFor(source: keyof typeof ASKED): number {
  return asked().filter((url) => url.endsWith(ASKED[source])).length;
}

describe("the choice of category", () => {
  it("is a list of tabs, ServiceNow first, Grafana, then Postgres DB, each with its logo", async () => {
    const dialog = await openWindow("servicenow");

    const list = within(dialog).getByRole("tablist", { name: "מקורות המידע" });
    const tabs = within(list).getAllByRole("tab");

    expect(tabs.map((tab) => tab.textContent)).toEqual(["ServiceNow", "Grafana", "Postgres DB"]);
    expect(tabs.map((tab) => tab.getAttribute("data-source"))).toEqual([
      "servicenow",
      "grafana",
      "postgres",
    ]);
    const logos = tabs.map((tab) => tab.querySelector("img"));
    expect(new Set(logos.map((logo) => logo?.getAttribute("src"))).size).toBe(3);
    for (const logo of logos) {
      // The name is in the text beside it: a logo announced as well would say it twice.
      expect(logo).toHaveAttribute("alt", "");
      expect(logo).toHaveAttribute("aria-hidden", "true");
    }
  });

  it.each([
    ["servicenow", QUERIES_TITLE, "ServiceNow"],
    ["grafana", GRAFANA_TITLE, "Grafana"],
    ["postgres", POSTGRES_TITLE, "Postgres DB"],
  ] as const)("opens on %s from its mark in the popup", async (source, title, tab) => {
    const dialog = await openWindow(source);

    expect(within(dialog).getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
    expect(within(dialog).getByRole("heading", { level: 2 })).toHaveTextContent(title);
  });

  it("changes the title and the line under it with the category, and keeps the window one", async () => {
    const dialog = await openWindow("servicenow");
    const heading = () => within(dialog).getByRole("heading", { level: 2 });

    expect(heading()).toHaveTextContent(QUERIES_TITLE);
    expect(dialog).toHaveAccessibleName(QUERIES_TITLE);

    await chooseSource(dialog, "Grafana");
    expect(heading()).toHaveTextContent(GRAFANA_TITLE);
    expect(dialog).toHaveAccessibleName(GRAFANA_TITLE);
    expect(dialog.querySelector(".sn-queries__lede")).toHaveTextContent("כל בקשה שנשלחה ל־Grafana");

    await chooseSource(dialog, "Postgres DB");
    expect(heading()).toHaveTextContent(POSTGRES_TITLE);
    expect(dialog.querySelector(".sn-queries__lede")).toHaveTextContent("בלי עמודות ובלי תוכן");

    // The same window throughout: one dialog, one close button, one refresh.
    expect(screen.getAllByRole("dialog")).toHaveLength(2); // the popup behind it, and this
    expect(within(dialog).getAllByRole("button", { name: "סגירה" })).toHaveLength(1);
    expect(within(dialog).getAllByRole("button", { name: /רענון|מרענן/ })).toHaveLength(1);
  });

  it("names the panel after the tab that chose it", async () => {
    const dialog = await openWindow("servicenow");

    await chooseSource(dialog, "Grafana");

    const tab = within(dialog).getByRole("tab", { name: "Grafana" });
    const panel = within(dialog).getByRole("tabpanel", { name: "Grafana" });
    expect(panel).toHaveAttribute("aria-labelledby", tab.id);
    expect(tab).toHaveAttribute("aria-controls", panel.id);
  });

  it("is moved with the arrow keys, the page running right to left, and wraps round", async () => {
    const dialog = await openWindow("servicenow");
    const tab = (name: string) => within(dialog).getByRole("tab", { name });
    tab("ServiceNow").focus();

    await userEvent.keyboard("{ArrowLeft}");
    expect(tab("Grafana")).toHaveAttribute("aria-selected", "true");
    expect(tab("Grafana")).toHaveFocus();

    await userEvent.keyboard("{ArrowLeft}");
    expect(tab("Postgres DB")).toHaveAttribute("aria-selected", "true");

    await userEvent.keyboard("{ArrowLeft}");
    expect(tab("ServiceNow")).toHaveAttribute("aria-selected", "true");

    await userEvent.keyboard("{ArrowRight}");
    expect(tab("Postgres DB")).toHaveAttribute("aria-selected", "true");
  });

  it("puts only the chosen tab in the order of tabbing", async () => {
    const dialog = await openWindow("servicenow");

    await chooseSource(dialog, "Grafana");

    const tabs = within(within(dialog).getByRole("tablist", { name: "מקורות המידע" })).getAllByRole(
      "tab",
    );
    expect(tabs.map((tab) => tab.getAttribute("tabindex"))).toEqual(["-1", "0", "-1"]);
  });
});

describe("what each category asks for", () => {
  it("asks for a category's data only while it is the one on show, and once", async () => {
    const dialog = await openWindow("servicenow");
    await within(dialog).findByRole("tablist", { name: "קטגוריות של הבקשות" });

    expect([askedFor("servicenow"), askedFor("grafana"), askedFor("postgres")]).toEqual([1, 0, 0]);

    await chooseSource(dialog, "Grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    expect([askedFor("servicenow"), askedFor("grafana"), askedFor("postgres")]).toEqual([1, 1, 0]);

    await chooseSource(dialog, "Postgres DB");
    await within(dialog).findByText("search_chunks");
    expect([askedFor("servicenow"), askedFor("grafana"), askedFor("postgres")]).toEqual([1, 1, 1]);
  });

  it("does not ask the ones it does not show when it is opened on Grafana", async () => {
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });

    expect([askedFor("servicenow"), askedFor("grafana"), askedFor("postgres")]).toEqual([0, 1, 0]);
  });

  it("never asks ServiceNow or Grafana themselves, whatever is opened", async () => {
    const dialog = await openWindow("servicenow");
    await chooseSource(dialog, "Grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    await chooseSource(dialog, "Postgres DB");
    await within(dialog).findByText("search_chunks");

    expect(asked().filter((url) => /service-now\.com|grafana\.(net|example)/.test(url))).toEqual(
      [],
    );
  });
});

describe("the refresh", () => {
  it("asks again for the category on show, and for nothing else", async () => {
    const dialog = await openWindow("postgres");
    await within(dialog).findByText("search_chunks");
    expect(askedFor("postgres")).toBe(1);

    await userEvent.click(within(dialog).getByRole("button", { name: "רענון" }));

    await waitFor(() => expect(askedFor("postgres")).toBe(2));
    expect(askedFor("grafana")).toBe(0);
    expect(askedFor("servicenow")).toBe(0);
  });

  it("does the same for Grafana", async () => {
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });

    await userEvent.click(within(dialog).getByRole("button", { name: "רענון" }));

    await waitFor(() => expect(askedFor("grafana")).toBe(2));
    expect(askedFor("postgres")).toBe(0);
  });

  it("is switched off while the category is asking, and says it is", async () => {
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const world = vi.mocked(fetch).getMockImplementation() as (
      input: RequestInfo | URL,
    ) => Promise<Response>;
    vi.mocked(fetch).mockImplementation(async (input) => {
      if (String(input).includes("/postgres/overview")) await held;
      return world(input);
    });
    const dialog = await openWindow("postgres");

    const button = within(dialog).getByRole("button", { name: "מרענן…" });

    expect(button).toBeDisabled();
    release();
    expect(await within(dialog).findByRole("button", { name: "רענון" })).toBeEnabled();
  });
});

describe("coming back to a category", () => {
  it("leaves ServiceNow on the list the reader had chosen", async () => {
    const dialog = await openWindow("servicenow");
    const lists = () => within(dialog).getByRole("tablist", { name: "קטגוריות של הבקשות" });
    await userEvent.click(within(lists()).getByRole("tab", { name: /סנכרון כללי/ }));
    expect(within(lists()).getByRole("tab", { name: /סנכרון כללי/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );

    await chooseSource(dialog, "Grafana");
    expect(within(dialog).queryByRole("tablist", { name: "קטגוריות של הבקשות" })).toBeNull();
    await chooseSource(dialog, "ServiceNow");

    expect(within(lists()).getByRole("tab", { name: /סנכרון כללי/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("shows the lists of ServiceNow in ServiceNow's category and nowhere else", async () => {
    const dialog = await openWindow("servicenow");
    expect(within(dialog).getByRole("tablist", { name: "קטגוריות של הבקשות" })).toBeInTheDocument();

    await chooseSource(dialog, "Postgres DB");

    expect(within(dialog).queryByRole("tablist", { name: "קטגוריות של הבקשות" })).toBeNull();
    expect(dialog.querySelector(".sn-queries__summary")).toBeNull();
  });
});
