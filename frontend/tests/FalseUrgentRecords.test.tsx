import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { cloneElement, type ReactElement } from "react";
import type * as Recharts from "recharts";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import {
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  duration,
  falseUrgent,
  manyRecords,
  params,
  statusRecords,
  stubApi,
  team,
} from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * A bar of the False Urgent card opens that team's tickets.
 *
 * The chart is given a size (jsdom lays nothing out) so the bars are drawn for real, and the whole
 * page is mounted: what is pinned is the path from a click on a bar to the request the server
 * receives and the list the reader sees - by the team the bar belongs to, or `none` for the bar of
 * the tickets nobody was assigned.
 */
vi.mock("recharts", async (original) => {
  const library = await original<typeof Recharts>();
  return {
    ...library,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children, { width: 640, height: 320 } as object),
  };
});

const ROUTE = "/statistics/incidents";

const NETWORK = "n".repeat(32);

function api(records: unknown[] = manyRecords(5)) {
  return stubApi({
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/first-response": duration(),
    "/analytics/incidents/handling-duration": duration(),
    "/analytics/incidents/false-urgent": falseUrgent({
      teams: [
        { ...team("Network", NETWORK), count: 5 },
        { team_id: null, team_name: null, mapping_status: "none" as const, count: 2 },
      ],
      total: 7,
    }),
    "/analytics/incidents/false-urgent/records": statusRecords({
      status_key: "false_urgent",
      status_label: "False Urgent",
      total: 5,
      date_kind: "created",
      records,
    }),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function card() {
  const region = await screen.findByRole("region", { name: "כמות False Urgent לפי צוות" });
  await waitFor(() => expect(region.querySelectorAll(".ops-bar-button")).toHaveLength(2));
  return region;
}

describe("the False Urgent bars", () => {
  it("open the tickets of the team the bar belongs to", async () => {
    const user = userEvent.setup();
    const asked = api();
    renderWithProviders(<App />, { route: ROUTE });

    const region = await card();
    await user.click(within(region).getByRole("button", { name: /Network: 5/ }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading")).toHaveTextContent("False Urgent · Network");
    expect(await within(dialog).findByText("INC0000001")).toBeInTheDocument();
    // The date column says it is the creation time: that is what the card's range is applied to.
    expect(within(dialog).getByRole("columnheader", { name: "נפתחה בתאריך" })).toBeInTheDocument();
    const url = asked.to("/analytics/incidents/false-urgent/records").slice(-1)[0] as string;
    expect(params(url).get("group")).toBe(NETWORK);
    expect(params(url).get("offset")).toBe("0");
  });

  it("say each ticket's status, a column no other list has", async () => {
    const user = userEvent.setup();
    api(
      manyRecords(1).map((record) => ({
        ...record,
        state_key: "in_progress",
        state_label: "בטיפול",
      })),
    );
    renderWithProviders(<App />, { route: ROUTE });

    await user.click(within(await card()).getByRole("button", { name: /Network: 5/ }));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByRole("columnheader", { name: "סטטוס" })).toBeInTheDocument();
    expect(within(dialog).getByText("בטיפול")).toBeInTheDocument();
  });

  it("lists the columns in the owner's order", async () => {
    const user = userEvent.setup();
    api();
    renderWithProviders(<App />, { route: ROUTE });

    await user.click(within(await card()).getByRole("button", { name: /Network: 5/ }));

    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("INC0000001");
    expect(
      within(dialog)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["מספר", "שם טיקט", "סטטוס", "צוות", "שירות", "פרויקט", "SLA", "נפתחה בתאריך"]);
  });

  it("ask for the tickets with no team by the word the server knows them by", async () => {
    const user = userEvent.setup();
    const asked = api();
    renderWithProviders(<App />, { route: ROUTE });

    const region = await card();
    await user.click(within(region).getByRole("button", { name: /ללא צוות משויך: 2/ }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading")).toHaveTextContent("False Urgent · ללא צוות משויך");
    await waitFor(() =>
      expect(asked.to("/analytics/incidents/false-urgent/records")).not.toHaveLength(0),
    );
    const url = asked.to("/analytics/incidents/false-urgent/records").slice(-1)[0] as string;
    expect(params(url).get("group")).toBe("none");
  });

  it("carry the page's team and Impact into the list, as into the chart", async () => {
    const user = userEvent.setup();
    const asked = api();
    renderWithProviders(<App />, { route: `${ROUTE}?team=${NETWORK}&impact=low,normal` });

    await user.click(within(await card()).getByRole("button", { name: /Network: 5/ }));
    await screen.findByRole("dialog");

    await waitFor(() =>
      expect(asked.to("/analytics/incidents/false-urgent/records")).not.toHaveLength(0),
    );
    const url = asked.to("/analytics/incidents/false-urgent/records").slice(-1)[0] as string;
    expect(params(url).get("team")).toBe(NETWORK);
    expect(params(url).getAll("impact")).toEqual(["low", "normal"]);
  });
});
