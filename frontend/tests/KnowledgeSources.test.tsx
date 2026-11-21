import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeSourcesButton, POPUP_TITLE } from "@/features/ai/KnowledgeSources";
import { NAV_ROUTES } from "@/navigation/routes";
import type {
  KnowledgeSources,
  WhatsAppImportResult,
  WhatsAppValidationResult,
} from "@/types/sessions";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The knowledge-source popup.
 *
 * Its whole job is to be believed, so these tests are mostly about the states
 * that are *not* reassuring: an export nobody imported, a ServiceNow nobody
 * configured, and a DCI dashboard CloudVision does not ingest. Each of those
 * has a truthful rendering here, and none of them renders as `פעיל`.
 */

function status(overrides: Partial<KnowledgeSources> = {}): KnowledgeSources {
  return {
    generated_at: "2026-09-08T15:30:00+00:00",
    whatsapp: {
      status: "ready",
      export_contains_through: "2026-09-08T14:46:00+00:00",
      imported_at: "2026-09-08T15:30:00+00:00",
    },
    servicenow: { status: "ready", last_successful_sync_at: "2026-09-08T15:00:00+00:00" },
    grafana_dci: { status: "not_connected", last_successful_sync_at: null },
    ...overrides,
  };
}

function uploadResult(overrides: Partial<WhatsAppImportResult> = {}): WhatsAppImportResult {
  return {
    accepted: true,
    file_bytes: 2048,
    messages_in_file: 5,
    messages_new: 2,
    messages_skipped: 3,
    already_imported: false,
    ingest_batch_id: 11,
    source_import_id: 7,
    projected: true,
    stage: "promoted",
    canonical_replaced: true,
    ...overrides,
  };
}

function validationResult(
  overrides: Partial<WhatsAppValidationResult> = {},
): WhatsAppValidationResult {
  return {
    token: "abc123",
    valid: true,
    file_bytes: 2048,
    messages_in_file: 5,
    messages_new: 2,
    already_imported: false,
    semantics_drift: false,
    semantics_changed_fields: [],
    ...overrides,
  };
}

const POSTGRES: NonNullable<KnowledgeSources["postgres"]> = {
  status: "ready",
  database: "cloudvision",
  server_version: "16.4",
  size_bytes: 10 * 1024 * 1024,
  tables: 74,
  rows_estimate: 8_169,
};

function stub(body: KnowledgeSources | Error) {
  vi.mocked(fetch).mockImplementation(async (): Promise<Response> => {
    if (body instanceof Error) {
      throw body;
    }
    return jsonResponse(body);
  });
}

async function open() {
  await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));
  return screen.findByRole("dialog", { name: POPUP_TITLE });
}

/**
 * The card for one source, once it exists.
 *
 * `findByText`, not `getByText`: the dialog opens immediately and its rows
 * appear only when `/api/knowledge/sources` answers. Reading a row the instant
 * the dialog appears asks for something that is still loading.
 */
async function cardFor(dialog: HTMLElement, name: string): Promise<HTMLElement> {
  const label = await within(dialog).findByText(name);
  return label.closest("li") as HTMLElement;
}

/** A response the test resolves by hand, to hold the panel in its loading state. */
function deferred(): { resolve: (body: KnowledgeSources) => void } {
  let release: (body: KnowledgeSources) => void = () => {};
  const pending = new Promise<KnowledgeSources>((settle) => {
    release = settle;
  });
  vi.mocked(fetch).mockImplementation(async (): Promise<Response> => {
    return jsonResponse(await pending);
  });
  return { resolve: (body) => release(body) };
}

describe("knowledge sources", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("the popup", () => {
    it("is closed until the icon is used", () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("asks for nothing until it is opened", () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      expect(vi.mocked(fetch)).not.toHaveBeenCalled();
    });

    it("is titled exactly מקורות הידע של CloudVision", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();

      // The popup has headings under its own title (the place the information is kept), so it is
      // the title - the first level - that is asked for.
      expect(within(dialog).getByRole("heading", { level: 2 })).toHaveTextContent(
        "מקורות הידע של CloudVision",
      );
    });

    it("shows exactly the three source categories", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();

      const names = within(dialog)
        .getAllByRole("listitem")
        .map((item) => item.querySelector(".knowledge__name")?.textContent);
      expect(names).toEqual(["WhatsApp", "ServiceNow", "Grafana DCI Dashboard"]);
    });

    it("puts the place the information is kept under its own heading, after the sources", async () => {
      stub(status({ postgres: POSTGRES }));
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      const heading = await within(dialog).findByRole("heading", {
        name: "שמירת המידע של CloudVision",
      });

      const lists = Array.from(dialog.querySelectorAll("ul.knowledge__cards"));
      const namesIn = (list: Element | undefined) =>
        Array.from(list?.querySelectorAll(".knowledge__name") ?? []).map(
          (item) => item.textContent,
        );
      expect(lists).toHaveLength(2);
      // The three sources are still exactly three; the database is not a fourth source.
      expect(namesIn(lists[0])).toEqual(["WhatsApp", "ServiceNow", "Grafana DCI Dashboard"]);
      expect(namesIn(lists[1])).toEqual(["Postgres DB"]);
      expect(heading.tagName).toBe("H3");
      expect(lists[1]).toHaveAttribute("aria-labelledby", heading.id);
      // Below the sources, not above them.
      expect(lists[0]?.compareDocumentPosition(heading) === Node.DOCUMENT_POSITION_FOLLOWING).toBe(
        true,
      );
    });

    it("shows no such section from a backend that does not report its database", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      await within(dialog).findByText("WhatsApp");

      expect(
        within(dialog).queryByRole("heading", { name: "שמירת המידע של CloudVision" }),
      ).toBeNull();
      expect(within(dialog).queryByText("Postgres DB")).toBeNull();
    });

    it("says so when the status cannot be loaded", async () => {
      stub(new Error("network"));
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();

      expect(within(dialog).getByText(/לא ניתן לטעון את מצב המקורות/)).toBeInTheDocument();
    });
  });

  describe("WhatsApp", () => {
    it("shows both dates when an export has been imported", async () => {
      /*
       * Two dates, because they answer different questions: how current the
       * data is, and when CloudVision read it.
       */
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "WhatsApp");

      expect(within(card).getByText(/מעודכן עד:/)).toBeInTheDocument();
      expect(within(card).getByText(/יובא:/)).toBeInTheDocument();
      expect(within(card).getByText("פעיל")).toBeInTheDocument();
    });

    it("says nothing has been imported rather than showing a date", async () => {
      stub(
        status({
          whatsapp: { status: "empty", export_contains_through: null, imported_at: null },
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "WhatsApp");

      expect(within(card).getByText("לא יובא קובץ ייצוא")).toBeInTheDocument();
      expect(within(card).getByText("לא יובא עדיין")).toBeInTheDocument();
      expect(within(card).queryByText("פעיל")).not.toBeInTheDocument();
      expect(within(card).queryByText(/מעודכן עד:/)).not.toBeInTheDocument();
    });

    it("does not invent a reach for an export whose contents are unknown", async () => {
      stub(
        status({
          whatsapp: {
            status: "ready",
            export_contains_through: null,
            imported_at: "2026-09-08T15:30:00+00:00",
          },
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "WhatsApp");

      expect(within(card).getByText(/היקף ההודעות בייצוא אינו ידוע/)).toBeInTheDocument();
    });
  });

  describe("ServiceNow", () => {
    it("shows the last successful synchronisation", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "ServiceNow");

      expect(within(card).getByText(/סונכרן לאחרונה:/)).toBeInTheDocument();
      expect(within(card).getByText("פעיל")).toBeInTheDocument();
    });

    it("says when nothing has synchronised yet", async () => {
      stub(status({ servicenow: { status: "empty", last_successful_sync_at: null } }));
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "ServiceNow");

      expect(within(card).getByText("טרם בוצע סנכרון מוצלח")).toBeInTheDocument();
    });

    it("distinguishes an unconfigured connection from a stale one", async () => {
      stub(status({ servicenow: { status: "not_configured", last_successful_sync_at: null } }));
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "ServiceNow");

      expect(within(card).getByText("לא הוגדר חיבור")).toBeInTheDocument();
      expect(within(card).getByText("לא מוגדר")).toBeInTheDocument();
    });
  });

  describe("Grafana DCI", () => {
    it("says לא מחובר, because nothing was ever read from it", async () => {
      /*
       * A green card here is the one kind of error a reader cannot detect from
       * the screen: they would trust a number that was never loaded.
       */
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");

      expect(within(card).getByText("לא מחובר")).toBeInTheDocument();
      expect(within(card).getByText("לא הוגדר חיבור")).toBeInTheDocument();
    });

    it("says there is an address and a token, and that the dashboard was not read yet", async () => {
      // Not "not set up": the category of the window beside it can already show what Grafana
      // answers, and the card must not send the reader to configure what is configured.
      stub(
        status({
          grafana_dci: { status: "not_connected", last_successful_sync_at: null, configured: true },
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");

      expect(within(card).getByText("הכתובת והטוקן מוגדרים")).toBeInTheDocument();
      expect(within(card).getByText("עוד לא נקרא לוח ה-DCI")).toBeInTheDocument();
      expect(within(card).queryByText("פעיל")).not.toBeInTheDocument();
      expect(within(card).queryByText("לא הוגדר חיבור")).not.toBeInTheDocument();
    });

    it("has the same two marks as ServiceNow: the link to the source, and the one that opens its window", async () => {
      vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
        return String(input).includes("/ui-config")
          ? jsonResponse({
              timezone: "Asia/Jerusalem",
              grafana_dashboard_url: "https://org.grafana.net/d/han62lx",
            })
          : jsonResponse(status());
      });
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");

      await within(card).findByRole("link", { name: "פתיחת לוח ה-DCI ב-Grafana בלשונית חדשה" });
      const marks = Array.from(card.querySelectorAll(".knowledge__name .knowledge__link"));
      expect(marks).toHaveLength(2);
      expect(marks.map((mark) => mark.tagName)).toEqual(["A", "BUTTON"]);
      for (const mark of marks) {
        expect(mark.querySelector(".knowledge__link-icon")).not.toBeNull();
      }
      expect(marks[1]).toHaveAccessibleName("בקשות ל־Grafana והתשובות שלהן");
    });

    it("never claims it is active", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");

      expect(within(card).queryByText("פעיל")).not.toBeInTheDocument();
      expect(within(card).queryByText(/מחובר ומסונכרן/)).not.toBeInTheDocument();
      expect(within(card).queryByText(/סונכרן לאחרונה:/)).not.toBeInTheDocument();
    });

    it("would report a real ingestion if one existed", async () => {
      /*
       * The card is driven by data, not by a constant. This is the state it
       * reaches on its own the day something ingests DCI.
       */
      stub(
        status({
          grafana_dci: {
            status: "ready",
            last_successful_sync_at: "2026-09-08T12:00:00+00:00",
          },
        }),
      );
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");

      expect(within(card).getByText("פעיל")).toBeInTheDocument();
      expect(within(card).getByText(/סונכרן לאחרונה:/)).toBeInTheDocument();
    });
  });

  describe("the links to the sources themselves", () => {
    /**
     * A mark beside the name that opens the source in a new tab: the ServiceNow
     * instance, and the DCI dashboard in Grafana. They are links the person
     * clicks - the application never requests either address - and they appear
     * only where there is somewhere to go. A link to nowhere looks like it should
     * work, which is worse than no link.
     */
    function stubWithConfig(config: Record<string, unknown>) {
      vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
        return String(input).includes("/ui-config") ? jsonResponse(config) : jsonResponse(status());
      });
    }

    const CONFIG = {
      timezone: "Asia/Jerusalem",
      servicenow_base_url: "https://example.service-now.com",
      grafana_dashboard_url: "https://org.grafana.net/d/han62lx",
    };

    it("opens ServiceNow from its card, in a new tab, without a handle back", async () => {
      stubWithConfig(CONFIG);
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "ServiceNow");
      const link = await within(card).findByRole("link", {
        name: "פתיחת ServiceNow בלשונית חדשה",
      });

      expect(link).toHaveAttribute("href", "https://example.service-now.com");
      expect(link).toHaveAttribute("target", "_blank");
      expect(link.getAttribute("rel")).toContain("noopener");
      expect(link.getAttribute("rel")).toContain("noreferrer");
    });

    it("opens the DCI dashboard in Grafana from its card", async () => {
      stubWithConfig(CONFIG);
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");
      const link = await within(card).findByRole("link", {
        name: "פתיחת לוח ה-DCI ב-Grafana בלשונית חדשה",
      });

      expect(link).toHaveAttribute("href", "https://org.grafana.net/d/han62lx");
      expect(link).toHaveAttribute("target", "_blank");
    });

    it("gives WhatsApp no link: an export has no web address", async () => {
      stubWithConfig(CONFIG);
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "WhatsApp");

      expect(within(card).queryByRole("link")).toBeNull();
    });

    it("draws no mark where the instance is not configured", async () => {
      stubWithConfig({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      const servicenow = await cardFor(dialog, "ServiceNow");
      const grafana = await cardFor(dialog, "Grafana DCI Dashboard");

      expect(within(servicenow).queryByRole("link")).toBeNull();
      expect(within(grafana).queryByRole("link")).toBeNull();
    });

    it("refuses an address that is not http or https", async () => {
      // The value ends up in an href the person clicks, and `javascript:` there
      // would be navigation this application did not intend.
      stubWithConfig({
        timezone: "Asia/Jerusalem",
        servicenow_base_url: "javascript:alert(1)",
        grafana_dashboard_url: "ftp://org.grafana.net/d/x",
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await cardFor(dialog, "ServiceNow");

      expect(within(dialog).queryByRole("link")).toBeNull();
    });

    it("names no link in the accessible text of the source itself", async () => {
      stubWithConfig(CONFIG);
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "ServiceNow");
      await within(card).findByRole("link");

      // The mark is an icon with a label of its own; the card's text is unchanged.
      expect(within(card).getByText("ServiceNow")).toBeInTheDocument();
      expect(within(card).getByText("פעיל")).toBeInTheDocument();
    });
  });

  describe("the source logos", () => {
    /**
     * Each source's own brand mark, from a bundled local file.
     *
     * The letters that were here before - `W`, `now`, `G` - identified
     * nothing, and the generic database glyph identified the wrong thing: it
     * is CloudVision's icon for "a source", not the source's.
     */
    it("gives every source a logo of its own", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      const logos = Array.from(dialog.querySelectorAll("img.knowledge__logo"));
      const sources = logos.map((node) => node.getAttribute("src"));

      expect(sources).toHaveLength(3);
      expect(new Set(sources).size).toBe(3);
    });

    it("gives the database a mark of its own too, drawn here and not a brand's", async () => {
      stub(status({ postgres: POSTGRES }));
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      const card = await cardFor(dialog, "Postgres DB");
      const logo = card.querySelector("img.knowledge__logo") as HTMLImageElement;
      const all = Array.from(dialog.querySelectorAll("img.knowledge__logo")).map((node) =>
        node.getAttribute("src"),
      );

      expect(all).toHaveLength(4);
      expect(new Set(all).size).toBe(4);
      expect(logo.getAttribute("src")).toMatch(/postgres/i);
      expect(logo).toHaveAttribute("alt", "");
      expect(logo).toHaveAttribute("aria-hidden", "true");
    });

    it("serves them from the bundle rather than from a brand's servers", async () => {
      // A hotlinked logo is a request to a third party on every page view and
      // a blank card the moment they change a path.
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      for (const logo of dialog.querySelectorAll("img.knowledge__logo")) {
        const src = logo.getAttribute("src") ?? "";
        expect(src).not.toMatch(/^https?:/);
        expect(src).toMatch(/whatsapp|servicenow|grafana|postgres/i);
      }
    });

    it("keeps the source name beside the logo", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      for (const name of ["WhatsApp", "ServiceNow", "Grafana DCI Dashboard"]) {
        expect(await within(dialog).findByText(name)).toBeInTheDocument();
      }
    });

    it("does not let a logo speak for the connection", async () => {
      // Grafana has a logo and is not connected. The two are separate
      // elements precisely so one cannot imply the other.
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      const grafana = await cardFor(dialog, "Grafana DCI Dashboard");
      expect(grafana.querySelector("img.knowledge__logo")).not.toBeNull();
      expect(within(grafana).getByText("לא מחובר")).toBeInTheDocument();
    });

    it("leaves the logo out of the accessible name", async () => {
      // The card already says which source it is; a screen reader announcing
      // "WhatsApp logo, WhatsApp" says it twice.
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      const whatsapp = await cardFor(dialog, "WhatsApp");
      const logo = whatsapp.querySelector("img.knowledge__logo");
      expect(logo).toHaveAttribute("alt", "");
      expect(logo).toHaveAttribute("aria-hidden", "true");
      // And therefore absent from the accessibility tree entirely, which is
      // the point: the card already names the source in text beside it.
      expect(within(whatsapp).queryAllByRole("img")).toHaveLength(0);
    });
  });

  describe("keyboard and labels", () => {
    it("has a named trigger rather than a bare icon", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      expect(screen.getByRole("button", { name: POPUP_TITLE })).toHaveAttribute(
        "aria-expanded",
        "false",
      );
    });

    it("closes on Escape and returns focus to the trigger", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);
      await open();

      await userEvent.keyboard("{Escape}");

      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(screen.getByRole("button", { name: POPUP_TITLE })).toHaveFocus();
    });

    it("opens from the keyboard", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      await userEvent.tab();
      expect(screen.getByRole("button", { name: POPUP_TITLE })).toHaveFocus();
      await userEvent.keyboard("{Enter}");

      expect(await screen.findByRole("dialog", { name: POPUP_TITLE })).toBeInTheDocument();
    });
  });
});

describe("the AI navigation label", () => {
  it("is exactly AI", () => {
    /*
     * `AI / בית` made a nav item look like a breadcrumb - a trail to a `בית`
     * that has never existed as a destination.
     */
    const ai = NAV_ROUTES.find((route) => route.path === "/ai");

    expect(ai?.label).toBe("AI");
    expect(ai?.label).not.toContain("בית");
    expect(ai?.label).not.toContain("/");
  });
});

/**
 * The button and the direction its panel opens.
 *
 * The panel is anchored, not positioned: it sits at the trailing edge of a
 * trigger that is itself the last thing in an RTL header, so anchoring the
 * wrong edge sent it off the left of the viewport and cut the source rows off.
 * Geometry cannot be measured in jsdom, so what is asserted here is the
 * anchoring contract; the rendered check is a browser one.
 */
describe("the knowledge-sources trigger", () => {
  // Its own answer: these tests used to rely on the stub the block before them left behind, and
  // failed when run on their own.
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
    stub(status());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("is marked with a drawn database, not a platform emoji", async () => {
    renderWithProviders(<KnowledgeSourcesButton />);

    const trigger = screen.getByRole("button", { name: POPUP_TITLE });

    expect(trigger.querySelector("svg.knowledge__mark-icon")).not.toBeNull();
    // The glyph it replaced renders as a filing cabinet on Windows and in the
    // platform's own colours everywhere.
    expect(trigger.textContent).not.toContain("\u{1F5C4}");
  });

  it("keeps its accessible name and its expanded state", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KnowledgeSourcesButton />);

    const trigger = screen.getByRole("button", { name: POPUP_TITLE });
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByRole("dialog", { name: POPUP_TITLE })).toBeInTheDocument();
  });

  it("anchors the panel so it opens away from the edge the trigger sits on", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KnowledgeSourcesButton />);

    await user.click(screen.getByRole("button", { name: POPUP_TITLE }));
    const panel = await screen.findByRole("dialog", { name: POPUP_TITLE });

    // The class carries the anchoring; the stylesheet pins the trailing edge
    // and caps the width against the viewport, so the panel can reach neither
    // side of the screen.
    expect(panel).toHaveClass("knowledge__panel");
    expect(panel.parentElement).toHaveClass("knowledge");
  });

  it("still lists every source once it is open", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KnowledgeSourcesButton />);

    await user.click(screen.getByRole("button", { name: POPUP_TITLE }));
    const dialog = await screen.findByRole("dialog", { name: POPUP_TITLE });

    // No row may be cut off, and the honest statuses stay honest. Awaited,
    // because the dialog is drawn on click and its rows arrive with the
    // response - reading them synchronously here is the race this file was
    // corrected for, and this block had it too.
    for (const source of ["WhatsApp", "ServiceNow", "Grafana DCI Dashboard"]) {
      expect(await within(dialog).findByText(source)).toBeInTheDocument();
    }
  });
});

/**
 * What the panel shows while it is still asking.
 *
 * Asserted explicitly rather than assumed away: the loading state is a real
 * state a reader sees, and the tests above only prove the loaded one.
 */
describe("the knowledge-source panel while it loads", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("says it is loading before the answer arrives", async () => {
    const pending = deferred();
    renderWithProviders(<KnowledgeSourcesButton />);

    const dialog = await open();

    expect(within(dialog).getByText("טוען…")).toBeInTheDocument();
    // And no source has been described yet, truthfully or otherwise.
    expect(within(dialog).queryByText("WhatsApp")).toBeNull();

    pending.resolve(status());
    expect(await within(dialog).findByText("WhatsApp")).toBeInTheDocument();
  });

  it("replaces the loading note with the real statuses", async () => {
    const pending = deferred();
    renderWithProviders(<KnowledgeSourcesButton />);
    const dialog = await open();

    pending.resolve(status());

    const grafana = await cardFor(dialog, "Grafana DCI Dashboard");
    expect(within(grafana).getByText("לא מחובר")).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).queryByText("טוען…")).toBeNull());
  });

  describe("replacing the WhatsApp export", () => {
    /**
     * Serve the freshness query, the validation and the confirmation separately.
     *
     * The two upload steps are different paths, so one stub serves all three and
     * the tests can assert on which of them was actually called - which is the
     * point of most of what follows: **choosing a file must not import it.**
     */
    function stubTwoStep(
      validate: { status: number; body: unknown },
      confirm: { status: number; body: unknown } = { status: 200, body: uploadResult() },
    ) {
      const validated: RequestInit[] = [];
      const confirmed: string[] = [];
      vi.mocked(fetch).mockImplementation(
        async (_input: unknown, init?: RequestInit): Promise<Response> => {
          const url = String(_input);
          if (url.includes("/knowledge/whatsapp/validate")) {
            validated.push(init ?? {});
            return jsonResponse(validate.body, validate.status);
          }
          if (url.includes("/knowledge/whatsapp/import")) {
            confirmed.push(url);
            return jsonResponse(confirm.body, confirm.status);
          }
          return jsonResponse(status());
        },
      );
      return { validated, confirmed };
    }

    function chatFile(text = "13/08/2026, 09:00 - Alice: hello\n") {
      return new File([text], "_chat.txt", { type: "text/plain" });
    }

    async function picker(dialog: HTMLElement) {
      const whatsapp = await cardFor(dialog, "WhatsApp");
      // The label is what a person clicks; the input is what carries the file.
      const label = within(whatsapp).getByText("ייבוא קובץ ייצוא חדש");
      const input = label.parentElement?.querySelector(
        "input[type=file]",
      ) as HTMLInputElement | null;
      expect(input).not.toBeNull();
      return input as HTMLInputElement;
    }

    async function confirmButton() {
      return screen.findByRole("button", { name: "אישור וייבוא" });
    }

    it("offers an import control on the WhatsApp card only", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      const whatsapp = await cardFor(dialog, "WhatsApp");
      const servicenow = await cardFor(dialog, "ServiceNow");

      expect(within(whatsapp).getByText("ייבוא קובץ ייצוא חדש")).toBeInTheDocument();
      expect(within(servicenow).queryByText("ייבוא קובץ ייצוא חדש")).toBeNull();
    });

    it("does not import when a file is merely chosen", async () => {
      // The defect an independent review found: the upload ran on selection, so
      // picking the wrong file in a dialog replaced the live export before
      // anybody could read a word about it.
      const { validated, confirmed } = stubTwoStep({ status: 200, body: validationResult() });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile());

      await waitFor(() => expect(validated).toHaveLength(1));
      await confirmButton();
      expect(confirmed).toEqual([]);
    });

    it("sends the file as the request body rather than a form", async () => {
      // A `File` is a `Blob`, so the browser streams it. Wrapping it in a
      // `FormData` would add an encoding on this side and a parser on the
      // other for bytes that need neither.
      const { validated } = stubTwoStep({ status: 200, body: validationResult() });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();
      const file = chatFile();

      await userEvent.upload(await picker(dialog), file);

      await waitFor(() => expect(validated).toHaveLength(1));
      const [sent] = validated;
      expect(sent).toBeDefined();
      expect(sent?.method).toBe("POST");
      expect(sent?.body).toBe(file);
    });

    it("shows what the candidate holds before anything is confirmed", async () => {
      // The reassurance that matters: a person about to replace a year of
      // conversation is told what the file contains and what would change.
      stubTwoStep({
        status: 200,
        body: validationResult({ messages_in_file: 1240, messages_new: 7 }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile());

      expect(await screen.findByText(/נמצאו 7 הודעות חדשות מתוך 1240 בקובץ/)).toBeInTheDocument();
    });

    it("imports only once the operator confirms", async () => {
      const { confirmed } = stubTwoStep(
        { status: 200, body: validationResult() },
        { status: 200, body: uploadResult({ messages_in_file: 1240, messages_new: 7 }) },
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();
      await userEvent.upload(await picker(dialog), chatFile());

      await userEvent.click(await confirmButton());

      await waitFor(() => expect(confirmed).toHaveLength(1));
      expect(await screen.findByText(/נוספו 7 הודעות חדשות מתוך 1240 בקובץ/)).toBeInTheDocument();
    });

    it("carries the validated candidate's token into the confirmation", async () => {
      // The token is what stops a confirmation applying to bytes the operator
      // never saw.
      const { confirmed } = stubTwoStep({
        status: 200,
        body: validationResult({ token: "deadbeef" }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();
      await userEvent.upload(await picker(dialog), chatFile());

      await userEvent.click(await confirmButton());

      await waitFor(() => expect(confirmed).toHaveLength(1));
      expect(confirmed[0]).toContain("token=deadbeef");
    });

    it("abandons the candidate when the operator cancels", async () => {
      const { confirmed } = stubTwoStep({ status: 200, body: validationResult() });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();
      await userEvent.upload(await picker(dialog), chatFile());
      await confirmButton();

      await userEvent.click(screen.getByRole("button", { name: "ביטול" }));

      expect(screen.queryByRole("button", { name: "אישור וייבוא" })).toBeNull();
      expect(confirmed).toEqual([]);
    });

    it("says plainly when the file would add nothing", async () => {
      stubTwoStep({
        status: 200,
        body: validationResult({ already_imported: true, messages_new: 0 }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile());

      expect(await screen.findByText(/הקובץ כבר יובא במלואו/)).toBeInTheDocument();
    });

    it("refuses a changed interpretation instead of offering to import it", async () => {
      // Importing under changed rules would store the new reading beside the
      // old one rather than replacing it, so there is deliberately no way to
      // confirm from here.
      stubTwoStep({
        status: 200,
        body: validationResult({
          semantics_drift: true,
          semantics_changed_fields: ["timezone"],
        }),
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile());

      const note = await screen.findByRole("alert");
      expect(note).toHaveTextContent("timezone");
      expect(screen.queryByRole("button", { name: "אישור וייבוא" })).toBeNull();
    });

    it("shows the server's own refusal, which says nothing changed", async () => {
      // The fear when an upload is rejected is that it half-happened. The
      // backend's sentence answers that; inventing a generic one here would
      // throw away the only message that does.
      stubTwoStep({
        status: 400,
        body: { detail: "לא ניתן לקרוא הודעות מהקובץ. לא בוצע שינוי." },
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile("nonsense"));

      const note = await screen.findByRole("alert");
      expect(note).toHaveTextContent("לא בוצע שינוי");
    });

    it("says so truthfully when the live file was not replaced", async () => {
      // The one thing this must never do is claim the previous file is
      // unchanged when it has been replaced, or the reverse.
      stubTwoStep(
        { status: 200, body: validationResult() },
        {
          status: 200,
          body: uploadResult({ projected: false, stage: "ingested", canonical_replaced: false }),
        },
      );
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();
      await userEvent.upload(await picker(dialog), chatFile());

      await userEvent.click(await confirmButton());

      expect(await screen.findByText(/הקובץ הקודם עדיין הקובץ הפעיל/)).toBeInTheDocument();
    });

    /**
     * Serve validation normally and let the caller decide how confirmation fails.
     *
     * The confirmation call is the mutating one - it imports, publishes and
     * replaces the canonical export - so the interesting failures are the ones
     * where the browser never learns whether any of that happened.
     */
    function stubLostConfirmation(confirm: () => Promise<Response>) {
      vi.mocked(fetch).mockImplementation(async (input: unknown): Promise<Response> => {
        const url = String(input);
        if (url.includes("/knowledge/whatsapp/validate")) {
          return jsonResponse(validationResult());
        }
        if (url.includes("/knowledge/whatsapp/import")) {
          return confirm();
        }
        return jsonResponse(status());
      });
    }

    async function confirmAndRead(): Promise<HTMLElement> {
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();
      await userEvent.upload(await picker(dialog), chatFile());
      await userEvent.click(await confirmButton());
      return screen.findByRole("alert");
    }

    it("does not claim the file is unchanged when the answer never arrived", async () => {
      // The defect an independent review reproduced. The connection drops after
      // the request is sent, so the server may well have imported, published and
      // promoted the new export before dying on the way back. Printing "the
      // previous file was not changed" there is a false statement about a
      // replacement that already happened, and the reader either uploads again
      // or goes looking for data they believe was lost.
      stubLostConfirmation(() => Promise.reject(new TypeError("Failed to fetch")));

      const note = await confirmAndRead();

      expect(note).toHaveTextContent("לא התקבל אישור");
      expect(note).not.toHaveTextContent("הקובץ הקודם לא שונה");
    });

    it("tells the reader what to do about an unconfirmed import", async () => {
      // An unconfirmed state is only useful if it comes with the way out of it.
      stubLostConfirmation(() => Promise.reject(new TypeError("Failed to fetch")));

      const note = await confirmAndRead();

      expect(note).toHaveTextContent("רעננו את העמוד");
      expect(note).toHaveTextContent("מקורות הידע");
    });

    it("treats a gateway error carrying no explanation as unconfirmed too", async () => {
      // A proxy in front of the application answers with an HTML page. The
      // status is a server error and the body is not ours, so it says nothing
      // about whether the import ran - exactly like a dropped connection.
      stubLostConfirmation(
        async () =>
          new Response("<html><body>502 Bad Gateway</body></html>", {
            status: 502,
            headers: { "Content-Type": "text/html" },
          }),
      );

      const note = await confirmAndRead();

      expect(note).toHaveTextContent("לא התקבל אישור");
      expect(note).not.toHaveTextContent("הקובץ הקודם לא שונה");
    });

    it("repeats the server's own account when the server gave one", async () => {
      // The opposite guard: structured evidence from the route that knows what
      // happened must not be replaced by a vaguer message of our own. This is
      // the real 500 the import route raises when everything committed but
      // replacing the file on disk did not.
      const detail =
        "הייבוא הושלם והשיחות פורסמו, אך החלפת הקובץ הקנוני נכשלה, " +
        "ולכן הקובץ הקודם עדיין הקובץ שעל הדיסק.";
      stubLostConfirmation(async () => jsonResponse({ detail }, 500));

      const note = await confirmAndRead();

      expect(note).toHaveTextContent("החלפת הקובץ הקנוני נכשלה");
      expect(note).not.toHaveTextContent("לא התקבל אישור");
    });

    it("still says nothing changed when validation itself never answered", async () => {
      // Validation stages the bytes under their own digest and reads them back.
      // It cannot promote anything, so silence there really does mean the live
      // export is untouched - and saying so is the reassurance that belongs.
      vi.mocked(fetch).mockImplementation(async (input: unknown): Promise<Response> => {
        if (String(input).includes("/knowledge/whatsapp/validate")) {
          throw new TypeError("Failed to fetch");
        }
        return jsonResponse(status());
      });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile());

      const note = await screen.findByRole("alert");
      expect(note).toHaveTextContent("הקובץ הקודם לא שונה");
      expect(note).not.toHaveTextContent("לא התקבל אישור");
    });

    it("refreshes the freshness card after a successful import", async () => {
      // The card was read before the import, so it is now wrong.
      const { confirmed } = stubTwoStep({ status: 200, body: validationResult() });
      renderWithProviders(<KnowledgeSourcesButton />);
      const dialog = await open();

      await userEvent.upload(await picker(dialog), chatFile());
      await userEvent.click(await confirmButton());
      await waitFor(() => expect(confirmed).toHaveLength(1));

      await waitFor(() => {
        const refreshed = vi
          .mocked(fetch)
          .mock.calls.filter((call) => String(call[0]).includes("/knowledge/sources"));
        expect(refreshed.length).toBeGreaterThan(1);
      });
    });
  });

  it("survives a response that takes its time", async () => {
    // The race this file used to run: everything below the dialog arrives
    // late, and every assertion has to wait for the thing it names.
    const pending = deferred();
    renderWithProviders(<KnowledgeSourcesButton />);
    const dialog = await open();

    await waitFor(() => expect(within(dialog).getByText("טוען…")).toBeInTheDocument());
    pending.resolve(status({ servicenow: { status: "empty", last_successful_sync_at: null } }));

    const servicenow = await cardFor(dialog, "ServiceNow");
    expect(within(servicenow).getByText("טרם בוצע סנכרון מוצלח")).toBeInTheDocument();
  });
});
