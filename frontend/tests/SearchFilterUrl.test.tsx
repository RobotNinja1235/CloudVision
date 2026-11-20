import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PageSearch, PageSearchProvider } from "@/features/search/PageSearch";
import { parseConditions } from "@/features/search/searchFilterStore";
import type { SearchField } from "@/types/dashboards";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * Where the advanced filter is kept outside the screen (2026-11-09, the owner).
 *
 * What is applied is in the address, so a filtered view is a link and a link opens it; what is only
 * being built is in the browser, so closing the dialog, leaving the page or refreshing does not lose
 * the rows - and neither place can ever break the page.
 */

const TEXT = [
  { key: "contains", label: "מכיל", arity: "one" },
  { key: "is_empty", label: "ריק", arity: "none" },
] as const;

const FIELDS: SearchField[] = [
  {
    key: "number",
    label: "מספר",
    kind: "text",
    operators: [...TEXT],
    sortable: true,
    options: null,
  },
  {
    key: "name",
    label: "שם טיקט",
    kind: "text",
    operators: [...TEXT],
    sortable: true,
    options: null,
  },
];

const RECORDS = {
  query: "",
  total: 1,
  offset: 0,
  limit: 10,
  date_kind: "opened",
  records: [
    {
      team_id: "t1",
      team_name: "Identity",
      mapping_status: "mapped",
      sys_id: "r1",
      number: "INC0000001",
      short_description: "Disk full",
      impact: "high",
      impact_label: "High",
      state_key: "in_progress",
      state_label: "בטיפול",
      date: "2026-10-04T10:00:00Z",
      service: "Kafka",
      project: "Polaris",
      project_id: "p1",
    },
  ],
};

let seen: string[] = [];

beforeEach(() => {
  seen = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: unknown) => {
      const url = new URL(String(input), "http://localhost");
      seen.push(`${url.pathname}${url.search}`);
      if (url.pathname.endsWith("/ui-config")) {
        return Promise.resolve(jsonResponse({ timezone: "Asia/Jerusalem" }));
      }
      if (url.pathname.endsWith("/search-fields")) {
        return Promise.resolve(jsonResponse({ fields: FIELDS }));
      }
      return Promise.resolve(jsonResponse(RECORDS));
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Shows the address the page is on, so a test can read what the filter wrote into it. */
function Where() {
  const { search } = useLocation();
  return <output data-testid="address">{search}</output>;
}

function mount(route = "/statistics/incidents") {
  return renderWithProviders(
    <PageSearchProvider>
      <PageSearch />
      <Where />
    </PageSearchProvider>,
    { route },
  );
}

const address = () => new URLSearchParams(screen.getByTestId("address").textContent ?? "");

async function openDialog() {
  await userEvent.click(screen.getByRole("button", { name: "חיפוש טיקטים בServiceNow" }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByText("INC0000001");
  return dialog;
}

async function openBuilder(dialog: HTMLElement) {
  const toggle = await within(dialog).findByRole("button", { name: /סינון מתקדם/ });
  await waitFor(() => expect(toggle).toBeEnabled());
  await userEvent.click(toggle);
  return within(dialog).getByRole("group", { name: "בניית סינון" });
}

describe("the applied filter is in the address", () => {
  it("writes the list and the conditions when the filter is applied, and takes them out when it is cleared", async () => {
    mount();
    const dialog = await openDialog();
    expect(address().has("sf")).toBe(false);

    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByLabelText("ערך"), "INC1");
    await userEvent.click(within(panel).getByRole("button", { name: "החלת הסינון" }));

    await waitFor(() => expect(address().get("sp")).toBe("incidents"));
    expect(parseConditions(address().get("sf"))).toEqual([
      { field: "number", operator: "contains", values: ["INC1"] },
    ]);

    await userEvent.click(within(dialog).getByRole("button", { name: "נקה הכל" }));
    await waitFor(() => expect(address().has("sf")).toBe(false));
    expect(address().has("sp")).toBe(false);
  });

  it("is replaced, not pushed: pressing apply does not add a step to the history", async () => {
    const before = window.history.length;
    mount();
    const dialog = await openDialog();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByLabelText("ערך"), "A");
    await userEvent.click(within(panel).getByRole("button", { name: "החלת הסינון" }));
    await waitFor(() => expect(address().has("sf")).toBe(true));

    expect(window.history.length).toBe(before);
  });

  it("takes the filter out of the address when the dialog is closed, and leaves the other parameters alone", async () => {
    mount("/statistics/incidents?range=week");
    const dialog = await openDialog();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByLabelText("ערך"), "A");
    await userEvent.click(within(panel).getByRole("button", { name: "החלת הסינון" }));
    await waitFor(() => expect(address().has("sf")).toBe(true));
    expect(address().get("range")).toBe("week");

    await userEvent.click(within(dialog).getByRole("button", { name: "סגירה" }));

    await waitFor(() => expect(address().has("sf")).toBe(false));
    expect(address().get("range")).toBe("week");
  });

  it("opens the list with the filter applied when the address carries one", async () => {
    const filter = JSON.stringify([{ field: "name", operator: "contains", values: ["disk"] }]);
    mount(`/statistics/incidents?sp=incidents&sf=${encodeURIComponent(filter)}`);

    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("INC0000001");

    const chips = within(dialog).getByRole("list", { name: "התנאים שהוחלו" });
    expect(within(chips).getByText("שם טיקט")).toBeInTheDocument();
    const asked = seen
      .filter((path) => path.includes("/search-records"))
      .map((path) => new URL(path, "http://localhost").searchParams.get("filters"));
    expect(asked.at(-1)).toContain('"field":"name"');
  });

  it.each([
    ["not a filter at all", "sf=not-json&sp=incidents"],
    ["an empty list", `sf=${encodeURIComponent("[]")}&sp=incidents`],
    [
      "a condition with no values",
      `sf=${encodeURIComponent('[{"field":"a","operator":"b"}]')}&sp=incidents`,
    ],
    [
      "a list that does not exist",
      `sf=${encodeURIComponent('[{"field":"a","operator":"b","values":[]}]')}&sp=nonsense`,
    ],
    [
      "a join that is not one",
      `sf=${encodeURIComponent('[{"field":"a","operator":"b","values":[],"join":"xor"}]')}&sp=incidents`,
    ],
  ])("does not open on %s", async (_why, query) => {
    mount(`/statistics/incidents?${query}`);

    await screen.findByRole("button", { name: "חיפוש טיקטים בServiceNow" });

    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("the rows that were not applied are kept", () => {
  it("come back after the dialog was closed, with the builder open", async () => {
    mount();
    let dialog = await openDialog();
    let panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByLabelText("ערך"), "half-written");
    await userEvent.click(within(panel).getByRole("button", { name: "ביטול" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "סגירה" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    dialog = await openDialog();

    panel = await within(dialog).findByRole("group", { name: "בניית סינון" });
    expect(within(panel).getByLabelText("ערך")).toHaveValue("half-written");
    // Nothing was applied: the list is not narrowed and the address says nothing.
    expect(address().has("sf")).toBe(false);
  });

  it("come back after a refresh: a new mount of the page reads them from the browser", async () => {
    const first = mount();
    const dialog = await openDialog();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByLabelText("ערך"), "kept");
    first.unmount();

    mount();
    const again = await openDialog();

    expect(await within(again).findByRole("group", { name: "בניית סינון" })).toBeInTheDocument();
    expect(within(again).getByLabelText("ערך")).toHaveValue("kept");
  });

  it("are one per list: another list's rows do not appear on this one", async () => {
    window.localStorage.setItem(
      "cv.searchDraft.problems",
      JSON.stringify([{ field: "number", operator: "contains", values: ["elsewhere"] }]),
    );
    mount();

    const dialog = await openDialog();
    await within(dialog).findByRole("button", { name: /סינון מתקדם/ });

    expect(within(dialog).queryByRole("group", { name: "בניית סינון" })).toBeNull();
  });

  it("are forgotten when the filter is applied: the draft is then what is in force", async () => {
    mount();
    const dialog = await openDialog();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByLabelText("ערך"), "x");
    await waitFor(() =>
      expect(window.localStorage.getItem("cv.searchDraft.incidents")).not.toBeNull(),
    );

    await userEvent.click(within(panel).getByRole("button", { name: "החלת הסינון" }));

    await waitFor(() => expect(window.localStorage.getItem("cv.searchDraft.incidents")).toBeNull());
  });

  it("are not brought back when they name a field the list no longer has", async () => {
    window.localStorage.setItem(
      "cv.searchDraft.incidents",
      JSON.stringify([{ field: "gone", operator: "contains", values: ["x"] }]),
    );
    mount();

    const dialog = await openDialog();
    await within(dialog).findByRole("button", { name: /סינון מתקדם/ });

    expect(within(dialog).queryByRole("group", { name: "בניית סינון" })).toBeNull();
    await waitFor(() => expect(window.localStorage.getItem("cv.searchDraft.incidents")).toBeNull());
  });

  it("never break the page when the browser keeps nothing", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    mount();
    const dialog = await openDialog();
    const panel = await openBuilder(dialog);

    await userEvent.type(within(panel).getByLabelText("ערך"), "still works");
    await userEvent.click(within(panel).getByRole("button", { name: "החלת הסינון" }));

    await waitFor(() => expect(address().get("sp")).toBe("incidents"));
  });
});
