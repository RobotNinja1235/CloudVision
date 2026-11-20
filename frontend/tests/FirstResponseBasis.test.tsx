import { screen, within } from "@testing-library/react";
import { cloneElement, type ReactElement } from "react";
import type * as Recharts from "recharts";
import { afterEach, describe, expect, it, vi } from "vitest";

import { validateDuration } from "@/api/dashboardValidate";
import { App } from "@/App";
import { MalformedResponseError } from "@/api/validate";

import {
  TEAM_OPTIONS,
  TICKET_BOARD,
  UI_CONFIG,
  duration,
  falseUrgent,
  stubApi,
} from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * The first-response card says where its figure comes from: the instance's own time, the Urgent
 * tickets read from their journal, the Urgent tickets still waiting, the tickets with no
 * measurement. The parts always add up to the population, and a part that is zero is not mentioned.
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

const BASIS = {
  instance_recorded: 1,
  journal_urgent: 1,
  awaiting_urgent: 1,
  not_measured: 1,
  negative_interval: 0,
  journal_cohort: "urgent_incidents",
  rule_version: "first-response-urgent-v1",
};

function open(basis: unknown) {
  stubApi({
    "/ui-config": UI_CONFIG,
    "/analytics/incidents/teams": TEAM_OPTIONS,
    "/analytics/incidents/board": TICKET_BOARD,
    "/analytics/incidents/first-response": duration({ basis }),
    "/analytics/incidents/handling-duration": duration(),
    "/analytics/incidents/false-urgent": falseUrgent(),
  });
  renderWithProviders(<App />, { route: "/statistics/incidents" });
  return screen.findByRole("region", { name: "זמן תגובה ראשוני ממוצע לפי צוות" });
}

describe("the basis of the first-response figure", () => {
  it("says each source, and that the journal is read once an hour for Urgent tickets only", async () => {
    const card = within(await open(BASIS));

    expect(
      await card.findByText(/1 טיקטים נמדדו לפי מועד התגובה הראשונה שנרשם ב-ServiceNow/),
    ).toBeInTheDocument();
    expect(
      card.getByText(/1 טיקטי Urgent נמדדו לפי יומן הטיקט \(נקרא פעם בשעה, ל-Urgent בלבד\)/),
    ).toBeInTheDocument();
    expect(
      card.getByText(/1 טיקטי Urgent עדיין ממתינים לתגובה ואינם נכללים בממוצע/),
    ).toBeInTheDocument();
    expect(card.getByText(/ל-1 טיקטים אין מדידת תגובה ראשונה/)).toBeInTheDocument();
  });

  it("does not mention a part that is zero", async () => {
    const card = within(
      await open({
        ...BASIS,
        instance_recorded: 4,
        journal_urgent: 0,
        awaiting_urgent: 0,
        not_measured: 0,
      }),
    );

    await card.findByText(/4 טיקטים נמדדו לפי מועד התגובה הראשונה/);
    expect(card.queryByText(/יומן הטיקט/)).not.toBeInTheDocument();
    expect(card.queryByText(/ממתינים לתגובה/)).not.toBeInTheDocument();
    expect(card.queryByText(/אין מדידת תגובה/)).not.toBeInTheDocument();
  });

  it("says the tickets measured by the end of their first SLA cycle, and no journal", async () => {
    const card = within(
      await open({
        ...BASIS,
        instance_recorded: 0,
        sla_recorded: 2,
        journal_urgent: 0,
        awaiting_urgent: 0,
        not_measured: 2,
        journal_cohort: null,
        rule_version: null,
      }),
    );

    expect(
      await card.findByText(/2 טיקטים נמדדו לפי סיום מחזור ה-SLA הראשון של הטיקט/),
    ).toBeInTheDocument();
    expect(card.queryByText(/יומן הטיקט/)).not.toBeInTheDocument();
    expect(card.queryByText(/מועד התגובה הראשונה שנרשם/)).not.toBeInTheDocument();
    expect(card.getByText(/ל-2 טיקטים אין מדידת תגובה ראשונה/)).toBeInTheDocument();
  });

  it("says an answer recorded before the ticket opened was left out as a fault in the data", async () => {
    const card = within(
      await open({
        ...BASIS,
        instance_recorded: 2,
        journal_urgent: 0,
        awaiting_urgent: 0,
        not_measured: 1,
        negative_interval: 1,
      }),
    );

    expect(
      await card.findByText(/1 טיקטים עם תגובה מוקדמת מהפתיחה \(חריגת נתונים\) לא נכללו/),
    ).toBeInTheDocument();
  });

  it("says a stored journal result that was not counted, apart from 'no data'", async () => {
    const card = within(
      await open({
        ...BASIS,
        journal_urgent: 0,
        awaiting_urgent: 0,
        not_measured: 3,
        unverified_journal: 2,
      }),
    );

    expect(
      await card.findByText(/מתוכם 2 עם תוצאת יומן שאינה מאומתת ולכן לא נכללה \(היא נקראת מחדש\)/),
    ).toBeInTheDocument();
  });

  it("does not mention unverified results when there are none", async () => {
    const card = within(await open({ ...BASIS, unverified_journal: 0 }));

    await card.findByText(/אין מדידת תגובה/);
    expect(card.queryByText(/שאינה מאומתת/)).not.toBeInTheDocument();
  });

  it("draws nothing about a basis the server did not send", async () => {
    const card = within(await open(null));

    await card.findByText("זמן תגובה ראשוני ממוצע לפי צוות");
    expect(card.queryByText(/יומן הטיקט/)).not.toBeInTheDocument();
  });
});

describe("the basis, validated", () => {
  it("accepts parts that add up to the population", () => {
    expect(validateDuration(duration({ basis: BASIS })).basis?.awaiting_urgent).toBe(1);
  });

  it("rejects parts that do not", () => {
    expect(() => validateDuration(duration({ basis: { ...BASIS, not_measured: 9 } }))).toThrow(
      MalformedResponseError,
    );
  });

  it("counts the SLA's part among the parts that add up to the population", () => {
    const basis = { ...BASIS, instance_recorded: 0, sla_recorded: 1 };

    expect(validateDuration(duration({ basis })).basis?.sla_recorded).toBe(1);
    expect(() => validateDuration(duration({ basis: { ...BASIS, sla_recorded: 1 } }))).toThrow(
      MalformedResponseError,
    );
  });

  it("reads a basis from a server that does not send the SLA's part as zero", () => {
    expect(validateDuration(duration({ basis: BASIS })).basis?.sla_recorded).toBe(0);
  });

  it("holds the unverified results inside 'not measured', not on top of it", () => {
    expect(
      validateDuration(duration({ basis: { ...BASIS, unverified_journal: 1 } })).basis,
    ).toMatchObject({
      not_measured: 1,
      unverified_journal: 1,
    });
    expect(() =>
      validateDuration(duration({ basis: { ...BASIS, unverified_journal: 2 } })),
    ).toThrow(MalformedResponseError);
  });

  it("is absent on a panel that has none", () => {
    expect(validateDuration(duration()).basis).toBeNull();
  });
});
