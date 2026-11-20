import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { validateRecordDetail } from "@/api/dashboardValidate";
import { RecordDetailFields } from "@/features/dashboards/RecordDetail";
import type {
  DetailField,
  DetailVariable,
  RecordDetail,
  VariablesCoverage,
} from "@/types/dashboards";

import { team } from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * The dialog a table row opens: the fields that have content, from the registry, and nothing else.
 *
 * What is pinned is the owner's rule for the modals - each record shows *its own* fields, no
 * label over an empty box, `0` and "לא" drawn as the answers they are, a reference without a name
 * not drawn as its identity, a field the profile has no name for said once - and that a field the
 * API adds appears without the component knowing its name.
 */

const text = (value: string) => ({ kind: "text" as const, text: value, items: [] });

function field(
  key: string,
  label: string,
  value: DetailField["value"],
  group = "content",
  order = 10,
) {
  return {
    key,
    label,
    group,
    group_label:
      { identity: "זיהוי", status: "מצב", content: "תוכן", people: "גורמים" }[group] ?? group,
    order,
    evidence: "USER_CONFIRMED",
    value,
  } satisfies DetailField;
}

function variable(
  name: string,
  value: DetailVariable["value"],
  label = name,
  order: number | null = null,
): DetailVariable {
  return { name, label, order, value };
}

function detail(overrides: Partial<RecordDetail> = {}): RecordDetail {
  return validateRecordDetail({
    ...team("Network"),
    kind: "request",
    sys_id: "q1",
    number: "RITM0010081",
    short_description: "הגדלת CPU",
    description: null,
    status_key: "in_progress",
    status_label: "בטיפול",
    status_value: "in_progress",
    impact: "normal",
    impact_label: "Normal",
    urgent: null,
    service: null,
    project: null,
    project_id: null,
    opened_at: "2026-10-04T10:13:39Z",
    resolved_at: null,
    closed_at: null,
    first_response_at: null,
    first_response_minutes: null,
    resources: [],
    fields: [],
    variables: [],
    unbound: [],
    created_at: null,
    updated_at: null,
    ...overrides,
  });
}

function show(data: RecordDetail) {
  return renderWithProviders(
    <RecordDetailFields detail={data} timezone="Asia/Jerusalem" recordUrl={null} />,
  );
}

describe("the registry's fields", () => {
  it("draws a field it was given, by its label, without knowing its name", () => {
    show(detail({ fields: [field("brand_new_field", "שדה חדש", text("ערך חדש"))] }));

    expect(screen.getByText("שדה חדש")).toBeInTheDocument();
    expect(screen.getByText("ערך חדש")).toBeInTheDocument();
  });

  it("gathers the groups into a few sections, and draws no heading for one without fields", () => {
    show(
      detail({
        fields: [
          field("a", "א", text("1"), "status", 10),
          field("b", "ב", text("2"), "content", 20),
          field("c", "ג", text("3"), "time", 30),
        ],
      }),
    );

    // status, content and time are one section: what the record is about.
    const details = screen.getByRole("region", { name: "פרטים" });
    expect(within(details).getByText("א")).toBeInTheDocument();
    expect(within(details).getByText("ב")).toBeInTheDocument();
    expect(within(details).getByText("ג")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "גורמים" })).not.toBeInTheDocument();
  });

  it("keeps a group the registry adds later in a section of its own", () => {
    show(detail({ fields: [field("z", "ז", text("1"), "newgroup", 10)] }));

    expect(screen.getByRole("region", { name: "newgroup" })).toBeInTheDocument();
  });

  it("draws a list as its members", () => {
    show(
      detail({
        fields: [
          field("provider", "היכן הקוד רץ", {
            kind: "list",
            text: "Openshift, Openstack",
            items: ["Openshift", "Openstack"],
          }),
        ],
      }),
    );

    const section = screen.getByRole("region", { name: "פרטים" });
    expect(
      within(section)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["Openshift", "Openstack"]);
  });

  it("draws a no as a no, and a zero as a zero", () => {
    show(
      detail({
        fields: [
          field("monitored", "האם עלה בניטור?", { kind: "boolean", text: "לא", items: [] }),
          field("count", "ספירה", { kind: "number", text: "0", items: [] }),
        ],
      }),
    );

    expect(screen.getByText("האם עלה בניטור?").nextSibling).toHaveTextContent("לא");
    expect(screen.getByText("ספירה").nextSibling).toHaveTextContent("0");
  });

  it("draws a time in the application's zone", () => {
    show(
      detail({
        fields: [
          field("work_start", "תחילת התקלה", {
            kind: "datetime",
            text: "2026-10-04T10:13:39+00:00",
            items: [],
          }),
          field("past", "תאריך", { kind: "date", text: "2026-03-02", items: [] }),
        ],
      }),
    );

    expect(screen.getByText("תחילת התקלה").nextSibling).toHaveTextContent("04/10/2026 13:13");
    expect(screen.getByText("תאריך").nextSibling).toHaveTextContent("02/03/2026");
  });

  it("does not draw the registry's copy of what the core already says", () => {
    show(
      detail({
        fields: [
          field("number", "מספר", text("RITM0010081"), "identity"),
          field("short_description", "תקציר", text("הגדלת CPU"), "identity"),
          field("opened_at", "נפתחה", text("x"), "identity"),
          field("requester_name", "מבקש", text("Dana"), "people"),
        ],
      }),
    );

    expect(screen.queryByText("תקציר")).not.toBeInTheDocument();
    expect(screen.getByText("מבקש")).toBeInTheDocument();
    expect(screen.getAllByText("מספר")).toHaveLength(1);
  });

  it("shows a request's catalog name once in the hero and keeps its source and other fields", async () => {
    show(
      detail({
        short_description: "Legacy request summary",
        names: { short_description: "short_description" },
        fields: [
          {
            ...field("catalog_item_name", "שם פריט הקטלוג", text("שם קטלוג"), "identity"),
            source: "cat_item.name",
          },
          field("u_environment", "סביבה", text("Production")),
        ],
      }),
    );

    const hero = screen.getByRole("region", { name: "פרטי הרשומה" });
    expect(within(hero).getByText("שם קטלוג")).toBeInTheDocument();
    expect(screen.getAllByText("שם קטלוג")).toHaveLength(1);
    expect(screen.queryByText("Legacy request summary")).not.toBeInTheDocument();
    expect(screen.queryByText("שם פריט הקטלוג")).not.toBeInTheDocument();
    expect(screen.getByText("סביבה").nextSibling).toHaveTextContent("Production");
    expect(screen.queryByText("cat_item.name")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    expect(within(hero).getByText("cat_item.name")).toBeInTheDocument();
    expect(screen.getAllByText("cat_item.name")).toHaveLength(1);
    expect(screen.queryByText("short_description")).not.toBeInTheDocument();
  });

  it.each([
    { fields: [] },
    { fields: [field("catalog_item_name", "שם פריט הקטלוג", text(""), "identity")] },
  ])(
    "does not fall back to a request's legacy summary when the catalog name is missing (%#)",
    async ({ fields }) => {
      show(
        detail({
          short_description: "Legacy request summary",
          names: { short_description: "short_description" },
          fields,
        }),
      );

      const hero = screen.getByRole("region", { name: "פרטי הרשומה" });
      // The name is not drawn from the legacy summary: its place says "—" (so does an empty service).
      expect(within(hero).getAllByText("—").length).toBeGreaterThanOrEqual(1);
      expect(screen.queryByText("Legacy request summary")).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

      expect(within(hero).getByText("cat_item.name")).toBeInTheDocument();
      expect(screen.queryByText("short_description")).not.toBeInTheDocument();
    },
  );

  it("keeps an incident's catalog field when the core does not show it", () => {
    show(
      detail({
        kind: "incident",
        fields: [field("catalog_item_name", "שם פריט הקטלוג", text("קטלוג הטיקט"), "identity")],
      }),
    );

    expect(screen.getByText("שם פריט הקטלוג").nextSibling).toHaveTextContent("קטלוג הטיקט");
  });

  it("says a reference without a name is a reference and never prints an identity", () => {
    show(
      detail({
        fields: [field("environment_ref", "סביבה", { kind: "reference", text: null, items: [] })],
      }),
    );

    expect(screen.getByText("סביבה").nextSibling).toHaveTextContent("הפניה ללא שם");
  });
});

describe("a request's form", () => {
  it("lists its own answers among the details, in the order the API gave them", () => {
    show(
      detail({
        variables: [
          variable("cpu", text("8"), "מספר מעבדים", 100),
          variable("ram", text("16"), "זיכרון", 200),
        ],
      }),
    );

    // They are cards of the details section; the section "שדות הטופס" is gone (2026-11-03).
    expect(screen.queryByRole("region", { name: "שדות הטופס" })).not.toBeInTheDocument();
    const section = screen.getByRole("region", { name: "פרטים" });
    const labels = within(section)
      .getAllByRole("term")
      .map((term) => term.textContent);
    expect(labels).toEqual(["מספר מעבדים", "זיכרון"]);
  });

  it("draws them after the registry's fields of the details", () => {
    show(
      detail({
        fields: [field("category", "קטגוריה", text("רשת"), "content")],
        variables: [variable("cpu", text("8"), "מספר מעבדים", 100)],
      }),
    );

    const labels = within(screen.getByRole("region", { name: "פרטים" }))
      .getAllByRole("term")
      .map((term) => term.textContent);
    expect(labels).toEqual(["קטגוריה", "מספר מעבדים"]);
  });

  it("does not draw the four budget questions, which are the resources' cards already", () => {
    show(
      detail({
        names: {
          cpu: "variables.requested_cpu",
          memory: "variables.requested_ram",
          block_storage: "variables.requested_block_storage",
          object_storage: "variables.requested_object_storage",
        },
        variables: [
          variable("requested_cpu", text("4"), "Additional Amount of CPU (Limits)", 1),
          variable("requested_ram", text("16"), "Additional Amount of RAM (GiB)", 2),
          variable(
            "requested_block_storage",
            text("200"),
            "Additional Amount of Block Storage (GiB)",
            3,
          ),
          variable(
            "requested_object_storage",
            text("1000"),
            "Additional Amount of Object Storage (GiB)",
            4,
          ),
          variable("backup_required", text("כן"), "נדרש גיבוי", 5),
        ],
      }),
    );

    expect(screen.queryByText(/Additional Amount of/)).not.toBeInTheDocument();
    expect(screen.getByText("נדרש גיבוי")).toBeInTheDocument();
  });

  it("matches a budget question by the name the deployment gave it, whatever its case", () => {
    show(
      detail({
        names: { cpu: "variables.requested_cpu" },
        variables: [variable("Requested_CPU", text("4"), "כמה מעבדים", 1)],
      }),
    );

    expect(screen.queryByText("כמה מעבדים")).not.toBeInTheDocument();
  });

  it("draws an answer of zero and an answer of no", () => {
    show(
      detail({
        variables: [
          variable("storage", { kind: "number", text: "0", items: [] }, "אחסון"),
          variable("new_project", { kind: "boolean", text: "לא", items: [] }, "פרויקט חדש"),
        ],
      }),
    );

    expect(screen.getByText("אחסון").nextSibling).toHaveTextContent("0");
    expect(screen.getByText("פרויקט חדש").nextSibling).toHaveTextContent("לא");
  });

  it("draws no section for a request whose form has nothing to say", () => {
    show(detail({ variables: [] }));

    expect(screen.queryByRole("region", { name: "שדות הטופס" })).not.toBeInTheDocument();
  });

  it("gives a long answer a line of its own", () => {
    show(
      detail({
        variables: [variable("comments", text("שורה ראשונה\nשורה שנייה"), "הערות")],
      }),
    );

    expect(screen.getByText("הערות").closest("div")).toHaveClass("ops-detail__field--wide");
  });

  it("is not drawn for a ticket or a problem", () => {
    show(detail({ kind: "incident", variables: [variable("cpu", text("8"), "מעבדים")] }));

    expect(screen.queryByText("מעבדים")).not.toBeInTheDocument();
  });
});

describe("a request's cluster", () => {
  it("is a card of the strip beside the project, and only the strip draws it", () => {
    show(
      detail({
        project: "פרויקט א",
        cluster: "cl-prod-1",
        // The registry also lists the cluster as a field; the strip's card is the one drawn.
        fields: [field("cluster", "קלאסטר", text("cl-prod-1"), "content")],
      }),
    );

    const strip = screen.getByRole("group", { name: "תמונת מצב" });
    expect(within(strip).getByText("קלאסטר").nextSibling).toHaveTextContent("cl-prod-1");
    expect(within(strip).getByText("פרויקט").nextSibling).toHaveTextContent("פרויקט א");
    expect(screen.getAllByText("cl-prod-1")).toHaveLength(1);
  });

  it("is no card for a request that names none, and none for a ticket", () => {
    show(detail({ project: "פרויקט א", cluster: null }));
    expect(screen.queryByText("קלאסטר")).not.toBeInTheDocument();
  });

  it("is not drawn on a ticket, whatever the API sent", () => {
    show(detail({ kind: "incident", cluster: "cl-prod-1" }));
    expect(screen.queryByText("קלאסטר")).not.toBeInTheDocument();
  });
});

describe("a request's form that was not read", () => {
  const coverage = (state: VariablesCoverage["state"], blockage: string | null = null) => ({
    state,
    baseline: null,
    read_through: null,
    blockage,
  });

  it("says so, instead of drawing the same nothing as a form with no answers", () => {
    show(detail({ variables: [], variables_coverage: coverage("no_baseline") }));

    expect(screen.queryByRole("region", { name: "שדות הטופס" })).not.toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("טרם הופעלה");
    // The note stands under the details, the only section a form's answers are in.
    expect(within(screen.getByRole("region", { name: "פרטים" })).getByRole("note")).toBe(
      screen.getByRole("note"),
    );
  });

  it.each([
    ["off", "כבויה"],
    ["no_baseline", "טרם הופעלה"],
    ["before_baseline", "לפני תחילת הקליטה"],
    ["not_read_yet", "טרם נקלטו"],
    ["blocked", "לא הושלמה"],
  ] as const)("has its own words for %s", (state, words) => {
    show(detail({ variables: [], variables_coverage: coverage(state) }));

    expect(screen.getByRole("note")).toHaveTextContent(words);
  });

  it("says nothing for a form that was read and is empty", () => {
    show(detail({ variables: [], variables_coverage: coverage("covered") }));

    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("says nothing on an answer from before the coverage existed", () => {
    show(detail({ variables: [] }));

    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("says a form that was read only in part is partial, beneath what it holds", () => {
    show(
      detail({
        variables: [variable("cpu", text("8"), "מספר מעבדים")],
        variables_coverage: coverage("before_baseline"),
      }),
    );

    const details = screen.getByRole("region", { name: "פרטים" });
    expect(within(details).getByText("מספר מעבדים")).toBeInTheDocument();
    expect(within(details).getByRole("note")).toHaveTextContent("ייתכן שפרטים מהטופס חסרים");
  });

  it("is not said on a ticket", () => {
    show(detail({ kind: "incident", variables_coverage: coverage("blocked") }));

    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("is refused by the validator when the state is not one the API knows", () => {
    expect(() =>
      validateRecordDetail({
        ...team("Network"),
        kind: "request",
        sys_id: "q9",
        variables_coverage: { state: "mystery" },
      }),
    ).toThrow();
  });
});

describe("no empty boxes", () => {
  it("draws no description, service or project line for a record that has none", () => {
    show(detail({ kind: "incident", description: null, service: null, project: null }));

    expect(screen.queryByText("תיאור")).not.toBeInTheDocument();
    expect(screen.queryByText("שירות")).not.toBeInTheDocument();
    expect(screen.queryByText("פרויקט")).not.toBeInTheDocument();
  });

  it("draws the description when there is one", () => {
    show(detail({ description: "הטקסט המלא" }));

    expect(screen.getByText("תיאור")).toBeInTheDocument();
    expect(screen.getByText("הטקסט המלא")).toBeInTheDocument();
  });

  it("still says a time the dashboards measure was not recorded", () => {
    show(detail({ kind: "incident", first_response_at: null, closed_at: null }));

    expect(screen.getAllByText("לא נרשם").length).toBeGreaterThanOrEqual(2);
  });

  it("names the fields the profile cannot read once, not as a box each", () => {
    show(
      detail({
        kind: "incident",
        unbound: [
          { key: "body_what_happened", label: "מה קרה?", binding: "" },
          { key: "body_how_can_we_help", label: "איך אפשר לעזור?", binding: "" },
        ],
      }),
    );

    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("מה קרה?, איך אפשר לעזור?");
    expect(screen.queryByText("מה קרה?")).not.toBeInTheDocument();
  });

  it("says nothing about unbound fields when there are none", () => {
    show(detail());

    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });
});

describe("an older answer without the registry's parts", () => {
  it("is still a record: nothing registry-driven is drawn", () => {
    const old = validateRecordDetail({
      ...team("Network"),
      kind: "incident",
      sys_id: "r1",
      number: "INC1",
      short_description: "x",
      description: null,
      status_key: null,
      status_label: null,
      status_value: null,
      impact: null,
      impact_label: null,
      urgent: null,
      service: null,
      project: null,
      project_id: null,
      opened_at: null,
      resolved_at: null,
      closed_at: null,
      first_response_at: null,
      first_response_minutes: null,
      resources: [],
      created_at: null,
      updated_at: null,
    });

    expect(old.fields).toEqual([]);
    expect(old.variables).toEqual([]);
    expect(old.unbound).toEqual([]);
  });
});

describe("the record's identity and narrative", () => {
  it("keeps the identity and named narrative together in the hero, like an activity", () => {
    show(
      detail({
        short_description: "Legacy request summary",
        description: "תיאור מלא",
        fields: [field("catalog_item_name", "שם פריט הקטלוג", text("נושא הרשומה"), "identity")],
      }),
    );

    const hero = screen.getByRole("region", { name: "פרטי הרשומה" });
    expect(hero).toHaveTextContent("RITM0010081");
    expect(hero).toHaveTextContent("נושא הרשומה");
    expect(within(hero).getByRole("region", { name: "פרטי הבקשה" })).toHaveTextContent("תיאור מלא");
  });
});

describe("the field names checkbox, like the activity's", () => {
  const named = () =>
    detail({
      names: { number: "number", short_description: "short_description", team: "assignment_group" },
      fields: [
        {
          ...field("catalog_item_name", "שם פריט הקטלוג", text("Catalog request name"), "identity"),
          source: "cat_item.name",
        },
        { ...field("u_environment", "סביבה", text("Production")), source: "u_environment" },
      ],
      variables: [variable("requested_cpu", text("8"), "CPU")],
    });

  it("shows no technical name until it is checked", () => {
    show(named());

    expect(screen.getByRole("checkbox", { name: /field_name/ })).not.toBeChecked();
    expect(screen.queryByText("assignment_group")).not.toBeInTheDocument();
    expect(screen.queryByText("u_environment")).not.toBeInTheDocument();
  });

  it("names the core fields, the registry's fields and the form's answers once it is", async () => {
    show(named());

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    expect(screen.getByText("number")).toBeInTheDocument();
    expect(screen.getByText("cat_item.name")).toBeInTheDocument();
    expect(screen.queryByText("short_description")).not.toBeInTheDocument();
    expect(screen.getByText("assignment_group")).toBeInTheDocument();
    expect(screen.getByText("u_environment")).toBeInTheDocument();
    expect(screen.getByText("requested_cpu")).toBeInTheDocument();
  });

  it("gives the problem's nature a violet CloudVision name, not a ServiceNow one", async () => {
    show(detail({ kind: "problem", nature_label: "רשת" }));

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    expect(screen.getByText("problem_nature")).toHaveClass("coord-tech--own");
  });
});
