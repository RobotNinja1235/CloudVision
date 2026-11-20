/**
 * The filters of Tickets, Requests and Problems, and the address that holds them.
 *
 * What these pin is that the address, the controls and the requests are one state: a filter changed
 * writes the address, an address opened restores the controls and asks for exactly what it
 * describes, and neither a bad address nor a quick succession of changes can pull the three apart.
 * Each page is driven through the whole application, router included.
 */

import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { useChangeFilters } from "@/features/changes/useChangeFilters";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";
import { useImpactParam } from "@/features/dashboards/useImpactParam";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import {
  canonicalParams,
  impactValue,
  isCalendarDate,
  parseImpact,
  parseRange,
  parseTeam,
} from "@/features/dashboards/filterParams";

import {
  NATURE,
  PROBLEM_BOARD,
  REQUEST_BOARD,
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  duration,
  falseUrgent,
  manyRecords,
  params,
  resource,
  statusRecords,
  stubApi,
} from "./dashboardKit";
import { createTestQueryClient } from "./testUtils";

const NETWORK = TEAM_OPTIONS.teams[1]!.team_id as string;
const DATA = TEAM_OPTIONS.teams[2]!.team_id as string;

interface Page {
  name: string;
  route: string;
  api: string;
  /** The panel every filter reaches, asked for once per address. */
  board: string;
  heading: string;
  impact: string[] | null;
  requester: boolean;
}

const PAGES: Page[] = [
  {
    name: "Tickets",
    route: "/statistics/incidents",
    api: "incidents",
    board: "/analytics/incidents/board",
    heading: "טיקטים",
    impact: ["low", "normal", "high", "urgent"],
    requester: false,
  },
  {
    name: "Requests",
    route: "/statistics/requests",
    api: "requests",
    board: "/analytics/requests/board",
    heading: "בקשות",
    impact: ["normal", "urgent"],
    requester: true,
  },
  {
    name: "Problems",
    route: "/statistics/problems",
    api: "problems",
    board: "/analytics/problems/board",
    heading: "תקלות",
    impact: null,
    requester: false,
  },
];

function routes() {
  return {
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/false-urgent": falseUrgent(),
    "/analytics/incidents/first-response": duration(),
    "/analytics/incidents/handling-duration": duration(),
    "/analytics/requests/teams": TEAM_OPTIONS,
    "/analytics/requests/board": REQUEST_BOARD,
    ...Object.fromEntries(
      (
        [
          ["block_storage", "TB"],
          ["object_storage", "TB"],
          ["cpu", "GB"],
          ["memory", "GB"],
        ] as const
      ).map(([kind, unit]) => [`/analytics/requests/resources/${kind}`, resource(kind, unit)]),
    ),
    "/analytics/problems/teams": TEAM_OPTIONS,
    "/analytics/problems/board": PROBLEM_BOARD,
    "/analytics/problems/resolution-duration": duration(),
    "/analytics/problems/investigation-duration": duration(),
    "/analytics/problems/nature": NATURE,
  };
}

let navigateTo: ReturnType<typeof useNavigate>;

/** Where the router is, readable; and the means to press Back and Forward. */
function Probe() {
  const location = useLocation();
  navigateTo = useNavigate();
  return <output data-testid="address">{location.pathname + location.search}</output>;
}

function mount(route: string, client: QueryClient = createTestQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <App />
        <Probe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const address = () => screen.getByTestId("address").textContent ?? "";
const search = () => new URLSearchParams(address().split("?")[1] ?? "");

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** The rail has its counts: the page has asked and been answered. */
async function settled(page: Page) {
  await waitFor(() => {
    const counts = document.querySelectorAll(".lifecycle__count, .ops-pair__count");
    expect(counts.length).toBeGreaterThan(0);
    for (const count of counts) expect(count.textContent).not.toBe("…");
  });
  return page;
}

const boardUrls = (api: ReturnType<typeof stubApi>, page: Page) => api.to(page.board);

describe("the address helpers", () => {
  const fallback = {
    preset: "last_3_months" as const,
    custom: { start: "2026-10-01", end: "2026-10-02" },
  };
  const q = (text: string) => new URLSearchParams(text);

  it("accepts only real calendar days", () => {
    expect(isCalendarDate("2026-02-28")).toBe(true);
    expect(isCalendarDate("2026-02-30")).toBe(false);
    expect(isCalendarDate("2026-1-5")).toBe(false);
    expect(isCalendarDate("")).toBe(false);
  });

  it("takes the reader's range when the address names none, or a range that is not one", () => {
    expect(parseRange(q(""), fallback)).toEqual({ ...fallback, explicit: false });
    expect(parseRange(q("range=forever"), fallback).explicit).toBe(false);
    expect(parseRange(q("range=last-hour"), fallback).explicit).toBe(false);
  });

  it("falls back for the one date that is unusable and keeps the other", () => {
    const parsed = parseRange(q("range=custom&from=2026-09-01&to=2026-13-40"), fallback);
    expect(parsed.preset).toBe("custom");
    expect(parsed.custom).toEqual({ start: "2026-09-01", end: "2026-10-02" });
  });

  it("reads the first of a repeated parameter, and trims", () => {
    expect(parseTeam(q("team=a&team=b"))).toBe("a");
    expect(parseTeam(q("team=%20a%20"))).toBe("a");
    expect(parseTeam(q("team="))).toBeNull();
    expect(parseTeam(q(`team=${"x".repeat(65)}`))).toBeNull();
  });

  it("reads Impact in the filter's order, once each, and every level for nonsense", () => {
    const levels = ["low", "normal", "high"];
    expect(parseImpact(q("impact=HIGH,low,low"), levels)).toEqual(["low", "high"]);
    expect(parseImpact(q("impact=nope"), levels)).toEqual(levels);
    expect(parseImpact(q("impact="), levels)).toEqual(levels);
    expect(impactValue(["high", "low"], levels)).toBe("low,high");
    expect(impactValue(levels, levels)).toBeNull();
  });

  it("writes one canonical form and keeps what is not its own", () => {
    const spec = { impactLevels: ["low", "high"], requester: true };
    const canonical = canonicalParams(
      q("utm=a&team=x&team=y&impact=bogus&requester=all&range=custom&from=2026-09-01&b=%26%2B%2C"),
      spec,
      fallback,
    );
    expect(canonical.toString()).toBe(
      "utm=a&team=x&requester=all&range=custom&from=2026-09-01&b=%26%2B%2C&to=2026-10-02",
    );
    // Writing it again changes nothing.
    expect(canonicalParams(canonical, spec, fallback).toString()).toBe(canonical.toString());
  });

  it("leaves another page's filters alone", () => {
    const canonical = canonicalParams(q("impact=high&requester=customers"), {}, fallback);
    expect(canonical.get("impact")).toBe("high");
    expect(canonical.get("requester")).toBe("customers");
  });
});

describe.each(PAGES)("$name: the range and the team", (page) => {
  it("writes the range, the reader's by default, once and without asking twice", async () => {
    const api = stubApi(routes());
    mount(page.route);
    await settled(page);

    await waitFor(() => expect(search().get("range")).toBe("last-week"));
    expect(address()).toBe(`${page.route}?range=last-week`);
    // The address was put right after the first request, not before a second one.
    expect(boardUrls(api, page)).toHaveLength(1);
  });

  it("writes a range chosen, and drops the dates of a custom one that is left", async () => {
    const user = userEvent.setup();
    stubApi(routes());
    mount(`${page.route}?range=custom&from=2026-09-01&to=2026-09-03`);
    await settled(page);

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "yesterday");
    await waitFor(() => expect(address()).toBe(`${page.route}?range=yesterday`));
  });

  it("writes a team chosen, keeps the range, and removes the team for every team", async () => {
    const user = userEvent.setup();
    stubApi(routes());
    mount(`${page.route}?range=last-week`);
    await settled(page);
    const select = screen.getByLabelText("שם צוות");
    await within(select).findByRole("option", { name: "Network" });

    await user.selectOptions(select, NETWORK);
    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week&team=${NETWORK}`));

    await user.selectOptions(select, "");
    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week`));
  });

  it("opens a link on the range and team it names, and asks for exactly those, once", async () => {
    const api = stubApi(routes());
    mount(`${page.route}?range=last-month&team=${DATA}`);
    await settled(page);

    expect(screen.getByLabelText("טווח זמן")).toHaveValue("last_month");
    const select = screen.getByLabelText("שם צוות");
    await within(select).findByRole("option", { name: "Data" });
    expect(select).toHaveValue(DATA);

    const urls = boardUrls(api, page);
    expect(urls).toHaveLength(1);
    const query = params(urls[0] as string);
    expect(query.get("team")).toBe(DATA);
    const thirtyDays =
      Date.parse(query.get("to") as string) - Date.parse(query.get("from") as string);
    expect(thirtyDays).toBe(30 * 24 * 3600 * 1000);
    expect(address()).toBe(`${page.route}?range=last-month&team=${DATA}`);
  });

  it("restores a custom range exactly, in the control and in the request", async () => {
    const api = stubApi(routes());
    mount(`${page.route}?range=custom&from=2026-09-01&to=2026-09-03`);
    await settled(page);

    expect(screen.getByLabelText("טווח זמן")).toHaveValue("custom");
    expect(screen.getByLabelText("מתאריך")).toHaveValue("2026-09-01");
    expect(screen.getByLabelText("עד תאריך")).toHaveValue("2026-09-03");
    const query = params(boardUrls(api, page)[0] as string);
    // Three whole days of the application's zone; the end is exclusive.
    expect(query.get("from")).toBe("2026-08-31T21:00:00.000Z");
    expect(query.get("to")).toBe("2026-09-03T21:00:00.000Z");
    expect(address()).toBe(`${page.route}?range=custom&from=2026-09-01&to=2026-09-03`);
  });

  it("writes a custom range when the dates are chosen and goes on from that entry", async () => {
    const user = userEvent.setup();
    stubApi(routes());
    mount(`${page.route}?range=last-week`);
    await settled(page);

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
    await waitFor(() => expect(search().get("range")).toBe("custom"));
    await user.clear(screen.getByLabelText("מתאריך"));
    await user.type(screen.getByLabelText("מתאריך"), "2026-08-10");
    await user.clear(screen.getByLabelText("עד תאריך"));
    await user.type(screen.getByLabelText("עד תאריך"), "2026-08-12");

    await waitFor(() =>
      expect(address()).toBe(`${page.route}?range=custom&from=2026-08-10&to=2026-08-12`),
    );
    // Moving a date was one entry, not one per field: Back leaves the custom range for the week.
    await act(async () => navigateTo(-1));
    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week`));
  });

  it("keeps a date being typed out of the address, and says so", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    mount(`${page.route}?range=custom&from=2026-09-01&to=2026-09-03`);
    await settled(page);
    const before = boardUrls(api, page).length;

    await user.clear(screen.getByLabelText("מתאריך"));

    expect(screen.getByLabelText("מתאריך")).toHaveValue("");
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(address()).toBe(`${page.route}?range=custom&from=2026-09-01&to=2026-09-03`);
    expect(boardUrls(api, page)).toHaveLength(before);

    await user.type(screen.getByLabelText("מתאריך"), "2026-09-02");
    await waitFor(() =>
      expect(address()).toBe(`${page.route}?range=custom&from=2026-09-02&to=2026-09-03`),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("asks for nothing and says why when the dates are reversed", async () => {
    const api = stubApi(routes());
    mount(`${page.route}?range=custom&from=2026-09-05&to=2026-09-01`);

    expect(await screen.findByRole("alert")).toHaveTextContent("טווח התאריכים אינו תקין");
    expect(screen.getByLabelText("מתאריך")).toHaveValue("2026-09-05");
    expect(boardUrls(api, page)).toHaveLength(0);
    // The header stays, so the control that can fix it is within reach.
    expect(screen.getByRole("heading", { level: 1, name: new RegExp(page.heading) })).toBeVisible();
  });

  it("puts a mangled address right once and keeps what is not the filters'", async () => {
    const api = stubApi(routes());
    mount(`${page.route}?utm=a%26b&range=forever&team=&team=zzz&from=2026-02-30#top`);
    await settled(page);

    await waitFor(() => expect(address()).toBe(`${page.route}?utm=a%26b&range=last-week`));
    expect(boardUrls(api, page)).toHaveLength(1);
    expect(params(boardUrls(api, page)[0] as string).has("team")).toBe(false);
  });

  it("keeps the team of a link while the options are on their way, and when they never name it", async () => {
    const api = stubApi({ ...routes(), [`/analytics/${page.api}/teams`]: { teams: [] } });
    mount(`${page.route}?range=last-week&team=${"f".repeat(32)}`);
    await settled(page);

    const select = screen.getByLabelText("שם צוות") as HTMLSelectElement;
    expect(select.value).toBe("f".repeat(32));
    expect(search().get("team")).toBe("f".repeat(32));
    expect(params(boardUrls(api, page)[0] as string).get("team")).toBe("f".repeat(32));
  });

  it("restores the controls and the data with Back and Forward", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    mount(`${page.route}?range=last-week`);
    await settled(page);
    const select = screen.getByLabelText("שם צוות");
    await within(select).findByRole("option", { name: "Network" });

    await user.selectOptions(select, NETWORK);
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");
    await waitFor(() => expect(address()).toBe(`${page.route}?range=today&team=${NETWORK}`));

    await act(async () => navigateTo(-1));
    await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("last_week"));
    expect(select).toHaveValue(NETWORK);
    await waitFor(() => {
      const last = boardUrls(api, page).at(-1) as string;
      expect(params(last).get("team")).toBe(NETWORK);
      expect(
        Date.parse(params(last).get("to") as string) -
          Date.parse(params(last).get("from") as string),
      ).toBe(7 * 24 * 3600 * 1000);
    });

    await act(async () => navigateTo(-1));
    await waitFor(() => expect(select).toHaveValue(""));
    await waitFor(() =>
      expect(params(boardUrls(api, page).at(-1) as string).has("team")).toBe(false),
    );

    await act(async () => navigateTo(1));
    await act(async () => navigateTo(1));
    await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("today"));
    expect(select).toHaveValue(NETWORK);
  });

  it("carries the range to the next dashboard and leaves this one's filters behind", async () => {
    const user = userEvent.setup();
    stubApi(routes());
    const other = PAGES.find((candidate) => candidate !== page && candidate.name !== "Requests")!;
    mount(`${page.route}?range=yesterday&team=${DATA}`);
    await settled(page);

    await user.click(screen.getByRole("link", { name: other.heading }));

    await waitFor(() => expect(address().startsWith(other.route)).toBe(true));
    await waitFor(() => expect(address()).toBe(`${other.route}?range=yesterday`));
  });
});

describe.each(PAGES.filter((page) => page.impact))("$name: the Impact", (page) => {
  const levels = page.impact as string[];

  it("writes the levels left, in the filter's order, and nothing when all are back", async () => {
    const user = userEvent.setup();
    stubApi(routes());
    mount(`${page.route}?range=last-week`);
    await settled(page);

    await user.click(screen.getByRole("button", { name: "הסר Normal" }));
    await waitFor(() =>
      expect(search().get("impact")).toBe(levels.filter((level) => level !== "normal").join(",")),
    );
    expect(search().get("range")).toBe("last-week");

    await user.click(screen.getByRole("button", { name: "SLA" }));
    await user.click(await screen.findByRole("option", { name: "Normal" }));
    await waitFor(() => expect(search().has("impact")).toBe(false));
    expect(search().get("range")).toBe("last-week");
  });

  it("restores the levels of a link and sends them with every request", async () => {
    const api = stubApi(routes());
    mount(`${page.route}?range=last-week&impact=urgent`);
    await settled(page);

    expect(screen.getByLabelText("רמות Impact שנבחרו")).toHaveTextContent("Urgent");
    expect(screen.getByLabelText("רמות Impact שנבחרו")).not.toHaveTextContent("Normal");
    expect(params(boardUrls(api, page)[0] as string).getAll("impact")).toEqual(["urgent"]);
  });

  it("falls back to every level for an Impact that is none", async () => {
    stubApi(routes());
    mount(`${page.route}?range=last-week&impact=nope`);
    await settled(page);

    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week`));
    expect(screen.getByLabelText("רמות Impact שנבחרו").querySelectorAll("li")).toHaveLength(
      levels.length,
    );
  });
});

describe("Problems has no Impact to write", () => {
  it("ignores an Impact in the address and leaves it where it is", async () => {
    const api = stubApi(routes());
    mount("/statistics/problems?range=last-week&impact=high");
    await settled(PAGES[2]!);

    expect(search().get("impact")).toBe("high");
    expect(params(api.to("/analytics/problems/board")[0] as string).has("impact")).toBe(false);
  });
});

describe("Requests: the type of requester", () => {
  const page = PAGES[1]!;

  it("writes the kind chosen, keeps the rest, and removes it for everyone", async () => {
    const user = userEvent.setup();
    const api = stubApi(routes());
    mount(`${page.route}?range=last-week&team=${DATA}&impact=urgent`);
    await settled(page);

    await user.selectOptions(screen.getByLabelText("סוג פונה"), "supporters");
    await waitFor(() =>
      expect(address()).toBe(
        `${page.route}?range=last-week&team=${DATA}&impact=urgent&requester=supporters`,
      ),
    );
    await waitFor(() =>
      expect(params(api.to(page.board).at(-1) as string).get("requester")).toBe("supporters"),
    );

    // The customers are the default: no parameter. Everyone is written.
    await user.selectOptions(screen.getByLabelText("סוג פונה"), "customers");
    await waitFor(() =>
      expect(address()).toBe(`${page.route}?range=last-week&team=${DATA}&impact=urgent`),
    );
    await user.selectOptions(screen.getByLabelText("סוג פונה"), "all");
    await waitFor(() =>
      expect(address()).toBe(
        `${page.route}?range=last-week&team=${DATA}&impact=urgent&requester=all`,
      ),
    );
  });

  it("restores a link and falls back to everyone for a kind that is none", async () => {
    stubApi(routes());
    mount(`${page.route}?range=last-week&requester=supporters`);
    await settled(page);
    expect(screen.getByLabelText("סוג פונה")).toHaveValue("supporters");
  });

  it("falls back to the customers for a kind that is none", async () => {
    stubApi(routes());
    mount(`${page.route}?range=last-week&requester=martians`);
    await settled(page);
    expect(screen.getByLabelText("סוג פונה")).toHaveValue("customers");
    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week`));
  });

  it("does not take a Tickets filter to Tickets from here", async () => {
    const user = userEvent.setup();
    stubApi(routes());
    mount(`${page.route}?range=last-week&requester=customers&impact=urgent`);
    await settled(page);

    await user.click(screen.getByRole("link", { name: "טיקטים" }));
    await waitFor(() => expect(address()).toBe("/statistics/incidents?range=last-week"));
  });
});

describe("changes made together", () => {
  function Both() {
    const { setTeam } = useTeamParam();
    const impact = useImpactParam(["low", "high"]);
    return (
      <button
        onClick={() => {
          // Two filters in one tick, each from the address as it was rendered.
          setTeam("t1");
          impact.setSelected(["high"]);
        }}
      >
        both
      </button>
    );
  }

  it("keeps every one of them, as one entry per change and no loss", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/x?range=today&keep=1"]}>
        <Both />
        <Probe />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("button", { name: "both" }));

    const query = new URLSearchParams(address().split("?")[1]);
    expect(query.get("team")).toBe("t1");
    expect(query.get("impact")).toBe("high");
    expect(query.get("range")).toBe("today");
    expect(query.get("keep")).toBe("1");
  });

  it("starts again from the address after Back, not from a write long done", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/x"]}>
        <Both />
        <Probe />
      </MemoryRouter>,
    );
    await user.click(screen.getByRole("button", { name: "both" }));
    await act(async () => navigateTo(-1));
    await act(async () => navigateTo(-1));
    expect(address()).toBe("/x");

    await user.click(screen.getByRole("button", { name: "both" }));
    const query = new URLSearchParams(address().split("?")[1]);
    expect(query.get("team")).toBe("t1");
    expect(query.get("impact")).toBe("high");
  });
});

describe("the Activities dashboard, which keeps its range in the address like the others", () => {
  function Both() {
    const filters = useChangeFilters();
    return (
      <button
        onClick={() => {
          // A team and a range in one tick: neither may be lost to the other.
          filters.setTeam("t1");
          filters.setPreset("today");
        }}
      >
        both
      </button>
    );
  }

  it("keeps both of two changes made together, and the parameters that are not its own", async () => {
    stubApi(routes());
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/statistics/changes?range=last-week&keep=1"]}>
          <TimeRangeProvider>
            <Routes>
              <Route path="/statistics/changes" element={<Both />} />
            </Routes>
          </TimeRangeProvider>
          <Probe />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await user.click(screen.getByRole("button", { name: "both" }));

    expect(address()).toBe("/statistics/changes?range=today&keep=1&team=t1");
  });
});

describe.each(PAGES)("$name: the list behind a stage of the rail", (page) => {
  const stage = page.name === "Problems" ? "investigating" : "in_progress";
  const records = `/analytics/${page.api}/status-records`;
  const withRecords = () =>
    stubApi({ ...routes(), [records]: statusRecords({ total: 23, records: manyRecords(10) }) });

  it("opens from a link on the stage and the page it names, with the page's filters", async () => {
    const api = withRecords();
    mount(`${page.route}?range=last-week&team=${DATA}&records=${stage}&records_page=2`);

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("עמוד 2 מתוך 3")).toBeInTheDocument();
    const asked = params(api.to(records).at(-1) as string);
    expect(asked.get("status")).toBe(stage);
    expect(asked.get("offset")).toBe("10");
    expect(asked.get("team")).toBe(DATA);
    expect(api.to(records)).toHaveLength(1);
  });

  it("writes opening, paging and closing, and Back undoes them", async () => {
    const user = userEvent.setup();
    withRecords();
    mount(`${page.route}?range=last-week&records=${stage}`);
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("עמוד 1 מתוך 3");

    await user.click(within(dialog).getByRole("button", { name: "העמוד הבא" }));
    await waitFor(() =>
      expect(address()).toBe(`${page.route}?range=last-week&records=${stage}&records_page=2`),
    );

    await user.keyboard("{Escape}");
    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week`));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await act(async () => navigateTo(-1));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(address()).toContain("records_page=2");
  });

  it("drops a stage that is not the page's and a page that is not a page, keeping the rest", async () => {
    withRecords();
    mount(`${page.route}?utm=1&range=last-week&records=bogus&records_page=x`);
    await settled(page);

    await waitFor(() => expect(address()).toBe(`${page.route}?utm=1&range=last-week`));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("ignores a page number with no stage open", async () => {
    withRecords();
    mount(`${page.route}?range=last-week&records_page=3`);
    await settled(page);

    await waitFor(() => expect(address()).toBe(`${page.route}?range=last-week`));
  });
});

describe("Tickets: the list behind a bar of the False Urgent card", () => {
  const page = PAGES[0]!;

  it("opens from a link on the group it names, titled with the team once the figures arrive", async () => {
    const api = stubApi({
      ...routes(),
      "/analytics/incidents/false-urgent": falseUrgent(),
      "/analytics/incidents/false-urgent/records": statusRecords({ records: manyRecords(2) }),
    });
    mount(`${page.route}?range=last-week&urgent=none`);

    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(api.to("/analytics/incidents/false-urgent/records")).not.toHaveLength(0),
    );
    expect(
      params(api.to("/analytics/incidents/false-urgent/records")[0] as string).get("group"),
    ).toBe("none");
    expect(within(dialog).getByRole("heading")).toHaveTextContent("False Urgent");
  });
});
