/**
 * The deep filter and the ordered headings of the header's search lists (the owner, 2026-10-27).
 *
 * What a person who knows what they are after does in a list in ServiceNow - *field, condition, value*,
 * as many rows as they like, each joined to the one above it by "and", by "or" (an alternative of the
 * row above it) or by a new group of criteria (2026-11-03) - and a press on a column heading that
 * orders the list ascending, then descending, then off. The screen draws its filter from what the
 * server says the list can do (`/search-fields`), applies a filter only when every row is complete,
 * and says the reason when the server refuses one.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SearchCondition } from "@/api/dashboards";
import { PageSearch, PageSearchProvider } from "@/features/search/PageSearch";
import {
  blankCondition,
  criteriaOf,
  describeCondition,
  formatDay,
  isComplete,
  isCompound,
  joinAt,
  MAX_CONDITIONS,
  nextSort,
  readFilter,
  removeAt,
  toCondition,
  toDraft,
  withField,
  withJoin,
  withOperator,
  type DraftCondition,
} from "@/features/search/searchFilters";
import type { SearchField, SearchFieldOperator } from "@/types/dashboards";

import { jsonResponse, renderWithProviders } from "./testUtils";

// --- the list's fields, as the server describes them ----------------------------------------------

const op = (key: string, label: string, arity: SearchFieldOperator["arity"]) => ({
  key,
  label,
  arity,
});

const TEXT = [
  op("contains", "מכיל", "one"),
  op("not_contains", "אינו מכיל", "one"),
  op("equals", "שווה ל", "one"),
  op("starts_with", "מתחיל ב", "one"),
  op("ends_with", "נגמר ב", "one"),
  op("is_empty", "ריק", "none"),
  op("is_not_empty", "אינו ריק", "none"),
];
const CHOICE = [
  op("in", "הוא אחד מ", "many"),
  op("not_in", "אינו אחד מ", "many"),
  op("is_empty", "ריק", "none"),
  op("is_not_empty", "אינו ריק", "none"),
];
const DATE = [
  op("on", "בתאריך", "one"),
  op("on_or_after", "מתאריך", "one"),
  op("on_or_before", "עד תאריך", "one"),
  op("between", "בין תאריכים", "two"),
  op("is_empty", "ריק", "none"),
  op("is_not_empty", "אינו ריק", "none"),
];

const FIELDS: SearchField[] = [
  { key: "number", label: "מספר", kind: "text", operators: TEXT, sortable: true, options: null },
  { key: "name", label: "שם טיקט", kind: "text", operators: TEXT, sortable: true, options: null },
  {
    key: "status",
    label: "סטטוס",
    kind: "choice",
    operators: CHOICE,
    sortable: true,
    options: [
      { value: "new", label: "חדש" },
      { value: "awaiting_caller", label: "ממתין לפונה" },
      { value: "in_progress", label: "בטיפול" },
      { value: "closed", label: "נסגר" },
    ],
  },
  {
    key: "team",
    label: "צוות",
    kind: "choice",
    operators: CHOICE,
    sortable: true,
    options: [
      { value: "t1", label: "Storage" },
      { value: "t2", label: "Network" },
    ],
  },
  {
    key: "opened",
    label: "נפתח בתאריך",
    kind: "date",
    operators: DATE,
    sortable: true,
    options: null,
  },
  {
    key: "description",
    label: "תיאור",
    kind: "text",
    operators: TEXT,
    sortable: false,
    options: null,
  },
];

function row(index: number) {
  return {
    team_id: "t1",
    team_name: "Identity",
    mapping_status: "mapped",
    sys_id: `r${index}`,
    number: `INC000000${index}`,
    short_description: `Disk full ${index}`,
    impact: "high",
    impact_label: "High",
    state_key: "in_progress",
    state_label: "בטיפול",
    date: "2026-10-04T10:00:00Z",
    service: "Kafka",
    project: "Polaris",
    project_id: "p1",
  };
}

const page = (records: unknown[], total = records.length) => ({
  query: "",
  total,
  offset: 0,
  limit: 10,
  date_kind: "opened",
  records,
});

// --- the server ------------------------------------------------------------------------------------

let seen: string[] = [];
let refuse: string | null = null;

beforeEach(() => {
  seen = [];
  refuse = null;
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
      if (refuse !== null && url.searchParams.has("filters")) {
        return Promise.resolve(jsonResponse({ detail: refuse }, 422));
      }
      return Promise.resolve(jsonResponse(page([row(1), row(2)], 25)));
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** The search lists' requests, as the page asked them (the path with its query read apart). */
const listRequests = () =>
  seen
    .filter((path) => path.includes("/search-records"))
    .map((path) => new URL(path, "http://localhost").searchParams);

const lastRequest = () => listRequests().at(-1) as URLSearchParams;
const filtersOf = (params: URLSearchParams) => JSON.parse(params.get("filters") ?? "[]");

async function openIncidents() {
  renderWithProviders(
    <PageSearchProvider>
      <PageSearch />
    </PageSearchProvider>,
    { route: "/statistics/incidents" },
  );
  await userEvent.click(screen.getByRole("button", { name: "חיפוש טיקטים בServiceNow" }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByText("INC0000001");
  return dialog;
}

const openBuilder = async (dialog: HTMLElement) => {
  const toggle = await within(dialog).findByRole("button", { name: /סינון מתקדם/ });
  await waitFor(() => expect(toggle).toBeEnabled());
  await userEvent.click(toggle);
  return within(dialog).getByRole("group", { name: "בניית סינון" });
};

const apply = (panel: HTMLElement) =>
  userEvent.click(within(panel).getByRole("button", { name: "החלת הסינון" }));

// --- the drafts, without a screen ----------------------------------------------------------------

describe("the rows of a filter", () => {
  const name = FIELDS[1] as SearchField;
  const status = FIELDS[2] as SearchField;
  const opened = FIELDS[4] as SearchField;
  const draft = (over: Partial<DraftCondition>): DraftCondition => ({
    ...blankCondition(1, name),
    ...over,
  });

  it("start on the field's first condition, with no value", () => {
    expect(blankCondition(7, status)).toEqual({
      id: 7,
      field: "status",
      operator: "in",
      values: [],
    });
  });

  it("start again when another field is chosen: its condition and values mean nothing to the new one", () => {
    const row = draft({ field: "name", operator: "starts_with", values: ["disk"] });

    expect(withField(row, status)).toEqual({ id: 1, field: "status", operator: "in", values: [] });
  });

  it("keep their values when the new condition takes the same kind of value, and drop them when not", () => {
    const row = draft({ operator: "contains", values: ["disk"] });

    expect(withOperator(row, name, "starts_with").values).toEqual(["disk"]);
    expect(withOperator(row, name, "is_empty").values).toEqual([]);
    expect(
      withOperator(
        draft({ field: "opened", operator: "on", values: ["2026-10-17"] }),
        opened,
        "between",
      ).values,
    ).toEqual([]);
  });

  it.each([
    ["a word is a value", draft({ values: ["disk"] }), name, true],
    ["no word is not", draft({ values: [] }), name, false],
    ["a blank word is not", draft({ values: ["  "] }), name, false],
    ["empty needs none", draft({ operator: "is_empty" }), name, true],
    ["a choice needs one", draft({ field: "status", operator: "in", values: [] }), status, false],
    [
      "a choice is complete with several",
      draft({ field: "status", operator: "in", values: ["new", "closed"] }),
      status,
      true,
    ],
    [
      "a day must be a day",
      draft({ field: "opened", operator: "on", values: ["17/10/2026"] }),
      opened,
      false,
    ],
    [
      "a day is a day",
      draft({ field: "opened", operator: "on", values: ["2026-10-17"] }),
      opened,
      true,
    ],
    [
      "a span needs two days",
      draft({ field: "opened", operator: "between", values: ["2026-10-17"] }),
      opened,
      false,
    ],
    [
      "a span may not end before it starts",
      draft({ field: "opened", operator: "between", values: ["2026-10-20", "2026-10-17"] }),
      opened,
      false,
    ],
    [
      "a span of one day is a span",
      draft({ field: "opened", operator: "between", values: ["2026-10-17", "2026-10-17"] }),
      opened,
      true,
    ],
    ["a field the list does not have is not", draft({ field: "nope" }), undefined, false],
  ])("is complete when %s", (_why, row, field, complete) => {
    expect(isComplete(row, field)).toBe(complete);
  });

  it("asks the server for the row without its identity, its values trimmed", () => {
    expect(toCondition(draft({ values: ["  disk  ", " "] }))).toEqual({
      field: "name",
      operator: "contains",
      values: ["disk"],
    });
  });

  it("says a condition in the list's own words, a choice by its label and a day as it is written here", () => {
    expect(
      describeCondition({ field: "status", operator: "in", values: ["new", "closed"] }, FIELDS),
    ).toEqual({
      field: "סטטוס",
      operator: "הוא אחד מ",
      value: "חדש, נסגר",
    });
    expect(
      describeCondition(
        { field: "opened", operator: "between", values: ["2026-10-17", "2026-10-20"] },
        FIELDS,
      ).value,
    ).toBe("17/10/2026 – 20/10/2026");
    expect(describeCondition({ field: "name", operator: "is_empty", values: [] }, FIELDS)).toEqual({
      field: "שם טיקט",
      operator: "ריק",
      value: "",
    });
    expect(formatDay("2026-01-05")).toBe("05/01/2026");
    expect(formatDay("not a day")).toBe("not a day");
  });
});

/** A condition on a text field, for the tests that are about how conditions join. */
const on = (name: string, join?: SearchCondition["join"]): SearchCondition => ({
  field: "name",
  operator: "contains",
  values: [name],
  ...(join ? { join } : {}),
});

const names = (list: readonly SearchCondition[]) => list.map((item) => item.values[0]);

describe("how the rows join", () => {
  const name = FIELDS[1] as SearchField;
  const status = FIELDS[2] as SearchField;

  it("asks the server for a join only where it says something, and never on the first row", () => {
    const row = (join?: DraftCondition["join"]): DraftCondition => ({
      ...blankCondition(1, name),
      values: ["x"],
      ...(join ? { join } : {}),
    });

    expect(toCondition(row("or"), 1).join).toBe("or");
    expect(toCondition(row("new"), 2).join).toBe("new");
    // "and" is what a row is without a join, and the first row has nothing above it.
    expect(toCondition(row("and"), 1)).not.toHaveProperty("join");
    expect(toCondition(row(), 1)).not.toHaveProperty("join");
    expect(toCondition(row("or"), 0)).not.toHaveProperty("join");
  });

  it("keeps a row's join when its field is changed, and reads one back into a row", () => {
    const row = { ...blankCondition(3, name), join: "or" as const };

    expect(withField(row, status).join).toBe("or");
    expect(toDraft(9, on("disk", "new")).join).toBe("new");
    expect(toDraft(9, on("disk"))).not.toHaveProperty("join");
    expect(toDraft(9, on("disk", "or"))).toMatchObject({ id: 9, field: "name", join: "or" });
  });

  it("puts a join on a row, and takes it off for 'and'", () => {
    const plain: DraftCondition = { id: 1, field: "name", operator: "contains", values: [] };

    expect(withJoin(plain, "or").join).toBe("or");
    expect(withJoin(withJoin(plain, "or"), "and")).not.toHaveProperty("join");
    expect(joinAt(plain, 0)).toBe("and");
    expect(joinAt({ join: "or" }, 0)).toBe("and");
    expect(joinAt({ join: "or" }, 1)).toBe("or");
    expect(joinAt({}, 4)).toBe("and");
  });

  it("is read as ServiceNow reads it: sets of terms of alternatives", () => {
    const [a, b, c, d, e] = ["a", "b", "c", "d", "e"].map((word) => on(word)) as [
      SearchCondition,
      SearchCondition,
      SearchCondition,
      SearchCondition,
      SearchCondition,
    ];
    const orC = on("c", "or");
    const newD = on("d", "new");

    expect(names(criteriaOf([a]).flat(2))).toEqual(["a"]);
    // A, B, C: three musts.
    expect(criteriaOf([a, b, c])).toEqual([[[a], [b], [c]]]);
    // A, B, C(or): A and (B or C).
    expect(criteriaOf([a, b, orC])).toEqual([[[a], [b, orC]]]);
    // A, B, C(or), D(new), E: (A and (B or C)) or (D and E).
    expect(criteriaOf([a, b, orC, newD, e])).toEqual([
      [[a], [b, orC]],
      [[newD], [e]],
    ]);
    expect(criteriaOf([])).toEqual([]);
    // Whatever the first row says, there is nothing above it to join.
    expect(criteriaOf([on("a", "or"), d])).toEqual([[[on("a", "or")], [d]]]);
  });

  it("is a compound filter only when a row is an alternative or opens a group", () => {
    expect(isCompound([])).toBe(false);
    expect(isCompound([on("a"), on("b"), on("c", "and")])).toBe(false);
    expect(isCompound([on("a", "or")])).toBe(false);
    expect(isCompound([on("a"), on("b", "or")])).toBe(true);
    expect(isCompound([on("a"), on("b", "new")])).toBe(true);
  });

  describe("when a row is taken out", () => {
    const run = (list: SearchCondition[], index: number) => {
      const rest = removeAt(list, index);
      return rest.map((item, position) => `${item.values[0]}:${joinAt(item, position)}`);
    };

    it("leaves the rows after a removed alternative as they were", () => {
      // A and (B or C or D): without C, A and (B or D).
      expect(run([on("A"), on("B"), on("C", "or"), on("D", "or")], 2)).toEqual([
        "A:and",
        "B:and",
        "D:or",
      ]);
      // A and (B or C), then E: without C, A and B and E.
      expect(run([on("A"), on("B"), on("C", "or"), on("E")], 2)).toEqual([
        "A:and",
        "B:and",
        "E:and",
      ]);
    });

    it("makes the alternative of a removed row a condition of its own, not an alternative of the one above", () => {
      // A and (B or C) without B is A and C - not A or C.
      expect(run([on("A"), on("B"), on("C", "or")], 1)).toEqual(["A:and", "C:and"]);
      // A or (B and (C or D))... a row that began a group keeps starting one: (A) or (B and (C or D)).
      expect(run([on("A"), on("B", "new"), on("C", "or")], 1)).toEqual(["A:and", "C:new"]);
    });

    it("lets the next row of a group take the removed opener's place", () => {
      // (A) or (B and C) without B is A or C.
      expect(run([on("A"), on("B", "new"), on("C")], 1)).toEqual(["A:and", "C:new"]);
      // Two groups, the second emptied by its only row: one group.
      expect(run([on("A"), on("B", "new"), on("C", "new")], 1)).toEqual(["A:and", "C:new"]);
      // The last row of a group: nothing follows it that needs a place.
      expect(run([on("A"), on("B", "new")], 1)).toEqual(["A:and"]);
    });

    it("keeps a stronger join of the next row", () => {
      // A and B, (C) as a new group: without B the new group is still a new group.
      expect(run([on("A"), on("B"), on("C", "new")], 1)).toEqual(["A:and", "C:new"]);
    });

    it("gives the filter a first row with nothing to join", () => {
      expect(run([on("A"), on("B", "or"), on("C")], 0)).toEqual(["B:and", "C:and"]);
      expect(run([on("A"), on("B", "new"), on("C")], 0)).toEqual(["B:and", "C:and"]);
      expect(run([on("A")], 0)).toEqual([]);
      const first = removeAt([on("A"), on("B", "new")], 0)[0] as SearchCondition;
      expect(first).not.toHaveProperty("join");
    });

    it("changes nothing for a row that is not there, and never changes the list it was given", () => {
      const list = [on("A"), on("B", "or")];

      expect(removeAt(list, 5)).toEqual(list);
      removeAt(list, 0);
      expect(list).toEqual([on("A"), on("B", "or")]);
    });
  });

  it("reads the filter back in words, with the brackets that settle what binds what", () => {
    const say = (list: SearchCondition[]) => readFilter(list, FIELDS);
    const closed: SearchCondition = { field: "status", operator: "in", values: ["closed"] };

    expect(say([on("a")])).toBe("שם טיקט מכיל a");
    expect(say([on("a"), on("b")])).toBe("שם טיקט מכיל a וגם שם טיקט מכיל b");
    // One term of alternatives needs no bracket: it is the whole filter.
    expect(say([on("a"), on("b", "or")])).toBe("שם טיקט מכיל a או שם טיקט מכיל b");
    // Alternatives inside a conjunction do.
    expect(say([closed, on("a"), on("b", "or")])).toBe(
      "סטטוס הוא אחד מ נסגר וגם (שם טיקט מכיל a או שם טיקט מכיל b)",
    );
    // A group of musts beside another group is bracketed; a single condition is not.
    expect(say([closed, on("a"), on("b", "new")])).toBe(
      "(סטטוס הוא אחד מ נסגר וגם שם טיקט מכיל a) או שם טיקט מכיל b",
    );
    expect(say([on("a"), on("b", "new"), on("c", "or")])).toBe(
      "שם טיקט מכיל a או (שם טיקט מכיל b או שם טיקט מכיל c)",
    );
  });
});

describe("what a press on a heading does to the order", () => {
  it("goes ascending, descending, and off", () => {
    const first = nextSort(null, "number");
    const second = nextSort(first, "number");
    const third = nextSort(second, "number");

    expect(first).toEqual({ field: "number", direction: "asc" });
    expect(second).toEqual({ field: "number", direction: "desc" });
    expect(third).toBeNull();
  });

  it("starts another column ascending, whatever the first was doing", () => {
    expect(nextSort({ field: "number", direction: "desc" }, "name")).toEqual({
      field: "name",
      direction: "asc",
    });
  });
});

// --- the screen ----------------------------------------------------------------------------------

describe("the filter of a search list", () => {
  it("asks nothing of the list but its words until a condition is applied", async () => {
    await openIncidents();

    expect(listRequests().every((params) => !params.has("filters") && !params.has("sort"))).toBe(
      true,
    );
    expect(seen).toContain("/api/analytics/incidents/search-records?q=&offset=0&limit=10");
  });

  it("is a button that waits for the list's fields, and says how many conditions are in force", async () => {
    const dialog = await openIncidents();

    const toggle = await within(dialog).findByRole("button", { name: /סינון מתקדם/ });

    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(toggle).queryByText(/^\d+$/)).toBeNull();
  });

  it("builds a condition of words: the field, the condition, the value - applied together", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "disk");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    expect(filtersOf(lastRequest())).toEqual([
      { field: "name", operator: "contains", values: ["disk"] },
    ]);
    expect(lastRequest().get("offset")).toBe("0");
    // It stands as a chip, and the button says one condition is in force.
    const chips = within(dialog).getByRole("list", { name: "התנאים שהוחלו" });
    expect(within(chips).getByText("שם טיקט")).toBeInTheDocument();
    expect(within(chips).getByText("disk")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("1 תנאים פעילים")).toBeInTheDocument();
    // And the builder has closed.
    expect(within(dialog).queryByRole("group", { name: "בניית סינון" })).toBeNull();
  });

  it("applies on Enter in the box of words", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "שדה" }), "number");
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC1{Enter}");

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
  });

  it("chooses among the values the server offers, several at once, by their stages' names", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "שדה" }), "status");
    await userEvent.click(within(panel).getByRole("checkbox", { name: "חדש" }));
    await userEvent.click(within(panel).getByRole("checkbox", { name: "נסגר" }));
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    expect(filtersOf(lastRequest())).toEqual([
      { field: "status", operator: "in", values: ["new", "closed"] },
    ]);
  });

  it("asks for a day, or two days for a span, and sends them as the days they are", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "שדה" }), "opened");
    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "תנאי" }), "between");
    await userEvent.type(within(panel).getByLabelText("מתאריך"), "2026-10-17");
    await userEvent.type(within(panel).getByLabelText("עד תאריך"), "2026-10-20");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    expect(filtersOf(lastRequest())).toEqual([
      { field: "opened", operator: "between", values: ["2026-10-17", "2026-10-20"] },
    ]);
    expect(within(dialog).getByText("17/10/2026 – 20/10/2026")).toBeInTheDocument();
  });

  it("takes no value for a condition that needs none", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.selectOptions(
      within(panel).getByRole("combobox", { name: "שדה" }),
      "description",
    );
    await userEvent.selectOptions(
      within(panel).getByRole("combobox", { name: "תנאי" }),
      "is_empty",
    );
    expect(within(panel).queryByRole("textbox", { name: "ערך" })).toBeNull();
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    expect(filtersOf(lastRequest())).toEqual([
      { field: "description", operator: "is_empty", values: [] },
    ]);
  });

  it("does not apply a row that is half written, and says which", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    const before = listRequests().length;

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "שדה" }), "name");
    await apply(panel);

    expect(await within(panel).findByRole("alert")).toHaveTextContent("יש להשלים כל תנאי");
    expect(within(panel).getByRole("listitem", { name: "תנאי 1" })).toHaveAttribute(
      "data-incomplete",
      "true",
    );
    expect(listRequests()).toHaveLength(before);
  });

  it("adds rows, which are musts unless they are told to be something else", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.selectOptions(within(panel).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "disk");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });
    await userEvent.selectOptions(within(second).getByRole("combobox", { name: "שדה" }), "number");
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "INC");

    expect(within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" })).toHaveValue("and");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));
    // Nothing is said about the join of a must, and nothing about how conditions match.
    expect(filtersOf(lastRequest())).toEqual([
      { field: "name", operator: "contains", values: ["disk"] },
      { field: "number", operator: "contains", values: ["INC"] },
    ]);
    expect(lastRequest().has("match")).toBe(false);
  });

  it("gives the first row nothing to join, and every other row a choice of three", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));

    const first = within(panel).getByRole("listitem", { name: "תנאי 1" });
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });

    expect(within(first).queryByRole("combobox", { name: "חיבור לתנאי הקודם" })).toBeNull();
    const join = within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" });
    expect(
      within(join)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["וגם", "או", "או · קבוצה חדשה"]);
  });

  it("makes a row an alternative of the row above it, and reads the filter back in words", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת חלופה (או)" }));
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });
    expect(within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" })).toHaveValue("or");
    expect(second).toHaveAttribute("data-join", "or");
    await userEvent.selectOptions(within(second).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "disk");
    // Said while it is built, before it is applied.
    expect(
      within(panel)
        .getByText(/הסינון קורא/)
        .closest("p"),
    ).toHaveTextContent("מספר מכיל INC או שם טיקט מכיל disk");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));
    expect(filtersOf(lastRequest())).toEqual([
      { field: "number", operator: "contains", values: ["INC"] },
      { field: "name", operator: "contains", values: ["disk"], join: "or" },
    ]);
    expect(lastRequest().has("match")).toBe(false);
    // The chips are joined by the word that joins them, and the filter is read back under them.
    const chips = within(dialog).getByRole("list", { name: "התנאים שהוחלו" });
    expect(within(chips).getAllByRole("listitem")).toHaveLength(2);
    expect(within(chips).getByText("או")).toBeInTheDocument();
    expect(
      within(dialog)
        .getByText(/הסינון קורא/)
        .closest("p"),
    ).toHaveTextContent("מספר מכיל INC או שם טיקט מכיל disk");
  });

  it("starts a new group of criteria, which a record need only satisfy one of", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    await userEvent.type(
      within(within(panel).getByRole("listitem", { name: "תנאי 2" })).getByRole("textbox", {
        name: "ערך",
      }),
      "x",
    );
    await userEvent.click(within(panel).getByRole("button", { name: "+ קבוצה חדשה (או)" }));
    const third = within(panel).getByRole("listitem", { name: "תנאי 3" });
    expect(third).toHaveAttribute("data-join", "new");
    await userEvent.type(within(third).getByRole("textbox", { name: "ערך" }), "disk");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(3));
    expect(filtersOf(lastRequest()).map((item: SearchCondition) => item.join)).toEqual([
      undefined,
      undefined,
      "new",
    ]);
    expect(
      within(dialog)
        .getByText(/הסינון קורא/)
        .closest("p"),
    ).toHaveTextContent("(מספר מכיל INC וגם מספר מכיל x) או מספר מכיל disk");
  });

  it("changes how a row joins from the row itself", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "x");

    await userEvent.selectOptions(
      within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" }),
      "or",
    );
    expect(second).toHaveAttribute("data-join", "or");
    await userEvent.selectOptions(
      within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" }),
      "new",
    );
    expect(second).toHaveAttribute("data-join", "new");
    await userEvent.selectOptions(
      within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" }),
      "and",
    );
    expect(second).toHaveAttribute("data-join", "and");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));
    expect(filtersOf(lastRequest())[1]).not.toHaveProperty("join");
  });

  it("keeps a row's join when its field is changed", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת חלופה (או)" }));
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });

    await userEvent.selectOptions(within(second).getByRole("combobox", { name: "שדה" }), "status");

    expect(within(second).getByRole("combobox", { name: "חיבור לתנאי הקודם" })).toHaveValue("or");
  });

  it("takes an alternative or a group only after a first row", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.click(within(panel).getByRole("button", { name: "הסרת התנאי" }));

    expect(within(panel).queryAllByRole("listitem")).toHaveLength(0);
    expect(within(panel).getByRole("button", { name: "+ הוספת חלופה (או)" })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "+ קבוצה חדשה (או)" })).toBeDisabled();
    // A first row can still be added; it has nothing to join, whichever way it is asked for.
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    expect(
      within(within(panel).getByRole("listitem", { name: "תנאי 1" })).queryByRole("combobox", {
        name: "חיבור לתנאי הקודם",
      }),
    ).toBeNull();
  });

  it(`stops adding rows at ${MAX_CONDITIONS}, the most the server takes`, async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    for (let added = 1; added < MAX_CONDITIONS; added += 1) {
      await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    }

    expect(within(panel).getAllByRole("listitem")).toHaveLength(MAX_CONDITIONS);
    for (const name of ["+ הוספת תנאי", "+ הוספת חלופה (או)", "+ קבוצה חדשה (או)"]) {
      expect(within(panel).getByRole("button", { name })).toBeDisabled();
    }
  });

  it("opens on the conditions in force with the way each was joined", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת חלופה (או)" }));
    await userEvent.type(
      within(within(panel).getByRole("listitem", { name: "תנאי 2" })).getByRole("textbox", {
        name: "ערך",
      }),
      "x",
    );
    await userEvent.click(within(panel).getByRole("button", { name: "+ קבוצה חדשה (או)" }));
    await userEvent.type(
      within(within(panel).getByRole("listitem", { name: "תנאי 3" })).getByRole("textbox", {
        name: "ערך",
      }),
      "y",
    );
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(3));

    await userEvent.click(within(dialog).getAllByTitle("עריכת הסינון")[0] as HTMLElement);

    const reopened = within(dialog).getByRole("group", { name: "בניית סינון" });
    const join = (n: number) =>
      within(within(reopened).getByRole("listitem", { name: `תנאי ${n}` })).getByRole("combobox", {
        name: "חיבור לתנאי הקודם",
      });
    expect(join(2)).toHaveValue("or");
    expect(join(3)).toHaveValue("new");
  });

  it("puts a new group on a line of its own among the chips", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ קבוצה חדשה (או)" }));
    await userEvent.type(
      within(within(panel).getByRole("listitem", { name: "תנאי 2" })).getByRole("textbox", {
        name: "ערך",
      }),
      "x",
    );
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));

    const chips = within(dialog).getByRole("list", { name: "התנאים שהוחלו" });

    expect(chips.querySelector(".ops-filter__break")).not.toBeNull();
    expect(chips.querySelector('.ops-filter__link[data-join="new"]')).toHaveTextContent("או");
  });

  it("says 'and' between musts, and reads no 'or' back for a filter that has none", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    await userEvent.type(
      within(within(panel).getByRole("listitem", { name: "תנאי 2" })).getByRole("textbox", {
        name: "ערך",
      }),
      "x",
    );
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));

    const chips = within(dialog).getByRole("list", { name: "התנאים שהוחלו" });

    expect(within(chips).getByText("וגם")).toBeInTheDocument();
    expect(within(dialog).queryByText(/הסינון קורא/)).toBeNull();
  });

  it("asks for every condition unless it was told otherwise", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);

    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    const second = within(panel).getAllByRole("listitem")[1] as HTMLElement;
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "x");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));
    expect(lastRequest().has("match")).toBe(false);
  });

  it("removes a condition from its chip, on its own, and everything with 'נקה הכל'", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    const second = within(panel).getAllByRole("listitem")[1] as HTMLElement;
    await userEvent.selectOptions(within(second).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "disk");
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));

    await userEvent.click(within(dialog).getByRole("button", { name: /הסרת התנאי: מספר/ }));

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    expect(filtersOf(lastRequest())[0].field).toBe("name");

    await userEvent.click(within(dialog).getByRole("button", { name: "נקה הכל" }));

    await waitFor(() => expect(lastRequest().has("filters")).toBe(false));
    expect(within(dialog).queryByRole("list", { name: "התנאים שהוחלו" })).toBeNull();
  });

  it("clears the applied filter and the rows from inside the builder, which stays open", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));

    await userEvent.click(within(dialog).getByRole("button", { name: /סינון מתקדם/ }));
    const open = within(dialog).getByRole("group", { name: "בניית סינון" });
    await userEvent.click(within(open).getByRole("button", { name: "ניקוי הסינון" }));

    await waitFor(() => expect(lastRequest().has("filters")).toBe(false));
    expect(within(dialog).queryByRole("list", { name: "התנאים שהוחלו" })).toBeNull();
    const rows = within(open).getAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(within(rows[0] as HTMLElement).getByRole("textbox", { name: "ערך" })).toHaveValue("");
  });

  it("takes a chip out without changing what the others mean", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    // number has INC, and (name has disk or name has net)
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });
    await userEvent.selectOptions(within(second).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "disk");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת חלופה (או)" }));
    const third = within(panel).getByRole("listitem", { name: "תנאי 3" });
    await userEvent.selectOptions(within(third).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(third).getByRole("textbox", { name: "ערך" }), "net");
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(3));

    // Without "disk" the "net" is a condition of its own: INC and net - not INC or net.
    await userEvent.click(
      within(dialog).getByRole("button", { name: /הסרת התנאי: שם טיקט מכיל disk/ }),
    );

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));
    expect(filtersOf(lastRequest())).toEqual([
      { field: "number", operator: "contains", values: ["INC"] },
      { field: "name", operator: "contains", values: ["net"] },
    ]);
  });

  it("makes the next chip the first when the first is taken out", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ קבוצה חדשה (או)" }));
    const second = within(panel).getByRole("listitem", { name: "תנאי 2" });
    await userEvent.selectOptions(within(second).getByRole("combobox", { name: "שדה" }), "name");
    await userEvent.type(within(second).getByRole("textbox", { name: "ערך" }), "disk");
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(2));

    await userEvent.click(
      within(dialog).getByRole("button", { name: /הסרת התנאי: מספר מכיל INC/ }),
    );

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    // It stands alone now: it has nothing to join, so it says no join.
    expect(filtersOf(lastRequest())).toEqual([
      { field: "name", operator: "contains", values: ["disk"] },
    ]);
  });

  it("takes a row out of the builder on the same rule", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת תנאי" }));
    await userEvent.click(within(panel).getByRole("button", { name: "+ הוספת חלופה (או)" }));
    expect(within(panel).getByRole("listitem", { name: "תנאי 3" })).toHaveAttribute(
      "data-join",
      "or",
    );

    // Row 2 began a term and row 3 was its alternative: without row 2, row 3 is a term of its own.
    await userEvent.click(
      within(within(panel).getByRole("listitem", { name: "תנאי 2" })).getByRole("button", {
        name: "הסרת התנאי",
      }),
    );

    const rows = within(panel).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveAttribute("data-join", "and");
  });

  it("opens on the conditions in force when a chip is pressed, to change them", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "disk");
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));

    await userEvent.click(within(dialog).getByTitle("עריכת הסינון"));

    const reopened = within(dialog).getByRole("group", { name: "בניית סינון" });
    expect(within(reopened).getByRole("textbox", { name: "ערך" })).toHaveValue("disk");
  });

  it("goes back to the first page when a condition is applied", async () => {
    const dialog = await openIncidents();
    await userEvent.click(within(dialog).getByRole("button", { name: "העמוד הבא" }));
    await waitFor(() => expect(lastRequest().get("offset")).toBe("10"));
    const panel = await openBuilder(dialog);

    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await apply(panel);

    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));
    expect(lastRequest().get("offset")).toBe("0");
  });

  it("is rebuilt for another list: what was built for one means nothing to the others", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await apply(panel);
    await waitFor(() => expect(filtersOf(lastRequest())).toHaveLength(1));

    await userEvent.click(within(dialog).getByRole("tab", { name: "תקלות" }));

    await waitFor(() => expect(lastRequest().get("filters")).toBeNull());
    expect(seen).toContain("/api/analytics/problems/search-fields");
    expect(within(dialog).queryByRole("list", { name: "התנאים שהוחלו" })).toBeNull();
  });

  it("says the reason the server gave when it cannot do the filter, and offers no second try", async () => {
    const dialog = await openIncidents();
    const panel = await openBuilder(dialog);
    refuse = "אי אפשר לסנן או למיין לפי השדה הזה ברשימה הזאת.";

    await userEvent.type(within(panel).getByRole("textbox", { name: "ערך" }), "INC");
    await apply(panel);

    expect(await within(dialog).findByText(refuse)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "נסה שוב" })).toBeNull();
  });
});

describe("the headings of a search list", () => {
  it("order it on a press: ascending, descending, off", async () => {
    const dialog = await openIncidents();
    const heading = await within(dialog).findByRole("button", { name: "מספר" });

    await userEvent.click(heading);
    await waitFor(() => expect(lastRequest().get("sort")).toBe("number:asc"));
    expect(within(dialog).getByRole("columnheader", { name: "מספר" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );

    await userEvent.click(within(dialog).getByRole("button", { name: "מספר" }));
    await waitFor(() => expect(lastRequest().get("sort")).toBe("number:desc"));
    expect(within(dialog).getByRole("columnheader", { name: "מספר" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );

    await userEvent.click(within(dialog).getByRole("button", { name: "מספר" }));
    await waitFor(() => expect(lastRequest().has("sort")).toBe(false));
    expect(within(dialog).getByRole("columnheader", { name: "מספר" })).toHaveAttribute(
      "aria-sort",
      "none",
    );
  });

  it("order by the field a column stands for, which is not always its own name", async () => {
    const dialog = await openIncidents();

    await userEvent.click(await within(dialog).findByRole("button", { name: "נפתח בתאריך" }));

    await waitFor(() => expect(lastRequest().get("sort")).toBe("opened:asc"));
  });

  it("go back to the first page when the order changes", async () => {
    const dialog = await openIncidents();
    await userEvent.click(within(dialog).getByRole("button", { name: "העמוד הבא" }));
    await waitFor(() => expect(lastRequest().get("offset")).toBe("10"));

    await userEvent.click(await within(dialog).findByRole("button", { name: "שם טיקט" }));

    await waitFor(() => expect(lastRequest().get("sort")).toBe("name:asc"));
    expect(lastRequest().get("offset")).toBe("0");
  });

  it("are plain words for a column the server does not order by (and before it has said)", async () => {
    const dialog = await openIncidents();
    await within(dialog).findByRole("button", { name: "מספר" });

    // The list has no `service` or `project` field in this fixture, so those headings stay words.
    expect(within(dialog).queryByRole("button", { name: "שירות" })).toBeNull();
    expect(within(dialog).getByRole("columnheader", { name: "שירות" })).not.toHaveAttribute(
      "aria-sort",
    );
  });

  it("start again, unordered, in another list", async () => {
    const dialog = await openIncidents();
    await userEvent.click(await within(dialog).findByRole("button", { name: "מספר" }));
    await waitFor(() => expect(lastRequest().get("sort")).toBe("number:asc"));

    await userEvent.click(within(dialog).getByRole("tab", { name: "בקשות" }));

    await waitFor(() => expect(lastRequest().has("sort")).toBe(false));
  });
});

describe("what the stylesheet says of the search dialog", () => {
  it("has no literal colour of its own in the new rules: variables only, so both themes follow", async () => {
    const { readSheet } = await import("./cssSupport");
    const sheet = readSheet("dashboards.css");
    const rules = [...sheet.matchAll(/\.ops-filter[^{]*\{[^}]*\}/g)].map((match) => match[0]);

    expect(rules.length).toBeGreaterThan(10);
    for (const rule of rules) expect(rule).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });
});
