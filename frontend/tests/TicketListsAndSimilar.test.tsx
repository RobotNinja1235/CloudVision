import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SimilarActivities } from "@/features/coordination/SimilarActivities";
import { SimilarProblemsList } from "@/features/dashboards/ProblemNature";
import { BarRecordsDialog, StatusRecordsDialog } from "@/features/dashboards/RecordsDialogs";
import { REQUEST_LIST, TICKET_LIST } from "@/features/dashboards/recordLists";
import type { RecordSimilar } from "@/types/coordination";
import type { ResolvedTimeRange } from "@/types/timeRange";

import { declarations, parseCss, readSheet, splitSelectors } from "./cssSupport";
import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * Every list of tickets has the project column; the similar activities of a record do not name a
 * team, and show their date as a strong chip.
 */

const RANGE: ResolvedTimeRange = {
  from: "2026-10-16T00:00:00.000Z",
  to: "2026-10-23T00:00:00.000Z",
  timezone: "Asia/Jerusalem",
  preset: "last_week",
  label: "שבוע אחרון",
};

function records() {
  return {
    applied_range: { start: RANGE.from, end: RANGE.to, timezone: RANGE.timezone },
    impacts: [],
    requester: null,
    status_key: "new",
    status_label: "חדש",
    total: 1,
    offset: 0,
    limit: 10,
    date_kind: "opened",
    status: null,
    reason: null,
    records: [
      {
        team_id: "t1",
        team_name: "Storage",
        mapping_status: "mapped",
        sys_id: "r1",
        number: "INC0000001",
        short_description: "Disk full",
        impact: "high",
        impact_label: "High",
        date: "2026-10-04T10:00:00Z",
        service: "Kafka",
        project: "Polaris",
        project_id: "p1",
      },
    ],
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const headers = () =>
  screen.getAllByRole("columnheader").map((header) => header.textContent?.trim());

describe("the project column of the ticket lists", () => {
  it("is put after the team of the usual columns, and nowhere else", () => {
    expect(TICKET_LIST(["number", "name", "team", "impact", "measure", "date"])).toEqual([
      "number",
      "name",
      "team",
      "project",
      "impact",
      "measure",
      "date",
    ]);
  });

  it("leaves a list that already has it, or names its own columns, as it is", () => {
    const own = [
      "number",
      "name",
      "status",
      "team",
      "service",
      "project",
      "impact",
      "date",
    ] as const;
    expect(TICKET_LIST(own)).toEqual(own);
  });

  it("is on the requests' lists in the team's place: no name, no team, and the cluster after the project", () => {
    expect(REQUEST_LIST(["number", "name", "team"])).toEqual(["number", "project", "cluster"]);
    // A list that already has the project does not draw it twice.
    expect(REQUEST_LIST(["number", "team", "project", "date"])).toEqual([
      "number",
      "project",
      "cluster",
      "date",
    ]);
  });

  it("is in the list a shape of the rail opens", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(records())),
    );
    renderWithProviders(
      <StatusRecordsDialog
        page="incidents"
        stage="new"
        board={undefined}
        offset={0}
        onOffset={vi.fn()}
        onClose={vi.fn()}
        range={RANGE}
        team={null}
        baseUrl={null}
        noun="טיקטים"
        showImpact
      />,
    );

    await screen.findByText("INC0000001");
    expect(headers()).toEqual(["מספר", "שם טיקט", "סטטוס", "צוות", "פרויקט", "SLA", "נפתח בתאריך"]);
    expect(screen.getByText("Polaris")).toBeInTheDocument();
  });

  it("is in the list a bar of a chart opens", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(records())),
    );
    renderWithProviders(
      <BarRecordsDialog
        page="incidents"
        params={{ panel: "first_response", group: "t1" }}
        title="זמן תגובה ראשונה · Storage"
        noun="טיקטים"
        offset={0}
        onOffset={vi.fn()}
        onClose={vi.fn()}
        range={RANGE}
        team={null}
        baseUrl={null}
        showImpact
      />,
    );

    await screen.findByText("INC0000001");
    expect(headers()).toContain("פרויקט");
    expect(headers().indexOf("פרויקט")).toBe(headers().indexOf("צוות") + 1);
  });

  it("takes the team's place on a list of requests", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(records())),
    );
    renderWithProviders(
      <StatusRecordsDialog
        page="requests"
        stage="open"
        board={undefined}
        offset={0}
        onOffset={vi.fn()}
        onClose={vi.fn()}
        range={RANGE}
        team={null}
        baseUrl={null}
        noun="בקשות"
        showImpact
      />,
    );

    await screen.findByText("INC0000001");
    expect(headers()).toContain("פרויקט");
    expect(headers()).not.toContain("צוות");
  });
});

function similar(): RecordSimilar {
  return {
    state: "found",
    reason: null,
    window_start: "2026-08-23T00:00:00Z",
    window_end: "2026-10-23T00:00:00Z",
    total: 1,
    items: [
      {
        sys_id: "s1",
        number: "CHG0030001",
        title: "Rotate the certificates",
        team: "Software",
        planned_start: "2026-10-01T09:00:00Z",
        planned_end: "2026-10-01T11:00:00Z",
        u_state: 3,
        state_label: "הסתיים",
      },
    ],
  };
}

describe("the similar activities", () => {
  it("do not name a team", () => {
    renderWithProviders(
      <SimilarActivities
        similar={similar()}
        timeZone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
        onOpen={vi.fn()}
      />,
    );

    const section = screen.getByRole("region", { name: /פעילויות דומות/ });
    expect(within(section).queryByText("Software")).not.toBeInTheDocument();
    expect(section.querySelector(".coord-similar__team")).toBeNull();
    expect(section.querySelector(".coord-team")).toBeNull();
  });

  it("show their date in a chip of its own, beside the status", () => {
    renderWithProviders(
      <SimilarActivities
        similar={similar()}
        timeZone="Asia/Jerusalem"
        serviceNowBaseUrl={null}
        onOpen={vi.fn()}
      />,
    );

    const section = screen.getByRole("region", { name: /פעילויות דומות/ });
    const when = section.querySelector(".coord-similar__when") as HTMLElement;
    expect(when).not.toBeNull();
    expect(when.textContent).toMatch(/01\.10\.2026/);
    expect(within(section).getByText("הסתיים")).toBeInTheDocument();
    expect(within(section).getByText("Rotate the certificates")).toHaveAttribute("dir", "ltr");
  });
});

/** The declarations of the rules whose selector list contains `selector`, merged. */
function rule(file: string, selector: string): Map<string, string> {
  const found = new Map<string, string>();
  for (const sheetRule of parseCss(readSheet(file))) {
    if (splitSelectors(sheetRule.selector).includes(selector)) {
      for (const [property, value] of declarations(sheetRule.body)) found.set(property, value);
    }
  }
  return found;
}

describe("a precedent says it can be pressed", () => {
  const problems = {
    state: "found",
    reason: null,
    total: 1,
    window_start: null,
    items: [
      {
        sys_id: "p1",
        number: "PRB0000001",
        short_description: "Disk saturation",
        started_at: "2026-10-01T09:00:00Z",
        status_key: "investigating",
        status_label: "בתחקור",
      },
    ],
  } as never;

  it("with the whole row of a similar problem, which opens it from anywhere on it", async () => {
    const onOpen = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <SimilarProblemsList
        similar={problems}
        timezone="Asia/Jerusalem"
        recordUrl={() => null}
        onOpen={onOpen}
      />,
    );

    const row = screen.getAllByRole("listitem")[0] as HTMLElement;
    expect(row).toHaveClass("coord-similar__row--open");
    await user.click(row.querySelector(".coord-similar__when") as HTMLElement);

    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen.mock.calls[0]?.[0]).toMatchObject({ sys_id: "p1" });
  });

  it("does not open it from the number's link, which goes to ServiceNow", async () => {
    const onOpen = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <SimilarProblemsList
        similar={problems}
        timezone="Asia/Jerusalem"
        recordUrl={(sysId) => `https://example.test/problem.do?sys_id=${sysId}`}
        onOpen={onOpen}
      />,
    );
    const link = screen.getByRole("link", { name: "PRB0000001" });
    link.addEventListener("click", (event) => event.preventDefault());

    await user.click(link);

    expect(onOpen).not.toHaveBeenCalled();
  });

  it("only where there is a record to open: without one the row is plain", () => {
    renderWithProviders(
      <SimilarProblemsList similar={problems} timezone="Asia/Jerusalem" recordUrl={() => null} />,
    );

    expect(screen.getAllByRole("listitem")[0]).not.toHaveClass("coord-similar__row--open");
  });

  it("lights up the row under the pointer, in both themes", () => {
    const hover = rule("global.css", ".coord-similar__row--open:hover");
    expect(hover.get("background-color")).toBeTruthy();
    expect(rule("global.css", ".coord-similar__row--open").get("cursor")).toBe("pointer");
    expect(
      rule("theme-dark.css", 'html[data-theme="dark"] .coord-similar__row--open:hover').get(
        "background-color",
      ),
    ).toBeTruthy();
  });
});

describe("the date and the status of a similar problem", () => {
  it("sit close but not touching, the status always in the row's end corner, in columns as fixed", () => {
    const problems = rule("record-detail.css", ".record-detail__similar .coord-similar__row");
    const columns = (problems.get("grid-template-columns") ?? "").split(/\s+/);
    // A narrower status column than the activities' list (7.5rem), so the date is nearer to it there.
    expect(Number.parseFloat(columns.at(-1) ?? "")).toBeLessThan(7.5);
    // The date ends its column and the status ends its own, at the row's end, whatever the pill's width.
    expect(
      rule("record-detail.css", ".record-detail__similar .coord-similar__when").get("justify-self"),
    ).toBe("end");
    expect(
      rule("record-detail.css", ".record-detail__similar .coord-similar__row > .ops-pill").get(
        "justify-self",
      ),
    ).toBe("end");
  });
});

describe("the procedure of an activity", () => {
  it("has more room above its rule than the dialog's gap alone gives", () => {
    const margin = Number.parseFloat(
      rule("global.css", ".coord-procedure").get("margin-top") ?? "",
    );

    expect(margin).toBeGreaterThanOrEqual(1);
  });
});
