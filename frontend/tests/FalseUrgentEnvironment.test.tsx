import { screen, within } from "@testing-library/react";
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
  stubApi,
  team,
} from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * The False Urgent card is an AND on the environment: a ticket in Production is not a false
 * urgent, and one whose environment is empty or unlisted is *unknown* - said, counted apart, never
 * added to a bar. When the SLA pull is off the card says that, not "not read yet".
 */
vi.mock("recharts", async (original) => {
  const library = await original<typeof Recharts>();
  return {
    ...library,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children, { width: 640, height: 320 } as object),
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function open(card: Record<string, unknown>) {
  stubApi({
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/first-response": duration(),
    "/analytics/incidents/handling-duration": duration(),
    "/analytics/incidents/false-urgent": card,
  });
  renderWithProviders(<App />, { route: "/statistics/incidents" });
  return screen.findByRole("region", { name: "כמות False Urgent לפי צוות" });
}

describe("the False Urgent card and the environment", () => {
  it("says how many tickets have an environment nobody can read, and that they are not counted", async () => {
    const region = within(
      await open(
        falseUrgent({
          status: "partial",
          reason: "environment_unknown",
          environment_unknown_count: 4,
          teams: [{ ...team("Network"), count: 3 }],
          total: 3,
        }),
      ),
    );

    expect(
      await region.findByText(/4 טיקטים עומדים בתנאי הבסיס אך הסביבה שלהם ריקה או לא מוכרת/),
    ).toBeInTheDocument();
    expect(region.getByText(/אינם נספרים כ-False Urgent/)).toBeInTheDocument();
  });

  it("says that tickets with no environment were counted, where the instance has none", async () => {
    const region = within(
      await open(
        falseUrgent({
          environment_unknown_count: 4,
          unknown_counted: true,
          teams: [{ ...team("Network"), count: 4 }],
          total: 4,
        }),
      ),
    );

    expect(
      await region.findByText(/4 מהטיקטים שנספרו אין להם סביבה ב-ServiceNow \(השדה ריק\)/),
    ).toBeInTheDocument();
    expect(region.queryByText(/אינם נספרים כ-False Urgent/)).not.toBeInTheDocument();
  });

  it("says how many are in Production and so are not counted", async () => {
    const region = within(
      await open(
        falseUrgent({
          production_excluded_count: 6,
          teams: [{ ...team("Network"), count: 3 }],
          total: 3,
        }),
      ),
    );

    expect(await region.findByText(/6 טיקטים בסביבת Production אינם נספרים/)).toBeInTheDocument();
  });

  it("says nothing about the environment when nothing was set aside", async () => {
    const region = within(
      await open(falseUrgent({ teams: [{ ...team("Network"), count: 3 }], total: 3 })),
    );

    await region.findByRole("table", { name: "False Urgent" });
    expect(region.queryByText(/Production/)).not.toBeInTheDocument();
    expect(region.queryByText(/הסביבה שלהם/)).not.toBeInTheDocument();
  });

  it("says the SLA pull is off, rather than 'not read yet'", async () => {
    const region = within(
      await open(
        falseUrgent({ status: "unavailable", reason: "sla_source_off", teams: [], total: 0 }),
      ),
    );

    expect(await region.findByText(/משיכת task_sla כבויה \(בוטלה\)/)).toBeInTheDocument();
    expect(region.queryByText(/עדיין לא נקראו/)).not.toBeInTheDocument();
  });

  it("says a figure that is partial because the pull is off is partial for that reason", async () => {
    const region = within(
      await open(
        falseUrgent({
          status: "partial",
          reason: "sla_source_off",
          population_count: 20,
          checked_count: 12,
          teams: [{ ...team("Network"), count: 3 }],
          total: 3,
        }),
      ),
    );

    expect(await region.findByText(/ה-SLA של 8 מתוך 20 הטיקטים בטווח לא נבדק/)).toBeInTheDocument();
  });
});
