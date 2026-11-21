import { within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { shortVersion, sizeText } from "@/features/ai/postgresWords";

import { pgTable, postgresOverview } from "./sourcesFixtures";
import { asked, chooseSource, openPopup, openWindow, serve } from "./sourcesWorld";

/**
 * The "Postgres DB" category of the sources window (the owner, 2026-11-21): CloudVision's own
 * database - what the server is, how its room is shared between the kinds of tables, and for every
 * table how many rows it holds, what they weigh, and how it is looked after.
 *
 * What must be right: the numbers are the ones the backend sent and nothing else, an estimate is
 * marked as one, nothing is asked until the category is opened, and the list can be narrowed and
 * ordered without anything being asked again.
 */

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  serve();
});

function names(dialog: HTMLElement): (string | null)[] {
  return Array.from(dialog.querySelectorAll(".pg-row__name code")).map((el) => el.textContent);
}

async function opened() {
  const dialog = await openWindow("postgres");
  await within(dialog).findByText("search_chunks");
  return dialog;
}

describe("opening the category", () => {
  it("asks for the tables only when the category is opened", async () => {
    const dialog = await openWindow("servicenow");
    await within(dialog).findByRole("tablist", { name: "קטגוריות של הבקשות" });

    expect(asked().some((url) => url.includes("/postgres/overview"))).toBe(false);

    await chooseSource(dialog, "Postgres DB");

    await within(dialog).findByText("search_chunks");
    expect(asked().filter((url) => url.endsWith("/postgres/overview"))).toHaveLength(1);
  });

  it("opens on it from the mark of the database in the popup", async () => {
    const dialog = await openWindow("postgres");

    expect(within(dialog).getByRole("tab", { name: "Postgres DB" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(within(dialog).getByRole("heading", { level: 2 })).toHaveTextContent(
      "Postgres DB - שמירת המידע של CloudVision",
    );
  });

  it("never asks ServiceNow or Grafana for anything", async () => {
    await opened();

    expect(asked().filter((url) => /service-now\.com|grafana\.(net|example)/.test(url))).toEqual(
      [],
    );
    expect(asked().some((url) => url.includes("/grafana/"))).toBe(false);
  });

  it("says it could not load, and tries again", async () => {
    serve({ postgres: new Error("down") });
    const dialog = await openWindow("postgres");

    expect(await within(dialog).findByText(/לא ניתן לטעון את רשימת הטבלאות/)).toBeInTheDocument();

    serve();
    await userEvent.click(within(dialog).getByRole("button", { name: "ניסיון נוסף" }));

    expect(await within(dialog).findByText("search_chunks")).toBeInTheDocument();
  });
});

describe("the server", () => {
  it("says which database it is, its version, how large it is, and how many tables and rows", async () => {
    const dialog = await opened();

    expect(within(dialog).getByTestId("pg-database")).toHaveTextContent("cloudvision");
    expect(within(dialog).getByTestId("pg-database")).toHaveTextContent("PostgreSQL 16.4");
    expect(within(dialog).getByTestId("pg-size")).toHaveTextContent("250.0 MB");
    // What the tables take, and what of it is indexes: the two add up to the whole.
    expect(within(dialog).getByTestId("pg-size")).toHaveTextContent("נתונים 140.0 MB");
    expect(within(dialog).getByTestId("pg-size")).toHaveTextContent("אינדקסים 60.0 MB");
    expect(within(dialog).getByTestId("pg-total")).toHaveTextContent("4 טבלאות · 215,412 רשומות");
  });

  it("says how many sessions are open of how many are allowed, and since when it runs", async () => {
    const dialog = await opened();

    expect(within(dialog).getByText("7 / 100")).toBeInTheDocument();
    expect(within(dialog).getByText(/פעיל מאז 10\.11\.2026/)).toBeInTheDocument();
  });

  it("names the schema version and every extension", async () => {
    const dialog = await opened();

    expect(within(dialog).getByText("גרסת הסכמה").parentElement).toHaveTextContent(
      "0061_grafana_last_requests",
    );
    expect(within(dialog).getByText("vector 0.7.4")).toBeInTheDocument();
    expect(within(dialog).getByText("pg_trgm 1.6")).toBeInTheDocument();
  });

  it("says a version without its build, and keeps the build for whoever hovers", async () => {
    serve({ postgres: postgresOverview({ server_version: "16.15 (Debian 16.15-1.pgdg12+2)" }) });
    const dialog = await openWindow("postgres");
    await within(dialog).findByText("search_chunks");

    const version = within(dialog.querySelector('[data-testid="pg-database"]') as HTMLElement)
      .getByText("16.15")
      .closest("bdi");

    expect(version).toHaveAttribute("title", "16.15 (Debian 16.15-1.pgdg12+2)");
    expect(shortVersion("16.15 (Debian 16.15-1.pgdg12+2)")).toBe("16.15");
    expect(shortVersion("")).toBe("");
  });
});

describe("the tables", () => {
  it("lists every table with how many rows it holds and what it weighs, the heaviest first", async () => {
    const dialog = await opened();

    expect(names(dialog)).toEqual([
      "search_chunks",
      "incident",
      "alembic_version",
      "whatsapp_messages",
    ]);
    expect(
      Array.from(dialog.querySelectorAll(".pg-row__rows")).map((el) => el.textContent),
    ).toEqual(["~198,411", "17,000", "1", "0"]);
    expect(
      Array.from(dialog.querySelectorAll(".pg-row__size bdi")).map((el) => el.textContent),
    ).toEqual(["120.0 MB", "60.0 MB", "24.0 KB", "8.0 KB"]);
  });

  it("marks an estimate as one, and a table that could not be counted as such", async () => {
    serve({
      postgres: postgresOverview({
        tables: [
          pgTable({ name: "big_table", rows: 5_000_000, approximate: true }),
          pgTable({ name: "locked_table", rows: null }),
        ],
        total_tables: 2,
        total_rows: 5_000_000,
      }),
    });
    const dialog = await openWindow("postgres");

    const big = (await within(dialog).findByText("big_table")).closest("li") as HTMLElement;
    const locked = within(dialog).getByText("locked_table").closest("li") as HTMLElement;

    expect(big.querySelector(".pg-row__rows bdi")).toHaveAttribute(
      "title",
      expect.stringContaining("הערכה"),
    );
    expect(big.querySelector(".pg-row__rows")).toHaveTextContent("~5,000,000");
    expect(locked).toHaveTextContent("לא נספרה");
  });

  it("is ordered by what the rows weigh, by how many there are, or by name, on request", async () => {
    serve({
      postgres: postgresOverview({
        tables: [
          pgTable({
            name: "a_table",
            rows: 10,
            heap_bytes: 100 * 1024 * 1024,
            toast_bytes: 0,
            index_bytes: 0,
          }),
          pgTable({
            name: "b_table",
            rows: 1000,
            heap_bytes: 1024 * 1024,
            toast_bytes: 0,
            index_bytes: 0,
          }),
          pgTable({
            name: "c_table",
            rows: 100,
            heap_bytes: 10 * 1024 * 1024,
            toast_bytes: 0,
            index_bytes: 0,
          }),
        ],
      }),
    });
    const dialog = await openWindow("postgres");
    await within(dialog).findByText("a_table");

    expect(names(dialog)).toEqual(["a_table", "c_table", "b_table"]);

    await userEvent.click(within(dialog).getByRole("button", { name: "לפי כמות" }));
    expect(names(dialog)).toEqual(["b_table", "c_table", "a_table"]);

    await userEvent.click(within(dialog).getByRole("button", { name: "לפי שם" }));
    expect(names(dialog)).toEqual(["a_table", "b_table", "c_table"]);

    await userEvent.click(within(dialog).getByRole("button", { name: "לפי גודל" }));
    expect(names(dialog)).toEqual(["a_table", "c_table", "b_table"]);
    // Ordering is the page's own: nothing was asked for again.
    expect(asked().filter((url) => url.endsWith("/postgres/overview"))).toHaveLength(1);
  });

  it("is narrowed by the name, and says how many of the tables are left and what they take", async () => {
    const dialog = await opened();

    await userEvent.type(
      within(dialog).getByRole("searchbox", { name: "סינון לפי שם טבלה" }),
      "chunk",
    );

    expect(names(dialog)).toEqual(["search_chunks"]);
    expect(within(dialog).getByText(/טבלה אחת מתאימות/)).toHaveTextContent("198,411 רשומות");
    expect(within(dialog).getByText(/טבלה אחת מתאימות/)).toHaveTextContent("120.0 MB");
    expect(within(dialog).getByText(/טבלה אחת מתאימות/)).toHaveTextContent("60%");
  });

  it("says when no table has that name", async () => {
    const dialog = await opened();

    await userEvent.type(
      within(dialog).getByRole("searchbox", { name: "סינון לפי שם טבלה" }),
      "zzz",
    );

    expect(within(dialog).getByText("אין טבלה שמתאימה לסינון.")).toBeInTheDocument();
  });
});

describe("how the room is shared", () => {
  it("adds up each kind of table, and a kind narrows the list when it is pressed", async () => {
    const dialog = await opened();
    const share = within(dialog).getByRole("group", { name: "חלוקת המקום לפי סוג" });

    const search = within(share).getByRole("button", { name: /חיפוש ו.AI/ });
    expect(search).toHaveTextContent("120.0 MB");
    expect(search).toHaveTextContent("טבלה אחת");
    expect(search).toHaveAttribute("aria-pressed", "false");

    await userEvent.click(search);

    expect(search).toHaveAttribute("aria-pressed", "true");
    expect(names(dialog)).toEqual(["search_chunks"]);

    // Pressed again, or cleared, the whole list is back.
    await userEvent.click(within(dialog).getByRole("button", { name: "ניקוי הסינון" }));

    expect(search).toHaveAttribute("aria-pressed", "false");
    expect(names(dialog)).toHaveLength(4);
    expect(within(dialog).queryByRole("button", { name: "ניקוי הסינון" })).toBeNull();
  });

  it("names the kind of every table beside its name", async () => {
    const dialog = await opened();

    const row = within(dialog).getByText("incident").closest("li") as HTMLElement;

    expect(within(row).getByText("ServiceNow: רשומות שנמשכו")).toBeInTheDocument();
    expect(row).toHaveAttribute("data-family", "servicenow_mirror");
  });
});

describe("a table, opened", () => {
  it("shows what its rows, its large values and its indexes weigh, and how it is looked after", async () => {
    const dialog = await opened();
    const row = within(dialog).getByText("incident").closest("li") as HTMLElement;
    const toggle = within(row).getByRole("button", { expanded: false });

    await userEvent.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const detail = row.querySelector(".pg-row__detail") as HTMLElement;
    expect(within(detail).getByText("נתונים").nextElementSibling).toHaveTextContent("40.0 MB");
    expect(within(detail).getByText("אינדקסים").nextElementSibling).toHaveTextContent("10.0 MB");
    expect(within(detail).getByText("אינדקסים").nextElementSibling).toHaveTextContent("7");
    expect(within(detail).getByText("ערכים גדולים").nextElementSibling).toHaveTextContent(
      "10.0 MB",
    );
    expect(within(detail).getByText("עמודות").nextElementSibling).toHaveTextContent("62");
    expect(within(detail).getByText("שורות שנמחקו ולא פונו").nextElementSibling).toHaveTextContent(
      "120",
    );
    expect(within(detail).getByText("ניקוי אחרון").nextElementSibling).toHaveTextContent(
      "20.11.2026",
    );
    // This table is a third of what the tables take together: 60 of 200.
    expect(
      within(detail).getByText("חלק ממה שהטבלאות תופסות").nextElementSibling,
    ).toHaveTextContent("30%");

    await userEvent.click(toggle);

    expect(row.querySelector(".pg-row__detail")).toBeNull();
  });

  it("says a table was never cleaned or analysed rather than leaving the place empty", async () => {
    const dialog = await opened();
    const row = within(dialog).getByText("search_chunks").closest("li") as HTMLElement;

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    const detail = row.querySelector(".pg-row__detail") as HTMLElement;
    expect(within(detail).getByText("ניקוי אחרון").nextElementSibling).toHaveTextContent("עוד לא");
    expect(within(detail).getByText("סטטיסטיקה עודכנה").nextElementSibling).toHaveTextContent(
      "עוד לא",
    );
    expect(within(detail).getByText("שורות שנמחקו ולא פונו").nextElementSibling).toHaveTextContent(
      "—",
    );
  });

  it("shows the comment the table carries in the database, when it carries one", async () => {
    const dialog = await opened();

    for (const [name, expected] of [
      ["search_chunks", true],
      ["incident", false],
    ] as const) {
      const row = within(dialog).getByText(name).closest("li") as HTMLElement;
      await userEvent.click(within(row).getByRole("button", { expanded: false }));
      expect(within(row).queryByText("Pieces of text the search looks through") !== null).toBe(
        expected,
      );
    }
  });
});

describe("sizes", () => {
  it("are said in bytes, kilobytes, megabytes and gigabytes", () => {
    expect(sizeText(512)).toBe("512 B");
    expect(sizeText(2048)).toBe("2.0 KB");
    expect(sizeText(5 * 1024 * 1024)).toBe("5.0 MB");
    expect(sizeText(3 * 1024 * 1024 * 1024)).toBe("3.00 GB");
  });
});

describe("the popup's section for it", () => {
  it("is on a card of its own, under its own heading, with a mark that opens the category", async () => {
    const popup = await openPopup();

    const heading = await within(popup).findByRole("heading", {
      name: "שמירת המידע של CloudVision",
    });
    const card = (await within(popup).findByText("Postgres DB")).closest("li") as HTMLElement;

    expect(heading).toBeInTheDocument();
    expect(card).toHaveTextContent("cloudvision");
    expect(card).toHaveTextContent("PostgreSQL 16.4");
    expect(card).toHaveTextContent("250.0 MB");
    expect(card).toHaveTextContent("74 טבלאות");
    expect(card).toHaveTextContent("כ-215,412 רשומות");
    expect(within(card).getByText("פעיל")).toBeInTheDocument();
    expect(
      within(card).getByRole("button", { name: "Postgres DB - שמירת המידע של CloudVision" }),
    ).toBeInTheDocument();
  });
});
