import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeManagement, SECTION_TITLE } from "@/features/knowledge/KnowledgeManagement";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The knowledge-management section.
 *
 * Most of these are ordinary CRUD assertions. The ones that matter more are
 * about the boundary: a service is chosen from the catalogue and never typed,
 * ServiceNow's fields are rendered as text rather than as inputs somebody
 * could be given permission to edit, and the reference library carries no edit
 * control at all.
 *
 * Read-only is asserted by the absence of a control rather than by a disabled
 * one. A disabled input still looks like a field a permission could unlock,
 * and there is no permission that would make the catalogue writable.
 */

const PG = "p".repeat(32);
const REDIS = "r".repeat(32);

function customer(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    customer_key: "acme",
    name: "Acme",
    description: null,
    active: true,
    system_count: 1,
    ...overrides,
  };
}

function system(overrides: Record<string, unknown> = {}) {
  return {
    id: 10,
    customer_id: 1,
    customer_name: "Acme",
    name: "Billing",
    description: null,
    owner_contact: null,
    active: true,
    services: [
      {
        service_id: PG,
        service_name: "PostgreSQL",
        service_number: "BSN0001051",
        assignment_group: "Cloud Data",
        usage_note: "primary datastore",
      },
    ],
    ...overrides,
  };
}

function service(overrides: Record<string, unknown> = {}) {
  return {
    sys_id: PG,
    name: "PostgreSQL",
    number: "BSN0001051",
    short_description: "Managed relational database",
    operational_status: 1,
    operational_status_label: "Operational",
    assignment_group: "Cloud Data",
    sys_updated_on: "2026-09-09T12:00:00+00:00",
    source: "servicenow",
    editable: false,
    ...overrides,
  };
}

function document(overrides: Record<string, unknown> = {}) {
  return {
    id: 5,
    canonical_key: "postgresql/overview",
    version: 1,
    title: "PostgreSQL",
    topic: "cloud-platform",
    technology: "PostgreSQL",
    source_title: "CloudVision curated technical reference",
    source_reference: null,
    author: "CloudVision",
    organization: "CloudVision",
    license: "CC0-1.0",
    license_note: null,
    state: "current",
    prepared_at: "2026-09-09",
    imported_at: "2026-09-09T12:00:00+00:00",
    superseded_at: null,
    retired_at: null,
    knowledge_type: "general_knowledge",
    editable: false,
    ...overrides,
  };
}

/** Route each request to a body, so a test states only what it cares about. */
function stub(routes: Record<string, unknown>, onWrite?: (url: string, init?: RequestInit) => void) {
  vi.mocked(fetch).mockImplementation(async (input, init): Promise<Response> => {
    const url = String(input);
    if (init?.method && init.method !== "GET") {
      onWrite?.(url, init);
    }
    const ordered = Object.entries(routes).sort(([a], [b]) => b.length - a.length);
    for (const [fragment, body] of ordered) {
      if (url.includes(fragment)) {
        return jsonResponse(body);
      }
    }
    return jsonResponse({ detail: "not stubbed" }, 404);
  });
}

const EMPTY = {
  "/knowledge/customers": { customers: [], total: 0 },
  "/knowledge/systems": { systems: [] },
  "/knowledge/services": { services: [], total: 0 },
  "/knowledge/documents": { documents: [], total: 0 },
};

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function openTab(label: string) {
  await userEvent.click(screen.getByRole("tab", { name: label }));
}

describe("the section", () => {
  it("is titled and reachable", async () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);

    expect(screen.getByRole("heading", { name: SECTION_TITLE })).toBeInTheDocument();
  });

  it("offers the four areas as tabs", () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);

    const tabs = screen.getAllByRole("tab").map((tab) => tab.textContent);
    expect(tabs).toEqual(["לקוחות ופרויקטים", "מערכות", "שירותי ענן", "ידע כללי"]);
  });

  it("keeps only the active tab in the tab order", () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);

    const [first, second] = screen.getAllByRole("tab");
    expect(first).toHaveAttribute("tabindex", "0");
    expect(second).toHaveAttribute("tabindex", "-1");
  });

  it("moves between tabs with the arrow keys", async () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);

    screen.getAllByRole("tab")[0]?.focus();
    // RTL: ArrowLeft is forward.
    await userEvent.keyboard("{ArrowLeft}");

    expect(screen.getByRole("tab", { name: "מערכות" })).toHaveAttribute("aria-selected", "true");
  });

  it("says the catalogue is read-only before anything is opened", () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);

    expect(screen.getByText(/ServiceNow/)).toBeInTheDocument();
  });
});

describe("customers", () => {
  it("lists them with their system count", async () => {
    stub({ ...EMPTY, "/knowledge/customers": { customers: [customer()], total: 1 } });
    renderWithProviders(<KnowledgeManagement />);

    expect(await screen.findByText("Acme")).toBeInTheDocument();
    expect(screen.getByText("1 מערכות")).toBeInTheDocument();
  });

  it("shows an empty state rather than an empty list", async () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);

    expect(await screen.findByText("עדיין לא הוגדרו לקוחות.")).toBeInTheDocument();
  });

  it("reports a failed load", async () => {
    vi.mocked(fetch).mockRejectedValue(new Error("offline"));
    renderWithProviders(<KnowledgeManagement />);

    expect(await screen.findByText("לא הצלחתי לטעון את רשימת הלקוחות.")).toBeInTheDocument();
  });

  it("creates one through the form", async () => {
    const writes: string[] = [];
    stub({ ...EMPTY, "/knowledge/customers": { customers: [], total: 0 } }, (url) =>
      writes.push(url),
    );
    renderWithProviders(<KnowledgeManagement />);

    await userEvent.click(screen.getByRole("button", { name: "לקוח חדש" }));
    await userEvent.type(screen.getByLabelText("מזהה לקוח"), "acme");
    await userEvent.type(screen.getByLabelText("שם"), "Acme");
    await userEvent.click(screen.getByRole("button", { name: "שמירה" }));

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toContain("/knowledge/customers");
  });

  it("shows the server's conflict message rather than a generic one", async () => {
    vi.mocked(fetch).mockImplementation(async (_input, init): Promise<Response> => {
      if (init?.method === "POST") {
        return jsonResponse({ detail: "a customer with key 'acme' already exists" }, 409);
      }
      return jsonResponse({ customers: [], total: 0 });
    });
    renderWithProviders(<KnowledgeManagement />);

    await userEvent.click(screen.getByRole("button", { name: "לקוח חדש" }));
    await userEvent.type(screen.getByLabelText("מזהה לקוח"), "acme");
    await userEvent.type(screen.getByLabelText("שם"), "Acme");
    await userEvent.click(screen.getByRole("button", { name: "שמירה" }));

    expect(
      await screen.findByText("a customer with key 'acme' already exists"),
    ).toBeInTheDocument();
  });

  it("asks twice before deleting", async () => {
    const writes: string[] = [];
    stub({ ...EMPTY, "/knowledge/customers": { customers: [customer()], total: 1 } }, (url) =>
      writes.push(url),
    );
    renderWithProviders(<KnowledgeManagement />);

    await userEvent.click(await screen.findByRole("button", { name: "מחיקה" }));

    expect(writes).toHaveLength(0);
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("says what else the deletion takes", async () => {
    stub({ ...EMPTY, "/knowledge/customers": { customers: [customer()], total: 1 } });
    renderWithProviders(<KnowledgeManagement />);

    await userEvent.click(await screen.findByRole("button", { name: "מחיקה" }));

    expect(screen.getByText("1 מערכות של הלקוח יימחקו גם הן.")).toBeInTheDocument();
  });

  it("deletes only after the confirmation", async () => {
    const writes: string[] = [];
    stub({ ...EMPTY, "/knowledge/customers": { customers: [customer()], total: 1 } }, (url) =>
      writes.push(url),
    );
    renderWithProviders(<KnowledgeManagement />);

    await userEvent.click(await screen.findByRole("button", { name: "מחיקה" }));
    const dialog = screen.getByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "מחיקה" }));

    await waitFor(() => expect(writes).toHaveLength(1));
  });

  it("lets the confirmation be abandoned", async () => {
    const writes: string[] = [];
    stub({ ...EMPTY, "/knowledge/customers": { customers: [customer()], total: 1 } }, (url) =>
      writes.push(url),
    );
    renderWithProviders(<KnowledgeManagement />);

    await userEvent.click(await screen.findByRole("button", { name: "מחיקה" }));
    await userEvent.click(screen.getByRole("button", { name: "ביטול" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(writes).toHaveLength(0);
  });
});

describe("systems", () => {
  it("shows the services a system uses", async () => {
    stub({ ...EMPTY, "/knowledge/systems": { systems: [system()] } });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("מערכות");

    expect(await screen.findByText("Billing")).toBeInTheDocument();
    expect(screen.getByText("PostgreSQL")).toBeInTheDocument();
    expect(screen.getByText("primary datastore")).toBeInTheDocument();
  });

  it("says plainly when a system uses none", async () => {
    stub({ ...EMPTY, "/knowledge/systems": { systems: [system({ services: [] })] } });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("מערכות");

    expect(await screen.findByText("המערכת לא משויכת לשירותי ענן.")).toBeInTheDocument();
  });

  it("adds a service by choosing it from the catalogue", async () => {
    const writes: { url: string; body: unknown }[] = [];
    stub(
      {
        ...EMPTY,
        "/knowledge/systems": { systems: [system({ services: [] })] },
        "/knowledge/services": { services: [service()], total: 1 },
      },
      (url, init) => writes.push({ url, body: JSON.parse(String(init?.body)) }),
    );
    renderWithProviders(<KnowledgeManagement />);
    await openTab("מערכות");

    await userEvent.click(await screen.findByRole("button", { name: "שירותים" }));
    await userEvent.click(await screen.findByRole("button", { name: /PostgreSQL/ }));

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]?.body).toEqual({ service_id: PG });
  });

  it("offers no way to type a service name", async () => {
    /** A service typed into a box is not a service. */
    stub({
      ...EMPTY,
      "/knowledge/systems": { systems: [system({ services: [] })] },
      "/knowledge/services": { services: [service()], total: 1 },
    });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("מערכות");
    await userEvent.click(await screen.findByRole("button", { name: "שירותים" }));

    expect(screen.queryByRole("button", { name: /שירות חדש/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("הוספת שירות")).toHaveAttribute("type", "search");
  });

  it("will not offer a service the system already uses", async () => {
    stub({
      ...EMPTY,
      "/knowledge/systems": { systems: [system()] },
      "/knowledge/services": { services: [service()], total: 1 },
    });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("מערכות");
    await userEvent.click(await screen.findByRole("button", { name: "שירותים" }));

    // "PostgreSQL" is also in the chip's remove label, so pick the option.
    const option = (await screen.findAllByRole("button", { name: /PostgreSQL/ })).find((button) =>
      button.classList.contains("service-selector__option"),
    );
    expect(option).toBeDisabled();
  });

  it("removes a service link", async () => {
    const writes: string[] = [];
    stub({ ...EMPTY, "/knowledge/systems": { systems: [system()] } }, (url) => writes.push(url));
    renderWithProviders(<KnowledgeManagement />);
    await openTab("מערכות");

    await userEvent.click(
      await screen.findByRole("button", { name: "הסרת PostgreSQL מBilling" }),
    );

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toContain(`/knowledge/systems/10/services/${PG}`);
  });
});

describe("cloud services", () => {
  const detail = {
    service: service(),
    knowledge: null,
    consumers: [
      {
        system_id: 10,
        system_name: "Billing",
        customer_id: 1,
        customer_name: "Acme",
        usage_note: null,
      },
    ],
    requires: [],
    required_by: [],
  };

  async function openService() {
    renderWithProviders(<KnowledgeManagement />);
    await openTab("שירותי ענן");
    const rows = await screen.findAllByRole("button", { name: /PostgreSQL/ });
    const row = rows.find((button) => button.classList.contains("knowledge-list__main"));
    await userEvent.click(row as HTMLElement);
  }

  it("shows the source facts under a ServiceNow heading", async () => {
    stub({
      ...EMPTY,
      "/knowledge/services": { services: [service()], total: 1 },
      [`/knowledge/services/${PG}`]: detail,
    });
    await openService();

    expect(await screen.findByRole("heading", { name: /מקור: ServiceNow/ })).toBeInTheDocument();
  });

  it("renders the source facts as text, not as fields", async () => {
    /**
     * A disabled input reads as something a permission could unlock. There is
     * no permission that would make the catalogue writable.
     */
    stub({
      ...EMPTY,
      "/knowledge/services": { services: [service()], total: 1 },
      [`/knowledge/services/${PG}`]: detail,
    });
    await openService();
    const source = await screen.findByRole("heading", { name: /מקור: ServiceNow/ });
    const panel = source.closest("section") as HTMLElement;

    expect(within(panel).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(panel).getByText("Managed relational database")).toBeInTheDocument();
    expect(within(panel).getByText("Cloud Data")).toBeInTheDocument();
  });

  it("says the source data cannot be edited", async () => {
    stub({
      ...EMPTY,
      "/knowledge/services": { services: [service()], total: 1 },
      [`/knowledge/services/${PG}`]: detail,
    });
    await openService();

    expect(
      await screen.findByText("נתוני מקור — מתעדכנים מ-ServiceNow ואינם ניתנים לעריכה."),
    ).toBeInTheDocument();
  });

  it("lists the systems that consume it", async () => {
    stub({
      ...EMPTY,
      "/knowledge/services": { services: [service()], total: 1 },
      [`/knowledge/services/${PG}`]: detail,
    });
    await openService();

    expect(await screen.findByText("Billing")).toBeInTheDocument();
  });

  it("shows the two dependency directions separately", async () => {
    stub({
      ...EMPTY,
      "/knowledge/services": { services: [service()], total: 1 },
      [`/knowledge/services/${PG}`]: {
        ...detail,
        requires: [{ service_id: REDIS, service_name: "Redis", description: null }],
        required_by: [{ service_id: "s".repeat(32), service_name: "SSO", description: null }],
      },
    });
    await openService();

    expect(await screen.findByRole("heading", { name: "השירותים שהוא תלוי בהם" })).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "שירותים שתלויים בשירות הזה" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Redis")).toBeInTheDocument();
    expect(screen.getByText("SSO")).toBeInTheDocument();
  });

  it("will not offer the service itself as its own dependency", async () => {
    stub({
      ...EMPTY,
      "/knowledge/services": {
        services: [service(), service({ sys_id: REDIS, name: "Redis" })],
        total: 2,
      },
      [`/knowledge/services/${PG}`]: detail,
    });
    await openService();

    await userEvent.click(await screen.findByRole("button", { name: "הוספת תלות" }));
    const options = await screen.findAllByRole("button", { name: /PostgreSQL/ });

    // The list row that opened the detail is enabled; the selector option for
    // the same service is not.
    expect(options.some((option) => option.hasAttribute("disabled"))).toBe(true);
  });

  it("offers the knowledge fields separately, not as one box", async () => {
    stub({
      ...EMPTY,
      "/knowledge/services": { services: [service()], total: 1 },
      [`/knowledge/services/${PG}`]: detail,
    });
    await openService();

    for (const label of [
      "מטרת השירות",
      "איך זה עובד אצלנו",
      "שימוש הלקוחות",
      "תרחישים נפוצים",
      "הערות תפעול",
      "ארכיטקטורה",
      "תמיכה",
      "מקור הידע",
    ]) {
      expect(await screen.findByLabelText(label)).toBeInTheDocument();
    }
  });

  it("saves the knowledge profile without touching the service", async () => {
    const writes: { url: string; method?: string }[] = [];
    stub(
      {
        ...EMPTY,
        "/knowledge/services": { services: [service()], total: 1 },
        [`/knowledge/services/${PG}`]: detail,
      },
      (url, init) => writes.push({ url, method: init?.method }),
    );
    await openService();

    await userEvent.type(await screen.findByLabelText("מטרת השירות"), "Datastore");
    await userEvent.click(screen.getByRole("button", { name: "שמירת ידע" }));

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]?.url).toContain(`/knowledge/services/${PG}/knowledge`);
    expect(writes[0]?.method).toBe("PUT");
  });
});

describe("the reference library", () => {
  it("marks every document as general knowledge", async () => {
    stub({ ...EMPTY, "/knowledge/documents": { documents: [document()], total: 1 } });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("ידע כללי");

    expect(await screen.findByText("ידע כללי", { selector: ".knowledge-badge" })).toBeInTheDocument();
  });

  it("says the material does not describe this deployment", async () => {
    stub({ ...EMPTY, "/knowledge/documents": { documents: [document()], total: 1 } });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("ידע כללי");

    expect(await screen.findByText(/ולא את הענן של הארגון/)).toBeInTheDocument();
  });

  it("shows the provenance and licence", async () => {
    stub({ ...EMPTY, "/knowledge/documents": { documents: [document()], total: 1 } });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("ידע כללי");

    expect(await screen.findByText("CC0-1.0")).toBeInTheDocument();
    expect(screen.getByText("CloudVision curated technical reference")).toBeInTheDocument();
  });

  it("distinguishes a superseded version from a current one", async () => {
    stub({
      ...EMPTY,
      "/knowledge/documents": {
        documents: [document(), document({ id: 6, title: "Redis", state: "superseded" })],
        total: 2,
      },
    });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("ידע כללי");

    expect(await screen.findByText("נוכחי")).toBeInTheDocument();
    expect(screen.getByText("הוחלף")).toBeInTheDocument();
  });

  it("has no edit control anywhere", async () => {
    /**
     * An editor here would let somebody correct a reference page to match how
     * this company runs the technology, while the row went on claiming to be
     * general. New material arrives by importing a pack.
     */
    stub({ ...EMPTY, "/knowledge/documents": { documents: [document()], total: 1 } });
    renderWithProviders(<KnowledgeManagement />);
    await openTab("ידע כללי");
    await screen.findByText("CC0-1.0");

    for (const label of ["עריכה", "מחיקה", "מסמך חדש", "שמירה"]) {
      expect(screen.queryByRole("button", { name: label })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("shows an empty state when nothing has been imported", async () => {
    stub(EMPTY);
    renderWithProviders(<KnowledgeManagement />);
    await openTab("ידע כללי");

    expect(await screen.findByText("עדיין לא יובאו חבילות ידע.")).toBeInTheDocument();
  });
});
