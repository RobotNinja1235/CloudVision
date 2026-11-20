import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { validateRecordDetail } from "@/api/dashboardValidate";
import type { DashboardPage } from "@/api/dashboards";
import {
  RecordDetailDialog,
  RecordDetailFields,
  RecordDetailHeader,
} from "@/features/dashboards/RecordDetail";
import type { RecordDetail } from "@/types/dashboards";

import { stubApi, team } from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * The record dialog's title and corner, its timeline, and what a problem does not draw
 * (the owner's brief, 2026-10-20).
 */

afterEach(() => {
  vi.unstubAllGlobals();
});

function detail(kind: RecordDetail["kind"], overrides: Partial<RecordDetail> = {}): RecordDetail {
  return validateRecordDetail({
    ...team("Network"),
    kind,
    sys_id: "record-1",
    number: "REC0010001",
    short_description: "Cluster is slow",
    description: "details",
    status_key: "in_progress",
    status_label: "בטיפול",
    status_value: "2",
    impact: "normal",
    impact_label: "Normal",
    urgent: null,
    project: "Polaris Integration",
    service: "Kafka",
    opened_at: "2026-10-04T10:00:00Z",
    first_response_at: "2026-10-04T10:05:00Z",
    first_response_minutes: 5,
    first_response_state: "ok",
    first_response_history: "known_first_response",
    closed_at: null,
    ...overrides,
  });
}

function show(data: RecordDetail) {
  return renderWithProviders(
    <RecordDetailFields detail={data} timezone="Asia/Jerusalem" recordUrl={null} />,
  );
}

function header(page: DashboardPage, record: RecordDetail) {
  stubApi({ [`/analytics/${page}/record/${record.sys_id}`]: record });
  renderWithProviders(
    <RecordDetailHeader
      page={page}
      number={record.number}
      sysId={record.sys_id}
      titleId="detail-title"
      timezone="Asia/Jerusalem"
      onClose={vi.fn()}
    />,
  );
}

describe("the title and the corner", () => {
  it.each<[DashboardPage, RecordDetail["kind"], string]>([
    ["incidents", "incident", "Polaris Integration · Cluster is slow"],
    ["problems", "problem", "Kafka · Cluster is slow"],
  ])("names a record after its owner and its name on %s", async (page, kind, heading) => {
    header(page, detail(kind));

    expect(await screen.findByRole("heading", { level: 2, name: heading })).toBeInTheDocument();
    // The opening date is in the header's corner.
    expect(screen.getByText(/נפתח/)).toHaveTextContent("04/10/2026 13:00");
  });

  it("names a request after its project and its catalogue item", async () => {
    header(
      "requests",
      detail("request", {
        fields: [
          {
            key: "catalog_item_name",
            label: "שם הבקשה",
            source: "cat_item.name",
            group: "identity",
            group_label: "זיהוי",
            order: 10,
            evidence: "USER_CONFIRMED",
            value: { kind: "text", text: "Increase Your Budget", items: [] },
          },
        ],
      }),
    );

    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "Polaris Integration · Increase Your Budget",
      }),
    ).toBeInTheDocument();
  });
});

describe("what a problem does not draw", () => {
  it("has no closing time, no contact, no description field and no outages flag", () => {
    show(
      detail("problem", {
        resolved_at: "2026-10-05T10:00:00Z",
        closed_at: "2026-10-06T10:00:00Z",
        contacts: [
          {
            role: "contact",
            state: "no_contact",
            name: null,
            phone: null,
            name_source: null,
            phone_source: null,
            as_of: null,
          },
        ],
        fields: [
          {
            key: "allow_show_report",
            label: "הצגת דיווח ב-outages",
            source: "u_allow_show_report",
            group: "report",
            group_label: "דיווח",
            order: 140,
            evidence: "PHOTO_OBSERVED",
            value: { kind: "boolean", text: "כן", items: [] },
          },
          {
            key: "problem_description",
            label: "תיאור התקלה",
            source: "u_internal_info",
            group: "content",
            group_label: "תוכן",
            order: 30,
            evidence: "USER_CONFIRMED",
            value: { kind: "text", text: "internal", items: [] },
          },
          {
            key: "state",
            label: "מצב",
            source: "state",
            group: "status",
            group_label: "מצב",
            order: 40,
            evidence: "USER_CONFIRMED",
            value: { kind: "text", text: "Open", items: [] },
          },
        ],
      }),
    );

    const timeline = screen.getByRole("region", { name: "ציר זמן" });
    expect(within(timeline).queryByText("נסגר")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "איש קשר" })).not.toBeInTheDocument();
    expect(screen.queryByText("הצגת דיווח ב-outages")).not.toBeInTheDocument();
    expect(screen.queryByText("internal")).not.toBeInTheDocument();
    // The state is the status pill; the registry's copy of it is not drawn twice.
    expect(screen.queryByText("Open")).not.toBeInTheDocument();
  });
});

describe("the timeline", () => {
  it("is one step per moment, with the time between two recorded moments", () => {
    show(detail("incident", { closed_at: "2026-10-04T12:05:00Z", first_response_minutes: null }));

    const steps = within(screen.getByRole("region", { name: "ציר זמן" })).getAllByRole("listitem");
    expect(steps).toHaveLength(3);
    expect(steps[1]).toHaveTextContent("לאחר 5 דק'");
    expect(steps[2]).toHaveTextContent("לאחר 2 ש׳");
  });

  it("says where a moment was not recorded, and does not fill it in", () => {
    show(detail("incident", { first_response_at: null, first_response_minutes: null }));

    const steps = within(screen.getByRole("region", { name: "ציר זמן" })).getAllByRole("listitem");
    expect(steps[1]).toHaveAttribute("data-done", "false");
    expect(steps[1]).not.toHaveTextContent("לאחר");
  });
});

describe("the strip at the top of the hero", () => {
  const labelsOf = (strip: HTMLElement) =>
    within(strip)
      .getAllByRole("term")
      .map((term) => term.textContent?.trim());

  it("holds a ticket's status, SLA and project, then the service and team it was sent to", () => {
    show(detail("incident"));

    expect(labelsOf(screen.getByRole("group", { name: "תמונת מצב" }))).toEqual([
      "סטטוס",
      "SLA",
      "פרויקט",
      "הופנה לשירות",
      "הופנה לצוות",
    ]);
  });

  it("holds a problem's status, team and service - its nature is a section of its own", () => {
    show(detail("problem", { nature_label: "רשת" }));

    expect(labelsOf(screen.getByRole("group", { name: "תמונת מצב" }))).toEqual([
      "סטטוס",
      "צוות",
      "שירות",
    ]);
    // One group, so there is no divider between two.
    expect(document.querySelector(".record-detail__strip-divider")).toBeNull();
    expect(screen.getByRole("region", { name: "מהות התקלה" })).toHaveTextContent("רשת");
  });

  it("always draws the service card, and none for a project the record has none of", () => {
    show(detail("request", { project: null, service: null }));

    const strip = screen.getByRole("group", { name: "תמונת מצב" });
    expect(labelsOf(strip)).toEqual(["סטטוס", "SLA", "הופנה לשירות", "הופנה לצוות"]);
    expect(within(strip).getByText("הופנה לשירות").closest("div")).toHaveTextContent("—");
  });

  it("puts the service card to the right of the team card", () => {
    show(detail("incident", { service: "API Gateway" }));

    const labels = labelsOf(screen.getByRole("group", { name: "תמונת מצב" }));
    // The page is right to left: the first in the document is the rightmost.
    expect(labels.indexOf("הופנה לשירות")).toBeLessThan(labels.indexOf("הופנה לצוות"));
  });

  it("says every team a ticket was sent to, and names the two fields", async () => {
    show(
      detail("incident", {
        team_names: ["Software", "Data"],
        names: { team: "assignment_group + u_shared_group" },
      }),
    );

    const strip = screen.getByRole("group", { name: "תמונת מצב" });
    expect(within(strip).getByText("Software, Data")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    expect(within(strip).getByText("assignment_group + u_shared_group")).toBeInTheDocument();
  });
});

describe("the status in the header", () => {
  it("is a pill beside the close button", async () => {
    header("incidents", detail("incident"));

    const close = await screen.findByRole("button", { name: "סגירה" });
    const actions = close.closest(".coord-dialog__actions") as HTMLElement;
    expect(await within(actions).findByText("בטיפול")).toHaveAttribute(
      "data-status",
      "in_progress",
    );
  });
});

describe("a request dialog", () => {
  it("draws no urgent-production-issue field, not even among the form answers", () => {
    show(
      detail("request", {
        urgent: true,
        names: { urgent: "variables.is_an_urgent_production_issue" },
        variables: [
          {
            name: "is_an_urgent_production_issue",
            label: "Is an urgent production issue",
            order: 1,
            value: { kind: "boolean", text: "כן", items: [] },
          },
          {
            name: "requested_cpu",
            label: "CPU",
            order: 2,
            value: { kind: "text", text: "8", items: [] },
          },
        ],
      }),
    );

    expect(screen.queryByText("Is an urgent production issue")).not.toBeInTheDocument();
    expect(screen.queryByText("קריאה דחופה לפרודקשן")).not.toBeInTheDocument();
    expect(screen.getByText("CPU")).toBeInTheDocument();
  });

  it("has a timeline that is opened and closed, with no first response", () => {
    show(detail("request", { closed_at: "2026-10-05T10:00:00Z" }));

    const steps = within(screen.getByRole("region", { name: "ציר זמן" })).getAllByRole("listitem");
    expect(steps.map((step) => step.querySelector(".record-timeline__label")?.textContent)).toEqual(
      ["נפתחה", "נסגרה"],
    );
    expect(screen.queryByText("תגובה ראשונה")).not.toBeInTheDocument();
  });

  it("says the service the request is for in the strip", () => {
    show(detail("request", { service: "API Gateway" }));

    const strip = screen.getByRole("group", { name: "תמונת מצב" });
    expect(within(strip).getByText("הופנה לשירות")).toBeInTheDocument();
    expect(within(strip).getByText("API Gateway")).toBeInTheDocument();
  });
});

describe("the field names checkbox", () => {
  it("is in the footer, after the ServiceNow link, and names the fields of the whole dialog", async () => {
    const record = detail("incident", { names: { number: "number" } });
    stubApi({ [`/analytics/incidents/record/${record.sys_id}`]: record });
    renderWithProviders(
      <RecordDetailDialog
        page="incidents"
        sysId={record.sys_id}
        number={record.number}
        onClose={vi.fn()}
        timezone="Asia/Jerusalem"
        recordUrl={() => "https://example.service-now.com/incident.do"}
      />,
    );

    const dialog = screen.getByRole("dialog");
    const footer = dialog.querySelector(".coord-dialog__footer") as HTMLElement;
    const toggle = within(footer).getByRole("checkbox", { name: /field_name/ });
    // After the link in the document is to its left on a page that reads right to left.
    const link = within(footer).getByRole("link", { name: /ServiceNow/ });
    expect(link.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The body has no checkbox of its own.
    expect(within(dialog).getAllByRole("checkbox")).toHaveLength(1);

    await within(dialog).findByRole("region", { name: "פרטי הרשומה" });
    await userEvent.click(toggle);

    expect(within(dialog).getAllByText("number").length).toBeGreaterThan(0);
  });
});

describe("a problem timeline", () => {
  it("is opened and resolved: the second step is called נפתרה, not נסגרה", () => {
    show(detail("problem", { resolved_at: "2026-10-05T10:00:00Z" }));

    const steps = within(screen.getByRole("region", { name: "ציר זמן" })).getAllByRole("listitem");
    expect(steps.map((step) => step.querySelector(".record-timeline__label")?.textContent)).toEqual(
      ["נפתחה", "נפתרה"],
    );
  });
});

describe("the timeline's line", () => {
  const segments = () =>
    [...document.querySelectorAll(".record-timeline__segment")].map((segment) => ({
      done: (segment as HTMLElement).dataset.done,
      start: (segment as HTMLElement).style.insetInlineStart,
      width: (segment as HTMLElement).style.width,
    }));

  it("runs in equal stretches from the first dot to the last, so a middle dot is at the middle", () => {
    show(detail("incident", { closed_at: "2026-10-04T12:05:00Z", first_response_minutes: null }));

    expect(segments()).toEqual([
      { done: "true", start: "0%", width: "50%" },
      { done: "true", start: "50%", width: "50%" },
    ]);
    const steps = within(screen.getByRole("region", { name: "ציר זמן" })).getAllByRole("listitem");
    expect(steps.map((step) => step.dataset.position)).toEqual(["first", "middle", "last"]);
  });

  it("is dashed where it leads to a moment that was not recorded", () => {
    show(detail("incident", { closed_at: null }));

    expect(segments()).toEqual([
      { done: "true", start: "0%", width: "50%" },
      { done: "false", start: "50%", width: "50%" },
    ]);
  });

  it("stays solid to the first response, which is often not known", () => {
    show(
      detail("incident", {
        first_response_at: null,
        first_response_minutes: null,
        closed_at: "2026-10-04T12:05:00Z",
      }),
    );

    // The line to the unknown first response is solid; the line to the closing is solid too.
    expect(segments().map((segment) => segment.done)).toEqual(["true", "true"]);
  });

  it("is dashed in a problem that has no resolution yet", () => {
    show(detail("problem", { resolved_at: null }));

    expect(segments()).toEqual([{ done: "false", start: "0%", width: "100%" }]);
  });
});
