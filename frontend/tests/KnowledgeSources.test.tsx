import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeSourcesButton, POPUP_TITLE } from "@/features/ai/KnowledgeSources";
import { NAV_ROUTES } from "@/navigation/routes";
import type { KnowledgeSources } from "@/types/sessions";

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

      expect(within(dialog).getByRole("heading")).toHaveTextContent("מקורות הידע של CloudVision");
    });

    it("shows exactly the three source categories", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();

      const names = within(dialog)
        .getAllByRole("listitem")
        .map((item) => item.querySelector(".knowledge__name")?.textContent);
      expect(names).toEqual(["Whatsapp", "ServiceNow", "Grafana DCI Dashboard"]);
    });

    it("says so when the status cannot be loaded", async () => {
      stub(new Error("network"));
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();

      expect(within(dialog).getByText(/לא הצלחתי לטעון את מצב המקורות/)).toBeInTheDocument();
    });
  });

  describe("Whatsapp", () => {
    it("shows both dates when an export has been imported", async () => {
      /*
       * Two dates, because they answer different questions: how current the
       * data is, and when CloudVision read it.
       */
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Whatsapp");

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

      const card = await cardFor(await open(), "Whatsapp");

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

      const card = await cardFor(await open(), "Whatsapp");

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
    it("says לא מחובר, because CloudVision does not ingest it yet", async () => {
      /*
       * The reference design shows this card as live. It is not. A green card
       * here is the one kind of error a reader cannot detect from the screen:
       * they would trust a number that was never loaded.
       */
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const card = await cardFor(await open(), "Grafana DCI Dashboard");

      expect(within(card).getByText("לא מחובר")).toBeInTheDocument();
      expect(within(card).getByText("טרם הוטמע כמקור נתונים")).toBeInTheDocument();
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

    it("serves them from the bundle rather than from a brand's servers", async () => {
      // A hotlinked logo is a request to a third party on every page view and
      // a blank card the moment they change a path.
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      for (const logo of dialog.querySelectorAll("img.knowledge__logo")) {
        const src = logo.getAttribute("src") ?? "";
        expect(src).not.toMatch(/^https?:/);
        expect(src).toMatch(/whatsapp|servicenow|grafana/i);
      }
    });

    it("keeps the source name beside the logo", async () => {
      stub(status());
      renderWithProviders(<KnowledgeSourcesButton />);

      const dialog = await open();
      for (const name of ["Whatsapp", "ServiceNow", "Grafana DCI Dashboard"]) {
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
      const whatsapp = await cardFor(dialog, "Whatsapp");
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
    for (const source of ["Whatsapp", "ServiceNow", "Grafana DCI Dashboard"]) {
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
    expect(within(dialog).queryByText("Whatsapp")).toBeNull();

    pending.resolve(status());
    expect(await within(dialog).findByText("Whatsapp")).toBeInTheDocument();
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
