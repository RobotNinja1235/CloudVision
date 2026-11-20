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

afterEach(() => {
  vi.unstubAllGlobals();
});

function detail(overrides: Partial<RecordDetail> = {}): RecordDetail {
  return validateRecordDetail({
    ...team("Network"),
    kind: "incident",
    sys_id: "record-1",
    number: "INC0010001",
    short_description: "ניתוקים בשירות הרשת",
    description: "הניתוקים החלו לאחר השינוי האחרון.\nנדרשת בדיקה של נתיב התקשורת.",
    status_key: "in_progress",
    status_label: "בטיפול",
    status_value: "in_progress",
    impact: "urgent",
    impact_label: "Urgent",
    urgent: null,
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

describe("a detail dialog's shared header", () => {
  it.each<[DashboardPage, string]>([
    ["incidents", "פרטי טיקט"],
    ["requests", "פרטי בקשה"],
    ["problems", "פרטי תקלה"],
  ])("identifies the record type on %s while the details load", (page, title) => {
    renderWithProviders(
      <RecordDetailHeader
        page={page}
        number="REC001"
        sysId="record-1"
        titleId="detail-title"
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(title);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("REC001");
    expect(screen.queryByRole("button", { name: "חזרה לרשימה" })).not.toBeInTheDocument();
  });

  it("has the way back in the place of the close button, and keeps both keyboard operable", async () => {
    const user = userEvent.setup();
    const onBack = vi.fn();
    const onClose = vi.fn();
    const header = (back?: () => void) => (
      <RecordDetailHeader
        page="requests"
        number={null}
        sysId="record-without-number"
        titleId="detail-title"
        onClose={onClose}
        onBack={back}
      />
    );
    const first = renderWithProviders(header(onBack));

    // The rightmost thing of the header is the way back, and then there is no close button.
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("record-without-number");
    expect(screen.queryByRole("button", { name: "סגירה" })).not.toBeInTheDocument();
    const actions = document.querySelector(".coord-dialog__actions") as HTMLElement;
    expect(actions.firstElementChild).toBe(screen.getByRole("button", { name: "חזרה לרשימה" }));
    const back = screen.getByRole("button", { name: "חזרה לרשימה" });
    back.focus();
    await user.keyboard("{Enter}");
    expect(onBack).toHaveBeenCalledOnce();
    expect(onClose).not.toHaveBeenCalled();

    // With no list to go back to it is the close button that is the rightmost.
    first.unmount();
    renderWithProviders(header(undefined));
    expect(screen.queryByRole("button", { name: "חזרה לרשימה" })).not.toBeInTheDocument();
    const close = screen.getByRole("button", { name: "סגירה" });
    expect(
      (document.querySelector(".coord-dialog__actions") as HTMLElement).firstElementChild,
    ).toBe(close);
    close.focus();
    await user.keyboard(" ");
    expect(onClose).toHaveBeenCalledOnce();
  });
});

describe("the activity-style record dialog", () => {
  it.each<[DashboardPage, RecordDetail["kind"]]>([
    ["incidents", "incident"],
    ["requests", "request"],
    ["problems", "problem"],
  ])("uses the shared shell and the record's source link on %s", async (page, kind) => {
    const requestName = "Catalog request name";
    const record = detail({
      kind,
      fields:
        kind === "request"
          ? [
              {
                key: "catalog_item_name",
                label: "שם הבקשה",
                source: "cat_item.name",
                group: "identity",
                group_label: "זיהוי",
                order: 10,
                evidence: "USER_CONFIRMED",
                value: { kind: "text", text: requestName, items: [] },
              },
            ]
          : [],
    });
    const href = `https://example.service-now.com/${kind}.do?sys_id=${record.sys_id}`;
    stubApi({ [`/analytics/${page}/record/${record.sys_id}`]: record });
    renderWithProviders(
      <RecordDetailDialog
        page={page}
        sysId={record.sys_id}
        number={record.number}
        onClose={vi.fn()}
        timezone="Asia/Jerusalem"
        recordUrl={() => href}
      />,
    );

    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveClass("coord-dialog");
    expect(await within(dialog).findByRole("region", { name: "פרטי הרשומה" })).toHaveTextContent(
      kind === "request" ? requestName : record.short_description!,
    );
    const source = within(dialog).getByRole("link", { name: /ServiceNow/ });
    expect(source).toHaveAttribute("href", href);
    expect(source).toHaveAttribute("target", "_blank");
    expect(source).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("keeps a record readable when no source link is available", async () => {
    const record = detail();
    stubApi({ [`/analytics/incidents/record/${record.sys_id}`]: record });
    renderWithProviders(
      <RecordDetailDialog
        page="incidents"
        sysId={record.sys_id}
        number={record.number}
        onClose={vi.fn()}
        timezone="Asia/Jerusalem"
        recordUrl={() => null}
      />,
    );

    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByRole("region", { name: "פרטי הרשומה" })).toHaveTextContent(
      record.short_description!,
    );
    expect(within(dialog).queryByRole("link", { name: /ServiceNow/ })).not.toBeInTheDocument();
  });
});

describe("record-specific detail sections", () => {
  it("keeps a ticket's narrative with its identity and its response SLA in the timeline", () => {
    const record = detail();
    show(record);

    const identity = screen.getByRole("region", { name: "פרטי הרשומה" });
    expect(identity).toHaveTextContent(record.short_description!);
    const narrative = within(identity).getByRole("region", { name: "תיאור הטיקט" });
    expect(narrative).toHaveTextContent("הניתוקים החלו לאחר השינוי האחרון.");
    expect(narrative).toHaveTextContent("נדרשת בדיקה של נתיב התקשורת.");
    const timeline = screen.getByRole("region", { name: "ציר זמן" });
    expect(timeline).toHaveTextContent("04/10/2026 13:00");
    expect(timeline).toHaveTextContent("04/10/2026 13:05");
    expect(timeline).toHaveTextContent("5 דק' מהפתיחה");
    expect(within(timeline).getByText("לא נרשם")).toBeInTheDocument();
    expect(within(narrative).queryByText("תגובה ראשונה")).not.toBeInTheDocument();
  });

  it("gives request resources their own section and preserves zero, missing and no answers", () => {
    show(
      detail({
        kind: "request",
        number: "RITM0010001",
        urgent: false,
        resources: [
          { key: "cpu", value: 0, unit: "GB" },
          { key: "memory", value: null, unit: "GB" },
        ],
        variables: [
          {
            name: "backup_required",
            label: "נדרש גיבוי",
            order: 1,
            value: { kind: "boolean", text: "לא", items: [] },
          },
        ],
      }),
    );

    const resources = screen.getByRole("region", { name: "משאבים מבוקשים" });
    expect(resources).toHaveTextContent("CPU");
    expect(resources).toHaveTextContent("0 GB");
    expect(resources).toHaveTextContent("Memory");
    expect(resources).toHaveTextContent("לא התבקש");
    // The form's answers are details like the rest: there is no section of their own.
    expect(screen.queryByRole("region", { name: "שדות הטופס" })).not.toBeInTheDocument();
    const details = screen.getByRole("region", { name: "פרטים" });
    expect(details).toHaveTextContent("נדרש גיבוי");
    expect(details).toHaveTextContent("לא");
    expect(screen.queryByText("קריאה דחופה לפרודקשן")).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "פרטי הבקשה" })).toHaveTextContent(
      "הניתוקים החלו לאחר השינוי האחרון.",
    );
    expect(
      within(screen.getByRole("region", { name: "ציר זמן" })).queryByText("CPU"),
    ).not.toBeInTheDocument();
  });

  it("keeps a problem's AI classification beside its provenance and solution time", () => {
    show(
      detail({
        kind: "problem",
        number: "PRB0010001",
        nature_label: "כשל תשתית",
        resolved_at: "2026-10-05T09:15:00Z",
      }),
    );

    // The nature is not in the strip any more: it is a section of its own, with its AI mark.
    const section = screen.getByRole("region", { name: "מהות התקלה" });
    const classification = section.querySelector<HTMLElement>('[data-field="problem_nature"]')!;
    expect(classification).toHaveTextContent("כשל תשתית");
    expect(classification).toHaveTextContent("AI");
    expect(within(classification).getByRole("tooltip")).toHaveTextContent(
      "המהות אינה שדה ב-ServiceNow",
    );
    expect(
      within(screen.getByRole("group", { name: "תמונת מצב" })).queryByText("מהות התקלה"),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "תיאור התקלה" })).toHaveTextContent(
      "הניתוקים החלו לאחר השינוי האחרון.",
    );
    expect(screen.getByRole("region", { name: "ציר זמן" })).toHaveTextContent("05/10/2026 12:15");
    expect(screen.queryByRole("region", { name: "משאבים מבוקשים" })).not.toBeInTheDocument();
    expect(screen.queryByText("תגובה ראשונה")).not.toBeInTheDocument();
  });

  it("omits empty narrative and resource sections while keeping known timeline gaps explicit", () => {
    show(detail({ kind: "request", description: null, resources: [], opened_at: null }));

    expect(screen.queryByRole("region", { name: "פרטי הבקשה" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "משאבים מבוקשים" })).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "ציר זמן" })).toHaveTextContent("לא נרשם");
  });
});
