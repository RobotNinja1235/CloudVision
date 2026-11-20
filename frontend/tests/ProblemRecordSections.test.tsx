import { readFileSync } from "node:fs";
import { join } from "node:path";

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { validateRecordDetail } from "@/api/dashboardValidate";
import { RecordDetailFields } from "@/features/dashboards/RecordDetail";
import type { RecordDetail } from "@/types/dashboards";

import { team } from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * What a problem's record says, and where (the owner, 2026-10-27).
 *
 * - its **service** is the form's own, in the strip, with its ServiceNow name (`cmdb_ci`);
 * - there is no section for who it concerns: whatever was in it is a detail like the rest, and the
 *   texts that are joined to the description (the operational significance, the details of the
 *   reason, the internal info) are not cards of their own;
 * - its **description** is those texts one under the other, two lines apart, and the field names
 *   say which were joined;
 * - the **impact** is a row of blue pills;
 * - its **nature** is a section of its own, with the problems like it: the same service, the same
 *   nature, in the two months before it began.
 */

function field(key: string, label: string, group: string, text: string, extra: object = {}) {
  return {
    key,
    label,
    group,
    group_label: group === "people" ? "גורמים" : "תוכן",
    order: 1,
    evidence: "PHOTO_OBSERVED",
    source: `u_${key}`,
    value: { kind: "text", text, items: [] },
    ...extra,
  };
}

function problem(overrides: Record<string, unknown> = {}): RecordDetail {
  return validateRecordDetail({
    ...team("Network"),
    kind: "problem",
    sys_id: "p1",
    number: "PRB0010001",
    short_description: "שגיאות הרשאה באחסון",
    description: "טקסט א\n\nטקסט ב\n\nטקסט ג",
    status_key: "investigating",
    status_label: "בתחקור",
    status_value: "101",
    service: "Operational Monitoring",
    opened_at: "2026-10-10T00:47:50Z",
    resolved_at: null,
    nature_label: "קונפיגורציה ושינוי",
    names: {
      service: "cmdb_ci",
      team: "assignment_group",
      description: "description + u_details_of_operational_significance + u_internal_info",
    },
    fields: [
      field("impact_list", "השפעה", "content", "השבתה חלקית, ירידה בשרידות", {
        value: {
          kind: "list",
          text: "השבתה חלקית, ירידה בשרידות",
          items: ["השבתה חלקית", "ירידה בשרידות"],
        },
      }),
      field("reason", "סיבה לתקלה", "content", "טעות אנוש"),
      field("service", "שירות", "people", "Operational Monitoring", { source: "cmdb_ci" }),
      field("operational_significance", "משמעות תפעולית", "content", "טקסט א"),
      field("reason_details", "פירוט סיבת התקלה", "content", "טקסט ב"),
    ],
    ...overrides,
  });
}

function similar(overrides: Record<string, unknown> = {}) {
  return {
    state: "found",
    reason: null,
    window_start: "2026-08-10T00:47:50Z",
    window_end: "2026-10-10T00:47:50Z",
    total: 2,
    items: [
      {
        ...team("Storage"),
        sys_id: "s2",
        number: "PRB0010002",
        short_description: "כשל באחסון אובייקטים",
        started_at: "2026-10-05T08:00:00Z",
        status_key: "investigating",
        status_label: "בתחקור",
      },
      {
        ...team("Storage"),
        sys_id: "s3",
        number: "PRB0010003",
        short_description: null,
        started_at: "2026-09-20T08:00:00Z",
        status_key: "resolved",
        status_label: "נפתר",
      },
    ],
    ...overrides,
  };
}

function show(data: RecordDetail, extra: Partial<Parameters<typeof RecordDetailFields>[0]> = {}) {
  return renderWithProviders(
    <RecordDetailFields
      detail={data}
      timezone="Asia/Jerusalem"
      recordUrl={null}
      recordUrlOf={(sysId) => `https://example.service-now.com/problem.do?sys_id=${sysId}`}
      {...extra}
    />,
  );
}

const names = async () =>
  await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

describe("a problem's service", () => {
  it("is in the strip, with the name it has in ServiceNow", async () => {
    show(problem());

    const strip = screen.getByRole("group", { name: "תמונת מצב" });
    expect(within(strip).getByText("שירות").closest("div")).toHaveTextContent(
      "Operational Monitoring",
    );

    await names();

    expect(within(strip).getByText("cmdb_ci")).toBeInTheDocument();
  });

  it("is not drawn a second time among the details", () => {
    show(problem());

    const details = screen.getByRole("region", { name: "פרטים" });
    expect(within(details).queryByText("שירות")).not.toBeInTheDocument();
  });
});

describe("the section for who a problem concerns", () => {
  it("is gone: what the registry put in it is a detail like the rest", () => {
    show(
      problem({
        fields: [
          field("reason", "סיבה לתקלה", "content", "טעות אנוש"),
          field("on_call", "תורן", "people", "דנה"),
        ],
      }),
    );

    expect(screen.queryByRole("region", { name: "גורמים" })).not.toBeInTheDocument();
    const details = screen.getByRole("region", { name: "פרטים" });
    expect(within(details).getByText("תורן")).toBeInTheDocument();
    expect(within(details).getByText("סיבה לתקלה")).toBeInTheDocument();
    // One section, not two.
    expect(screen.getAllByRole("region", { name: "פרטים" })).toHaveLength(1);
  });

  it("is still there for a ticket, which the owner did not ask to change", () => {
    show(
      problem({
        kind: "incident",
        fields: [field("on_call", "תורן", "people", "דנה")],
      }),
    );

    expect(screen.getByRole("region", { name: "גורמים" })).toHaveTextContent("תורן");
  });
});

describe("the texts joined to a problem's description", () => {
  it("are not cards of their own, and neither is the service", () => {
    show(problem());

    const details = screen.getByRole("region", { name: "פרטים" });
    for (const label of ["משמעות תפעולית", "פירוט סיבת התקלה", "שירות"]) {
      expect(within(details).queryByText(label)).not.toBeInTheDocument();
    }
    expect(within(details).getByText("סיבה לתקלה")).toBeInTheDocument();
  });

  it("are the description, two lines apart, and the names say which were joined", async () => {
    show(problem());

    const description = screen.getByRole("region", { name: "תיאור התקלה" });
    expect(description).toHaveTextContent("טקסט א");
    expect(description.querySelector(".ops-detail__text")?.textContent).toBe(
      "טקסט א\n\nטקסט ב\n\nטקסט ג",
    );

    await names();

    expect(
      within(description).getByText(
        "description + u_details_of_operational_significance + u_internal_info",
      ),
    ).toBeInTheDocument();
  });
});

describe("a problem's impact", () => {
  it("is a field of its own, drawn as a row of pills that the stylesheet makes blue", () => {
    show(problem());

    const impact = document.querySelector<HTMLElement>('[data-field="impact_list"]')!;
    expect(
      within(impact)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["השבתה חלקית", "ירידה בשרידות"]);
    expect(impact.querySelector(".ops-detail__list")).not.toBeNull();

    const css = readFileSync(
      join(__dirname, "..", "src", "styles", "record-detail.css"),
      "utf8",
    ).replace(/\/\*[\s\S]*?\*\//g, "");
    const rule = css.match(
      /\.record-detail \[data-field="impact_list"\] \.ops-detail__list li \{([^}]*)\}/,
    );
    expect(rule, "a rule for the impact pills").not.toBeNull();
    // Blue: a blue fill, a blue edge and blue ink - not the neutral pill the other lists wear.
    expect(rule![1]).toMatch(/background-color:\s*#dbeafe/);
    expect(rule![1]).toMatch(/border-color:\s*#9ec5fe/);
    expect(rule![1]).toMatch(/color:\s*#0a3a8a/);
  });
});

describe("a problem's nature", () => {
  it("is a section of its own, with the mark that says a model chose it - and not in the strip", async () => {
    show(problem({ similar: similar({ state: "none", total: 0, items: [] }) }));

    const section = screen.getByRole("region", { name: "מהות התקלה" });
    const nature = section.querySelector<HTMLElement>('[data-field="problem_nature"]')!;
    expect(nature).toHaveTextContent("קונפיגורציה ושינוי");
    expect(nature.querySelector(".coord-ai")).not.toBeNull();
    expect(
      within(screen.getByRole("group", { name: "תמונת מצב" })).queryByText("מהות התקלה"),
    ).not.toBeInTheDocument();

    await names();

    // CloudVision's own, so in violet.
    expect(within(nature).getByText("problem_nature")).toHaveClass("coord-tech--own");
  });

  it("says a problem no model has read yet is not classified", () => {
    show(
      problem({ nature_label: null, similar: similar({ state: "unknown", reason: "no_nature" }) }),
    );

    const section = screen.getByRole("region", { name: "מהות התקלה" });
    expect(section.querySelector('[data-field="problem_nature"]')).toHaveTextContent("טרם סווגה");
  });

  it("sits between the details and the timeline", () => {
    show(problem({ similar: similar() }));

    const regions = screen
      .getAllByRole("region")
      .map((region) => region.getAttribute("aria-label"));
    expect(regions.indexOf("פרטים")).toBeLessThan(regions.indexOf("מהות התקלה"));
    expect(regions.indexOf("מהות התקלה")).toBeLessThan(regions.indexOf("ציר זמן"));
  });

  it("is not drawn for a ticket or a request", () => {
    for (const kind of ["incident", "request"] as const) {
      const view = show(problem({ kind, similar: null }));

      expect(screen.queryByRole("region", { name: "מהות התקלה" })).not.toBeInTheDocument();
      view.unmount();
    }
  });
});

describe("were there problems like this one lately", () => {
  const answer = () =>
    document.querySelector<HTMLElement>('[data-field="similar_problems"]') as HTMLElement;

  it("says yes and how many, and lists them: the number, the name, when it began, where it stands", () => {
    show(problem({ similar: similar() }));

    expect(answer()).toHaveTextContent("כן");
    expect(answer()).toHaveTextContent("2");
    expect(answer()).toHaveTextContent("האם היו תקלות דומות בחודשיים האחרונים?");

    const list = screen.getByRole("region", { name: /תקלות דומות בחודשיים האחרונים/ });
    expect(list).toHaveTextContent("2 תקלות באותו שירות ובאותה מהות");
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]!).getByRole("link", { name: "PRB0010002" })).toHaveAttribute(
      "href",
      "https://example.service-now.com/problem.do?sys_id=s2",
    );
    expect(rows[0]).toHaveTextContent("כשל באחסון אובייקטים");
    expect(rows[0]).toHaveTextContent("05/10/2026");
    expect(rows[0]).toHaveTextContent("בתחקור");
    // A problem with no name is its number, never a blank.
    expect(rows[1]).toHaveTextContent("PRB0010003");
    expect(rows[1]).toHaveTextContent("נפתר");
  });

  it("says one problem in the singular", () => {
    show(problem({ similar: similar({ total: 1, items: [similar().items[0]] }) }));

    expect(screen.getByRole("region", { name: /תקלות דומות בחודשיים האחרונים/ })).toHaveTextContent(
      "תקלה 1 נמצאה באותו שירות ובאותה מהות",
    );
  });

  it("says how many of the total are shown when the total is more than the list", () => {
    show(problem({ similar: similar({ total: 31 }) }));

    expect(screen.getByRole("region", { name: /תקלות דומות בחודשיים האחרונים/ })).toHaveTextContent(
      "מוצגות 2 האחרונות מתוך 31",
    );
  });

  it("opens a problem's own record from its name, which is a button only where it can open one", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    const view = show(problem({ similar: similar() }), { onOpenRecord: onOpen });

    await user.click(screen.getByRole("button", { name: "כשל באחסון אובייקטים" }));

    expect(onOpen).toHaveBeenCalledWith("s2", "PRB0010002");
    view.unmount();

    show(problem({ similar: similar() }));
    expect(screen.queryByRole("button", { name: "כשל באחסון אובייקטים" })).not.toBeInTheDocument();
    expect(screen.getByText("כשל באחסון אובייקטים")).toBeInTheDocument();
  });

  it("says no, and draws no list, when there were none", () => {
    show(problem({ similar: similar({ state: "none", total: 0, items: [] }) }));

    expect(answer()).toHaveTextContent("לא");
    expect(answer()).not.toHaveTextContent("כן");
    expect(screen.queryByRole("region", { name: /תקלות דומות בחודשיים האחרונים/ })).toBeNull();
  });

  it.each([
    ["no_service", "לתקלה אין שירות להשוואה"],
    ["no_nature", "למהות התקלה טרם נקבע סיווג להשוואה"],
    ["no_start", "לתקלה אין מועד התחלה להשוואה"],
  ] as const)("says it cannot be told, and why, instead of saying no: %s", (reason, why) => {
    show(problem({ similar: similar({ state: "unknown", reason, total: 0, items: [] }) }));

    expect(answer()).toHaveTextContent("לא ניתן לבדוק");
    expect(answer()).toHaveTextContent(why);
    expect(answer()).not.toHaveTextContent("כן");
    expect(screen.queryByRole("region", { name: /תקלות דומות בחודשיים האחרונים/ })).toBeNull();
  });
});

describe("the answer's shape", () => {
  it("is refused when its state is not one of the three", () => {
    expect(() => problem({ similar: similar({ state: "maybe" }) })).toThrow();
  });

  it("is refused when its reason is not one it knows", () => {
    expect(() => problem({ similar: similar({ state: "unknown", reason: "bored" }) })).toThrow();
  });

  it("is absent on an answer from before it existed, which says nothing", () => {
    expect(problem({ similar: undefined }).similar).toBeNull();
    expect(problem({ similar: null }).similar).toBeNull();
  });
});
