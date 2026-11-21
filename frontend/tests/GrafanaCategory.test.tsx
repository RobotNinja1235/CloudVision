import { within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { GrafanaOverview } from "@/types/sessions";

import { capture, grafanaOverview, output, QUERY_SUMMARY } from "./sourcesFixtures";
import {
  asked,
  chooseSource,
  knowledgeSources,
  openPopup,
  openWindow,
  serve,
} from "./sourcesWorld";

/**
 * The "Grafana" category of the sources window (the owner, 2026-11-21).
 *
 * The company's Grafana answers differently from the one the DCI source was written against, and the
 * first step to working with it is to see what it returns. So this category must show, from what was
 * recorded: what the deployment is told and what the sync last did; which of the fields the source
 * needs were found; every field Grafana returned; and every request with its answer - to read, to copy
 * and to save. It must say so plainly when it is not set up, and when something failed, why.
 *
 * It must also never send anything to Grafana: opening it reads CloudVision's own database.
 */

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  serve();
});

function withConfig(
  patch: Partial<GrafanaOverview["config"]>,
  rest: Partial<GrafanaOverview> = {},
) {
  const base = grafanaOverview();
  return grafanaOverview({ config: { ...base.config, ...patch }, ...rest });
}

const NOTHING: Partial<GrafanaOverview> = {
  sync: { last_run: null, last_success_at: null },
  inventory: { sites: 0, links: 0, last_observation_at: null },
  inspection: { last_at: null, next_at: null, panels_asked: 0, panels_not_asked: 0 },
  captures: [],
  configured_panels: [],
  contract: [],
  fields_seen: [],
};

function notConfigured(): GrafanaOverview {
  return withConfig(
    {
      state: "not_configured",
      missing: ["GRAFANA_URL", "GRAFANA_SERVICE_ACCOUNT_TOKEN"],
      host: null,
      url: null,
      dashboard_uid: null,
      dashboard_url: null,
      panel_ids: [],
      site_variable: null,
      fields: {},
    },
    NOTHING,
  );
}

async function opened(overview?: GrafanaOverview) {
  if (overview) serve({ grafana: overview });
  const dialog = await openWindow("grafana");
  await within(dialog).findByRole("region", { name: "Grafana" });
  return dialog;
}

function requestRow(dialog: HTMLElement, phase: string, purpose: string): HTMLElement {
  const row = dialog.querySelector(`.gf-request[data-phase="${phase}"][data-purpose="${purpose}"]`);
  if (!row) throw new Error(`no request row ${phase}:${purpose}`);
  return row as HTMLElement;
}

describe("opening the category", () => {
  it("opens on Grafana from the mark beside the card's own link", async () => {
    const popup = await openPopup();
    const card = (await within(popup).findByText("Grafana DCI Dashboard")).closest(
      "li",
    ) as HTMLElement;

    // The same pair as ServiceNow's: the link to the source, and the mark that opens the window.
    expect(within(card).getAllByRole("link")).toHaveLength(1);
    const mark = within(card).getByRole("button", { name: "בקשות ל־Grafana והתשובות שלהן" });
    expect(mark.className).toContain("knowledge__link");
    expect(mark.querySelector(".knowledge__link-icon")).not.toBeNull();

    await userEvent.click(mark);

    const dialog = await within(document.body).findByRole("dialog", {
      name: "בקשות ל־Grafana והתשובות שלהן",
    });
    expect(within(dialog).getByRole("tab", { name: "Grafana" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("asks for what was recorded only when the category is opened, and never asks Grafana", async () => {
    const dialog = await openWindow("servicenow");
    await within(dialog).findByRole("tablist", { name: "קטגוריות של הבקשות" });
    expect(asked().some((url) => url.includes("/grafana/overview"))).toBe(false);

    await chooseSource(dialog, "Grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });

    expect(asked().filter((url) => url.endsWith("/grafana/overview"))).toHaveLength(1);
    expect(asked().filter((url) => /grafana\.(net|example)/.test(url))).toEqual([]);
  });

  it("says it could not load, and tries again", async () => {
    serve({ grafana: new Error("down") });
    const dialog = await openWindow("grafana");

    expect(
      await within(dialog).findByText(/לא ניתן לטעון את הבקשות ל־Grafana/),
    ).toBeInTheDocument();

    serve();
    await userEvent.click(within(dialog).getByRole("button", { name: "ניסיון נוסף" }));

    expect(await within(dialog).findByRole("region", { name: "Grafana" })).toBeInTheDocument();
  });

  it("is offered even where Grafana is not set up: that is where it says what to write", async () => {
    serve({
      sources: {
        ...knowledgeSources(),
        grafana_dci: { status: "not_connected", last_successful_sync_at: null, configured: false },
      },
    });
    const popup = await openPopup();

    expect(
      await within(popup).findByRole("button", { name: "בקשות ל־Grafana והתשובות שלהן" }),
    ).toBeInTheDocument();
    expect(within(popup).getByText("לא הוגדר חיבור")).toBeInTheDocument();
  });
});

describe("the connection", () => {
  it("says it is set up, where, and what the sync last did", async () => {
    const dialog = await opened();
    const card = dialog.querySelector(".gf-connection") as HTMLElement;

    expect(card).toHaveAttribute("data-state", "configured");
    expect(within(card).getByText("מוגדר")).toBeInTheDocument();
    expect(within(card).getByText("company.grafana.example")).toBeInTheDocument();
    expect(within(card).getByText("הסנכרון האחרון").nextElementSibling).toHaveTextContent("הצליח");
    expect(within(card).getByText("הסנכרון האחרון").nextElementSibling).toHaveTextContent(
      "3 שורות",
    );
    expect(within(card).getByText("תדירות").nextElementSibling).toHaveTextContent("כל 5 דקות");
    expect(within(card).getByText("הלוח").nextElementSibling).toHaveTextContent("han62lx");
    // The dashboard's title is read from what Grafana answered.
    expect(within(card).getByText("הלוח").nextElementSibling).toHaveTextContent("DCI links");
    expect(within(card).getByText("פאנלים שהמקור קורא").nextElementSibling).toHaveTextContent("1");
    expect(within(card).getByText("מה נשמר ב־CloudVision").nextElementSibling).toHaveTextContent(
      "2 אתרים · 3 קווים",
    );
    expect(within(card).getByText("שמירת התשובות").nextElementSibling).toHaveTextContent(
      "עד 256.0 KB לבקשה",
    );
  });

  it("opens Grafana in a tab of its own, behind noopener", async () => {
    const dialog = await opened();

    const link = within(dialog).getByRole("link", { name: "פתיחה ב־Grafana" });

    expect(link).toHaveAttribute("href", "https://company.grafana.example/d/han62lx");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("says the last sync failed, and why, in the words of the class of failure", async () => {
    const base = grafanaOverview();
    const dialog = await opened(
      grafanaOverview({
        sync: {
          last_success_at: base.sync.last_success_at,
          last_run: {
            status: "failed",
            started_at: "2026-11-21T08:55:00+00:00",
            finished_at: "2026-11-21T08:55:01+00:00",
            records_seen: 0,
            error_kind: "authentication_failed",
            error: "GET /api/dashboards/uid/han62lx -> 401",
            trigger: "interval",
          },
        },
      }),
    );

    // (The missing field of the fit below is an alert of its own.)
    const alert = within(dialog)
      .getAllByRole("alert")
      .find((item) => item.textContent?.includes("הסנכרון האחרון נכשל")) as HTMLElement;

    expect(alert).toHaveTextContent("הסנכרון האחרון נכשל: הטוקן נדחה");
    expect(alert).toHaveTextContent("GET /api/dashboards/uid/han62lx -> 401");
  });

  it("says a sync has not run yet rather than leaving the place empty", async () => {
    const dialog = await opened(
      withConfig({}, { sync: { last_run: null, last_success_at: null } }),
    );
    const card = dialog.querySelector(".gf-connection") as HTMLElement;

    expect(within(card).getByText("הסנכרון האחרון").nextElementSibling).toHaveTextContent(
      "עוד לא רץ",
    );
    expect(within(card).getByText("הצלחה אחרונה").nextElementSibling).toHaveTextContent(
      "עוד לא הייתה",
    );
  });

  it("says that answers are not kept when keeping them is switched off", async () => {
    const dialog = await opened(withConfig({ keeps_answers: false, answer_bytes: 0 }));

    expect(within(dialog).getByText("שמירת התשובות").nextElementSibling).toHaveTextContent(
      "כבויה (רק הסיכום נשמר)",
    );
  });

  it("says the wider check is switched off, when it is", async () => {
    const dialog = await opened(withConfig({ inspection_interval_hours: 0 }));

    expect(within(dialog).getByText("הבדיקה הכללית").nextElementSibling).toHaveTextContent(
      "כבויה (רק בפקודה)",
    );
  });
});

describe("when it is not set up", () => {
  it("says so, and what to write and where, and offers nothing it cannot do", async () => {
    const dialog = await opened(notConfigured());

    expect(dialog.querySelector(".gf-connection")).toHaveAttribute("data-state", "not_configured");
    const setup = within(dialog).getByRole("note");
    expect(setup).toHaveTextContent("Grafana עדיין לא מחובר");
    expect(setup).toHaveTextContent("GRAFANA_URL");
    expect(setup).toHaveTextContent("GRAFANA_SERVICE_ACCOUNT_TOKEN");
    expect(setup).toHaveTextContent("python -m app.jobs.grafana_inspect");
    // No address, so no link; nothing recorded, so nothing to copy and no list of requests.
    expect(within(dialog).queryByRole("link", { name: "פתיחה ב־Grafana" })).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "העתקת מבנה הנתונים" })).toBeNull();
    expect(dialog.querySelectorAll(".gf-request")).toHaveLength(0);
  });

  it("says, with an address and a token only, that it can already be looked at - and what is missing", async () => {
    const dialog = await opened(
      withConfig(
        {
          state: "inspect_only",
          missing: ["GRAFANA_DCI_DASHBOARD_UID", "GRAFANA_DCI_PANEL_IDS"],
          dashboard_uid: null,
          dashboard_url: null,
          panel_ids: [],
        },
        { ...NOTHING, captures: [capture({ phase: "inspection", purpose: "health" })] },
      ),
    );

    const setup = within(dialog).getByRole("note");

    expect(setup).toHaveTextContent("אפשר כבר לראות מה Grafana מחזיר");
    expect(setup).toHaveTextContent("GRAFANA_DCI_DASHBOARD_UID");
    expect(setup).toHaveTextContent("GRAFANA_DCI_PANEL_IDS");
    expect(dialog.querySelector(".gf-connection")).toHaveAttribute("data-state", "inspect_only");
  });

  it("names the setting that was written wrongly, never its value", async () => {
    const dialog = await opened(
      withConfig({ state: "inspect_only", invalid: "GRAFANA_URL must start with https://" }),
    );

    expect(within(dialog).getByRole("note")).toHaveTextContent(
      "GRAFANA_URL must start with https://",
    );
  });
});

describe("the fit between the settings and what Grafana returns", () => {
  it("says which of the fields the source needs were not found, and where to change them", async () => {
    const dialog = await opened();

    const alert = within(dialog).getByRole("alert");

    expect(alert).toHaveTextContent("שדה אחד שהמקור צריך לא נמצאו: link");
    expect(alert).toHaveTextContent("GRAFANA_DCI_FIELDS");
    const rows = Array.from(dialog.querySelectorAll(".gf-table tbody tr"));
    expect(rows.map((row) => row.getAttribute("data-found"))).toEqual(["true", "true", "false"]);
    const missing = rows[2] as HTMLElement;
    expect(missing).toHaveTextContent("קו");
    expect(missing).toHaveTextContent("link");
    expect(missing).toHaveTextContent("לא נמצא");
    expect(missing).toHaveTextContent("חובה");
  });

  it("says plainly that all of them were found", async () => {
    const dialog = await opened(
      grafanaOverview({
        contract: [
          { role: "site", field: "site", required: true, found: true, seen_in: ["panel:1"] },
        ],
      }),
    );

    expect(within(dialog).getByText(/כל השדות שהמקור צריך נמצאו/)).toBeInTheDocument();
  });

  it("does not claim a fit before any query returned", async () => {
    const dialog = await opened(grafanaOverview({ fields_seen: [] }));

    expect(within(dialog).getByText(/עוד לא חזרה שאילתה של פאנל/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/כל השדות שהמקור צריך נמצאו/)).toBeNull();
  });

  it("checks that each panel the source reads is on the dashboard", async () => {
    const dialog = await opened(
      grafanaOverview({
        configured_panels: [
          { id: 1, found: true, title: "Links" },
          { id: 9, found: false, title: null },
          { id: 4, found: null, title: null },
        ],
      }),
    );

    const items = Array.from(dialog.querySelectorAll(".gf-panelcheck li"));

    expect(items[0]).toHaveTextContent("פאנל 1");
    expect(items[0]).toHaveTextContent("נמצא בלוח");
    expect(items[0]).toHaveTextContent("Links");
    expect(items[1]).toHaveTextContent("פאנל 9");
    expect(items[1]).toHaveTextContent("לא נמצא בלוח");
    expect(items[2]).toHaveTextContent("פאנל 4");
    expect(items[2]).toHaveTextContent("הלוח לא נקרא");
  });

  it("lists every field Grafana returned with its type, and the first forty until asked for more", async () => {
    const many = Array.from({ length: 45 }, (_, index) => ({
      name: `field_${String(index).padStart(2, "0")}`,
      type: index % 2 ? "number" : "string",
      seen_in: ["panel:1"],
    }));
    const dialog = await opened(grafanaOverview({ fields_seen: many }));

    const list = dialog.querySelector(".gf-fieldlist") as HTMLElement;

    expect(within(list).getAllByRole("listitem")).toHaveLength(40);
    expect(within(list).getByText("field_00").parentElement).toHaveTextContent("string");
    expect(within(list).getByText("field_01").parentElement).toHaveTextContent("number");

    await userEvent.click(within(dialog).getByRole("button", { name: "הצגת כולם (45)" }));

    expect(within(list).getAllByRole("listitem")).toHaveLength(45);
    expect(within(dialog).getByRole("button", { name: "הצגת פחות" })).toBeInTheDocument();
  });
});

describe("the requests", () => {
  it("keeps what the sync reads apart from what the wider check reads, each with its count", async () => {
    const dialog = await opened();

    const sync = dialog.querySelector('.gf-phase[data-phase="sync"]') as HTMLElement;
    const inspection = dialog.querySelector('.gf-phase[data-phase="inspection"]') as HTMLElement;

    expect(sync.querySelectorAll(".gf-request")).toHaveLength(2);
    expect(inspection.querySelectorAll(".gf-request")).toHaveLength(1);
    expect(within(sync).getByRole("heading")).toHaveTextContent("מה שהסנכרון קורא");
    expect(within(sync).getByRole("heading")).toHaveTextContent("2");
    expect(within(inspection).getByRole("heading")).toHaveTextContent("בדיקה כללית של Grafana");
  });

  it("says what each request was for, how it was sent, and how it ended", async () => {
    const dialog = await opened();

    const dashboard = requestRow(dialog, "sync", "dashboard");
    const panel = requestRow(dialog, "sync", "panel:1");

    expect(dashboard).toHaveTextContent("הגדרת הלוח");
    expect(dashboard).toHaveTextContent("GET");
    expect(dashboard).toHaveTextContent("/api/dashboards/uid/han62lx");
    expect(dashboard).toHaveTextContent("200");
    expect(dashboard).toHaveTextContent("310 ms");
    expect(dashboard).toHaveTextContent("18.0 KB");
    expect(panel).toHaveTextContent("פאנל 1");
    expect(panel).toHaveTextContent("POST");
    expect(panel).toHaveTextContent("/api/ds/query");
  });

  it("says a refusal with its status, and what it means for whoever must fix it", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [
          capture({
            status_code: 403,
            error_kind: "authorization_failed",
            summary: { kind: "error", status: 403, message: "Permission denied", json: true },
          }),
        ],
      }),
    );
    const row = requestRow(dialog, "sync", "dashboard");

    expect(row).toHaveTextContent("403");
    expect(row).toHaveTextContent("Permission denied");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    const body = row.querySelector(".gf-request__body") as HTMLElement;
    expect(body).toHaveTextContent("Permission denied");
    expect(body).toHaveTextContent("אין לטוקן הרשאה לקרוא את זה");
  });

  it("says a request that got no answer at all, and why", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [
          capture({
            status_code: null,
            error_kind: "timeout",
            error_message: "timed out",
            response_bytes: null,
            has_output: false,
            summary: { kind: "no_answer" },
          }),
        ],
      }),
    );
    const row = requestRow(dialog, "sync", "dashboard");

    expect(row).toHaveTextContent("אין תשובה");
    expect(row).toHaveTextContent("חריגת זמן");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    expect(row).toHaveTextContent("הבקשה הסתיימה בלי תשובה");
  });

  it("says a query that failed inside an answer that was a 200", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [
          capture({
            purpose: "panel:1",
            method: "POST",
            path: "/api/ds/query",
            summary: {
              ...QUERY_SUMMARY,
              results: [
                {
                  ...(QUERY_SUMMARY.results[0] as (typeof QUERY_SUMMARY.results)[number]),
                  error: "bad query",
                  status: 400,
                  frames: [],
                  frames_total: 0,
                },
              ],
            },
          }),
        ],
      }),
    );

    expect(requestRow(dialog, "sync", "panel:1")).toHaveTextContent("שאילתה אחת נכשלה");
  });

  it("says why a panel was not asked", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [
          capture({
            phase: "inspection",
            purpose: "panel:31",
            method: "POST",
            path: "/api/ds/query",
            status_code: null,
            error_kind: "not_asked",
            error_message: "the limit of 30 panels was reached",
            response_bytes: null,
            has_output: false,
            summary: { kind: "not_asked" },
          }),
        ],
      }),
    );
    const row = requestRow(dialog, "inspection", "panel:31");

    expect(row).toHaveTextContent("לא נשלחה");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    expect(row.querySelector(".gf-request__body")).toHaveTextContent(
      "the limit of 30 panels was reached",
    );
    // No answer to read, so no tabs to read it in.
    expect(within(row).queryByRole("tablist")).toBeNull();
  });

  it("says, before the first sync, that there was none", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [capture({ phase: "inspection", purpose: "health", path: "/api/health" })],
      }),
    );

    const sync = dialog.querySelector('[data-phase="sync"]') as HTMLElement;

    expect(within(sync).getByText("הסנכרון עוד לא שלח בקשה.")).toBeInTheDocument();
  });

  it("says, before the first wider check, how to run it", async () => {
    const dialog = await opened(grafanaOverview({ captures: [capture()] }));

    const inspection = dialog.querySelector('[data-phase="inspection"]') as HTMLElement;

    expect(inspection).toHaveTextContent("הבדיקה הכללית עוד לא רצה");
    expect(inspection).toHaveTextContent("python -m app.jobs.grafana_inspect");
  });
});

describe("one request, opened", () => {
  it("opens on a summary of the dashboard: its panels, which one the source reads, and its variables", async () => {
    const dialog = await opened();
    const row = requestRow(dialog, "sync", "dashboard");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    const view = row.querySelector(".gf-view") as HTMLElement;
    expect(within(row).getByRole("tab", { name: "סיכום" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(view).toHaveTextContent("DCI links");
    expect(view).toHaveTextContent("han62lx");
    expect(view).toHaveTextContent("14");
    expect(view).toHaveTextContent("Network");
    expect(view).toHaveTextContent("now-6h");
    const panels = Array.from(view.querySelectorAll(".gf-panel"));
    expect(panels).toHaveLength(2);
    // Panel 1 is the one the source reads; panel 2 is not, and says nothing of the kind.
    expect(panels[0]).toHaveTextContent("נקרא על ידי המקור");
    expect(panels[0]).toHaveTextContent("Links");
    expect(panels[0]).toHaveTextContent("table");
    expect(panels[0]).toHaveTextContent("Infinity");
    expect(panels[1]).not.toHaveTextContent("נקרא על ידי המקור");
    expect(panels[1]).toHaveTextContent("ללא מקור נתונים");
    expect(view.querySelector(".gf-vars")).toHaveTextContent("dc");
    expect(view.querySelector(".gf-vars")).toHaveTextContent("12 ערכים");
  });

  it("shows the text of a panel's queries when there is one, and only when asked", async () => {
    const dialog = await opened();
    const row = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));
    const panel = row.querySelector('.gf-panel[data-panel="1"]') as HTMLElement;

    expect(within(panel).queryByText("SELECT site, peer FROM links")).toBeNull();

    await userEvent.click(within(panel).getByRole("button", { name: "הצגת השאילתות" }));

    expect(within(panel).getByText("SELECT site, peer FROM links")).toBeInTheDocument();
    // A panel without queries has nothing to show, and does not offer to.
    expect(
      within(row.querySelector('.gf-panel[data-panel="2"]') as HTMLElement).queryByRole("button"),
    ).toBeNull();
  });

  it("summarises the answer of a panel's query: its frames, the fields with their types, and a few rows", async () => {
    const dialog = await opened();
    const row = requestRow(dialog, "sync", "panel:1");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    const view = row.querySelector(".gf-view") as HTMLElement;
    expect(view).toHaveTextContent("מסגרות");
    expect(view).toHaveTextContent("3 שורות");
    const fields = Array.from(view.querySelectorAll(".gf-fields li")).map((li) => li.textContent);
    expect(fields).toEqual(["sitestring", "peerstring", "bandwidthnumber"]);
    const sample = view.querySelector(".gf-sample") as HTMLElement;
    expect(Array.from(sample.querySelectorAll("th")).map((th) => th.textContent)).toEqual([
      "site",
      "peer",
      "bandwidth",
    ]);
    expect(sample.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(within(sample).getByText("HFA")).toBeInTheDocument();
    // Three rows in the frame, two of them in the sample: it says where the rest are.
    expect(within(sample).getByText(/מוצגות 2 מתוך 3 שורות/)).toBeInTheDocument();
  });

  it("explains a frame without fields: the panel is processed in the browser, and the API says nothing of it", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [
          capture({
            purpose: "panel:2",
            method: "POST",
            path: "/api/ds/query",
            summary: {
              ...QUERY_SUMMARY,
              rows_total: 0,
              results: [
                {
                  ref_id: "A",
                  status: 200,
                  error: null,
                  legacy: false,
                  frames_total: 1,
                  frames: [{ name: "x", ref_id: "A", rows: 0, fields: [], sample: [] }],
                },
              ],
            },
          }),
        ],
      }),
    );
    const row = requestRow(dialog, "sync", "panel:2");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    expect(row.querySelector(".gf-frame")).toHaveTextContent("מסגרת בלי שדות");
    expect(row.querySelector(".gf-frame")).toHaveTextContent("Infinity");
  });

  it("summarises the dashboards the token can see, each with the id to copy", async () => {
    const dialog = await opened(
      grafanaOverview({
        captures: [
          capture({
            phase: "inspection",
            purpose: "search",
            path: "/api/search?type=dash-db&limit=200",
            summary: {
              kind: "search",
              dashboards_total: 2,
              folders_total: 1,
              dashboards: [
                { uid: "abc1", title: "Network", folder: "Ops", tags: ["dci", null], url: null },
                { uid: "xyz2", title: "Storage", folder: null, tags: [], url: null },
              ],
            },
          }),
        ],
      }),
    );
    const row = requestRow(dialog, "inspection", "search");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    const items = Array.from(row.querySelectorAll(".gf-dashboards li"));
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Network");
    expect(items[0]).toHaveTextContent("Ops");
    expect(items[0]).toHaveTextContent("abc1");
    expect(items[0]).toHaveTextContent("dci");
    expect(
      within(items[0] as HTMLElement).getByRole("button", { name: /מזהה הלוח: abc1/ }),
    ).toBeInTheDocument();
    expect(row.querySelector(".gf-facts")).toHaveTextContent("2");
  });

  it("summarises the version Grafana says it is", async () => {
    const dialog = await opened();
    const row = requestRow(dialog, "inspection", "health");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    expect(row.querySelector(".gf-facts")).toHaveTextContent("11.3.0");
    expect(row.querySelector(".gf-facts")).toHaveTextContent("ok");
    expect(row.querySelector(".gf-facts")).toHaveTextContent("abc123");
  });
});

describe("the answer itself", () => {
  it("is asked for only when its tab is opened, one request at a time", async () => {
    serve({
      outputs: { "sync:dashboard": output(), "sync:panel:1": output({ purpose: "panel:1" }) },
    });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "sync", "dashboard");

    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    // Opened on the summary: no answer was asked for.
    expect(asked().some((url) => url.includes("/output"))).toBe(false);

    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));

    await within(row).findByText(/"uid"/);
    expect(asked().filter((url) => url.includes("/output"))).toEqual([
      expect.stringMatching(/\/grafana\/requests\/sync\/dashboard\/output$/),
    ]);
  });

  it("is shown indented, with its names marked, and says how large it is", async () => {
    serve({ outputs: { "sync:dashboard": output() } });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));

    const body = (await within(row).findByText(/"uid"/)).closest("pre") as HTMLElement;
    expect(body.textContent).toBe(
      '{\n  "dashboard": {\n    "uid": "han62lx",\n    "title": "DCI links"\n  }\n}',
    );
    expect(body.querySelectorAll(".sn-json__key").length).toBeGreaterThan(0);
    expect(row.querySelector(".gf-raw__bar")).toHaveTextContent("52 B");
  });

  it("says when only the beginning was kept, and of how many bytes", async () => {
    serve({
      outputs: {
        "sync:dashboard": output({
          output: '{"dashboard":{"uid":"han62lx","panels":[{"id":1,',
          output_bytes: 262_144,
          response_bytes: 900_000,
          truncated: true,
        }),
      },
    });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));

    const bar = row.querySelector(".gf-raw__bar") as HTMLElement;
    await within(row).findByText(/נשמר רק החלק הראשון של התשובה/);
    expect(bar).toHaveTextContent("256.0 KB");
    expect(bar).toHaveTextContent("878.9 KB");
  });

  it("says none was kept, and why, when there is none", async () => {
    serve({ outputs: {} });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));

    expect(await within(row).findByText(/אין תשובה שמורה לבקשה הזאת/)).toBeInTheDocument();
  });

  it("says the list of datasources is kept as a summary only, and why", async () => {
    serve({
      grafana: grafanaOverview({
        captures: [
          capture({
            phase: "inspection",
            purpose: "datasources",
            path: "/api/datasources",
            has_output: false,
            output_bytes: null,
            summary: {
              kind: "datasources",
              total: 1,
              items: [{ name: "prom", type: "prometheus", uid: "p1", default: true }],
            },
          }),
        ],
      }),
      outputs: {
        "inspection:datasources": output({
          phase: "inspection",
          purpose: "datasources",
          output: null,
          output_bytes: null,
        }),
      },
    });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "inspection", "datasources");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    expect(row).toHaveTextContent("prom");
    expect(row).toHaveTextContent("ברירת מחדל");
    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));

    expect(await within(row).findByText(/נשמרת כסיכום בלבד/)).toBeInTheDocument();
  });

  it("shows the request that was sent for a panel, and none for a plain GET", async () => {
    const dialog = await opened();

    const panel = requestRow(dialog, "sync", "panel:1");
    await userEvent.click(within(panel).getByRole("button", { expanded: false }));
    expect(
      within(panel)
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["סיכום", "הבקשה שנשלחה", "התשובה הגולמית"]);
    await userEvent.click(within(panel).getByRole("tab", { name: "הבקשה שנשלחה" }));
    expect(panel.querySelector("pre")?.textContent).toContain('"refId"');

    const plain = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(plain).getByRole("button", { expanded: false }));
    expect(
      within(plain)
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["סיכום", "התשובה הגולמית"]);
  });
});

describe("copying", () => {
  const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  const originalSecure = Object.getOwnPropertyDescriptor(window, "isSecureContext");
  const originalExec = document.execCommand;

  afterEach(() => {
    document.execCommand = originalExec;
    if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
    else Reflect.deleteProperty(navigator, "clipboard");
    if (originalSecure) Object.defineProperty(window, "isSecureContext", originalSecure);
    else Reflect.deleteProperty(window, "isSecureContext");
  });

  function stubClipboard() {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    return writeText;
  }

  it("puts the structure of what Grafana returned on the clipboard - names and types, no row and no credential", async () => {
    const writeText = stubClipboard();
    const dialog = await opened();

    await userEvent.click(within(dialog).getByRole("button", { name: "העתקת מבנה הנתונים" }));

    expect(writeText).toHaveBeenCalledTimes(1);
    const text = writeText.mock.calls[0]?.[0] as string;
    const report = JSON.parse(text);
    expect(report.grafana_host).toBe("company.grafana.example");
    expect(report.state).toBe("configured");
    expect(report.dashboard_uid).toBe("han62lx");
    expect(report.configured_panels).toEqual([1]);
    expect(report.fields_seen).toEqual([
      { name: "site", type: "string" },
      { name: "peer", type: "string" },
      { name: "bandwidth", type: "number" },
    ]);
    expect(report.contract.find((row: { role: string }) => row.role === "line")).toMatchObject({
      field: "link",
      found: false,
    });
    expect(report.dashboards[0].panels[0]).toMatchObject({ id: 1, type: "table", title: "Links" });
    expect(report.queries[0].results[0].frames[0].fields).toEqual([
      { name: "site", type: "string" },
      { name: "peer", type: "string" },
      { name: "bandwidth", type: "number" },
    ]);
    // Not one value of a row: the sample is not in the report.
    expect(text).not.toContain("TLV");
    expect(text).not.toContain("HFA");
    expect(text).not.toMatch(/token|bearer|authorization/i);
    expect(await within(dialog).findByRole("button", { name: "הועתק" })).toBeInTheDocument();
  });

  it("says plainly when the browser refused, and what is left to do", async () => {
    const dialog = await opened();
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    const exec = vi.fn(() => false);
    document.execCommand = exec;

    await userEvent.click(within(dialog).getByRole("button", { name: "העתקת מבנה הנתונים" }));

    expect(exec).toHaveBeenCalledWith("copy");
    expect(await within(dialog).findByRole("button", { name: "ההעתקה נחסמה" })).toBeInTheDocument();
  });

  it("puts the answer, as it is shown, on the clipboard", async () => {
    const writeText = stubClipboard();
    serve({ outputs: { "sync:dashboard": output() } });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));
    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));
    await within(row).findByText(/"uid"/);

    await userEvent.click(within(row).getByRole("button", { name: "העתקת התשובה" }));

    expect(writeText).toHaveBeenCalledWith(
      '{\n  "dashboard": {\n    "uid": "han62lx",\n    "title": "DCI links"\n  }\n}',
    );
  });

  it("copies the id of a dashboard, so it can be written in the settings", async () => {
    const writeText = stubClipboard();
    const dialog = await opened();
    const row = requestRow(dialog, "sync", "dashboard");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));

    await userEvent.click(within(row).getByRole("button", { name: "מזהה הלוח: han62lx" }));

    expect(writeText).toHaveBeenCalledWith("han62lx");
  });

  it("saves the answer as a file named for the request", async () => {
    serve({
      outputs: { "sync:panel:1": output({ purpose: "panel:1", output: '{"results":{}}' }) },
    });
    const created: string[] = [];
    const url = vi.fn((blob: Blob) => {
      created.push(`blob:${blob.type}`);
      return "blob:fake";
    });
    const revoke = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { value: url, configurable: true });
    Object.defineProperty(URL, "revokeObjectURL", { value: revoke, configurable: true });
    let name = "";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      name = this.download;
    });
    const dialog = await openWindow("grafana");
    await within(dialog).findByRole("region", { name: "Grafana" });
    const row = requestRow(dialog, "sync", "panel:1");
    await userEvent.click(within(row).getByRole("button", { expanded: false }));
    await userEvent.click(within(row).getByRole("tab", { name: "התשובה הגולמית" }));
    await within(row).findByText(/"results"/);

    await userEvent.click(within(row).getByRole("button", { name: "שמירה כקובץ" }));

    expect(created).toEqual(["blob:application/json"]);
    expect(name).toBe("grafana-panel-1.json");
    expect(revoke).toHaveBeenCalledWith("blob:fake");
    click.mockRestore();
  });
});
