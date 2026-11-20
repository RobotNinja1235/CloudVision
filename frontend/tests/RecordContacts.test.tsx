import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { validateRecordDetail } from "@/api/dashboardValidate";
import { RecordDetailFields } from "@/features/dashboards/RecordDetail";
import type { DetailContact, DetailField, RecordDetail } from "@/types/dashboards";

import { team } from "./dashboardKit";
import { renderWithProviders } from "./testUtils";

/**
 * The person a record's dialog names: a name and a phone, and how far to believe them.
 *
 * What is pinned is the owner's rule (spec chapter 16): the person's own row is shown as it is; a
 * phone that is not there says so and no older number takes its place; a person who has not been
 * read yet is shown from the record's snapshot and said to be that; a record that names nobody
 * says so; and the snapshot fields the registry also carries are not drawn a second time.
 */

function contact(overrides: Partial<DetailContact> = {}): DetailContact {
  return {
    role: "caller",
    state: "resolved",
    name: "בת לוי",
    phone: "0529999999",
    name_source: "user",
    phone_source: "user",
    as_of: "2026-10-19T10:00:00Z",
    ...overrides,
  };
}

function detail(
  contacts: DetailContact[],
  fields: DetailField[] = [],
  extra: Record<string, unknown> = {},
): RecordDetail {
  return validateRecordDetail({
    ...team("Network"),
    kind: "incident",
    sys_id: "i1",
    number: "INC0010001",
    short_description: "האשכול איטי",
    description: null,
    status_key: "in_progress",
    status_label: "בטיפול",
    status_value: "in_progress",
    impact: "urgent",
    impact_label: "Urgent",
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
    fields,
    contacts,
    variables: [],
    unbound: [],
    created_at: null,
    updated_at: null,
    ...extra,
  });
}

function show(data: RecordDetail) {
  return renderWithProviders(
    <RecordDetailFields detail={data} timezone="Asia/Jerusalem" recordUrl={null} />,
  );
}

function person(): HTMLElement {
  // The person is two cards of the details section, with no section of their own.
  return screen.getByRole("region", { name: "פרטים" });
}

describe("a person who was read", () => {
  it("shows the name and the phone as the person's own row has them", () => {
    show(detail([contact()]));

    const section = person();
    expect(within(section).getByText("פונה")).toBeInTheDocument();
    expect(within(section).getByText("בת לוי")).toBeInTheDocument();
    expect(within(section).getByText("0529999999")).toHaveAttribute("dir", "ltr");
    // When the person was last confirmed is the phone's tooltip, not a card of its own.
    expect(within(section).getByText("0529999999").closest("span")).toHaveAttribute(
      "title",
      expect.stringContaining("אומת"),
    );
    expect(within(section).queryByText("אומת")).not.toBeInTheDocument();
  });

  it("names the role the record gives the person", () => {
    show(detail([contact({ role: "requester" })]));

    // A request's requester is the same person the ticket calls the caller: the word is "פונה".
    expect(within(person()).getByText("פונה")).toBeInTheDocument();
  });
});

describe("a phone that is not there", () => {
  it("says so, and shows no number", () => {
    show(detail([contact({ state: "phone_unavailable", phone: null, phone_source: null })]));

    const section = person();
    expect(within(section).getByText("בת לוי")).toBeInTheDocument();
    expect(within(section).getByText("טלפון לא זמין")).toBeInTheDocument();
    expect(within(section).queryByText("0529999999")).not.toBeInTheDocument();
  });

  it("marks a phone that came with the record rather than from the person's own row", () => {
    show(detail([contact({ phone: "0501234567", phone_source: "snapshot" })]));

    expect(within(person()).getByText(/נשמר עם הרשומה/)).toBeInTheDocument();
  });
});

describe("a person who has not been read, or was not found", () => {
  it("shows the snapshot and says it is one", () => {
    show(
      detail([
        contact({
          state: "pending",
          name_source: "snapshot",
          phone_source: "snapshot",
          phone: "0501234567",
        }),
      ]),
    );

    const section = person();
    expect(within(section).getByText("0501234567")).toBeInTheDocument();
    expect(within(section).getByText(/טרם נקלטו מהמקור/)).toBeInTheDocument();
    expect(within(section).getByText("0501234567").closest("span")).toHaveAttribute(
      "title",
      expect.stringContaining("נכון ל"),
    );
  });

  it("says the instance returned nobody", () => {
    show(detail([contact({ state: "not_found", name_source: "snapshot" })]));

    expect(within(person()).getByText(/לא נמצא במקור/)).toBeInTheDocument();
  });
});

describe("a record that names nobody", () => {
  it("says no contact was defined and draws no name or phone", () => {
    show(
      detail([
        contact({
          role: "contact",
          state: "no_contact",
          name: null,
          phone: null,
          name_source: null,
          phone_source: null,
          as_of: null,
        }),
      ]),
    );

    const section = person();
    expect(within(section).getByText("לא הוגדר איש קשר")).toBeInTheDocument();
    expect(within(section).queryByText("טלפון")).not.toBeInTheDocument();
  });
});

describe("the snapshot fields of the registry", () => {
  const snapshot: DetailField[] = [
    {
      key: "caller_phone",
      label: "טלפון",
      group: "people",
      group_label: "גורמים",
      order: 81,
      evidence: "PHOTO_OBSERVED",
      value: { kind: "text", text: "0501234567", items: [] },
    },
  ];

  it("are not drawn a second time when the contacts block says the person", () => {
    show(detail([contact()], snapshot));

    expect(screen.queryByRole("region", { name: "גורמים" })).not.toBeInTheDocument();
    expect(screen.queryByText("0501234567")).not.toBeInTheDocument();
  });

  it("are still drawn by an answer that carries no contacts", () => {
    show(detail([], snapshot));

    expect(screen.getByText("0501234567")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "איש קשר" })).not.toBeInTheDocument();
  });
});

describe("the answer's shape", () => {
  it("refuses a contact state it does not know", () => {
    expect(() => detail([contact({ state: "mystery" as DetailContact["state"] })])).toThrow();
  });
});

describe("a ticket's first answer, in four statements", () => {
  const saying = (history: string) => detail([], [], { first_response_history: history });

  it("says nobody has answered only when the whole journal was read", () => {
    show(saying("no_response_with_complete_coverage"));

    expect(screen.getByText("אין תגובה עדיין (היומן נקרא במלואו)")).toBeInTheDocument();
  });

  it("does not call an answer seen on a partial read the first one", () => {
    show(saying("earliest_observed_only"));

    expect(screen.getByText(/ייתכן שקדמה לה אחרת/)).toBeInTheDocument();
  });

  it("says it is not known when the journal was not read", () => {
    show(saying("unknown_history"));

    expect(screen.getByText(/לא נקראה במלואה/)).toBeInTheDocument();
    expect(screen.queryByText(/אין תגובה עדיין/)).not.toBeInTheDocument();
  });

  it("refuses a statement it does not know", () => {
    expect(() => saying("mystery")).toThrow();
  });
});

describe("the names of the person's fields", () => {
  const CALLER_NAMES = {
    contact_name: "caller_id.name",
    contact_phone: "caller_id.mobile_phone",
  };

  it("are said, beside the caller and beside the phone, when the field names are asked for", async () => {
    show(detail([contact()], [], { names: CALLER_NAMES }));

    // Nothing until they are asked for.
    expect(document.querySelector(".coord-tech")).toBeNull();

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    const section = person();
    const caller = within(section).getByText("פונה").closest("dt") as HTMLElement;
    expect(within(caller).getByText("caller_id.name")).toHaveClass("coord-tech");
    const phone = within(section).getByText("טלפון").closest("dt") as HTMLElement;
    expect(within(phone).getByText("caller_id.mobile_phone")).toHaveClass("coord-tech");
    // Blue: they are ServiceNow's fields, not CloudVision's own.
    expect(within(section).getByText("caller_id.name")).not.toHaveClass("coord-tech--own");
  });

  it("are the requester's for a request: the dot-walked path of the requested-for user", async () => {
    show(
      detail([contact({ role: "requester" })], [], {
        kind: "request",
        names: {
          contact_name: "u_requested_for.name",
          contact_phone: "u_requested_for.mobile_phone",
        },
      }),
    );

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    const section = person();
    expect(within(section).getByText("u_requested_for.name")).toBeInTheDocument();
    expect(within(section).getByText("u_requested_for.mobile_phone")).toBeInTheDocument();
  });

  it("say nothing when the registry has no path for the person, rather than a made-up one", async () => {
    show(detail([contact()], [], { names: {} }));

    await userEvent.click(screen.getByRole("checkbox", { name: /field_name/ }));

    const caller = within(person()).getByText("פונה").closest("dt") as HTMLElement;
    expect(caller.querySelector(".coord-tech")).toBeNull();
  });
});
