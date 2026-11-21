import { describe, expect, it } from "vitest";

import {
  ERROR_WORDS,
  errorWords,
  everyWords,
  outcome,
  purposeInfo,
  refusalHint,
  schemaReport,
} from "@/features/ai/grafanaWords";

import { capture, grafanaOverview, QUERY_SUMMARY } from "./sourcesFixtures";

/**
 * The sentences of the Grafana category, held without a render: what a request was for, how it
 * ended, what a refusal means, and the report of the shape of what Grafana returned that can leave a
 * closed network without anyone reading the company's data first.
 */

describe("the class of a failure", () => {
  it("is said in a few words, and a class nobody named is shown as it is", () => {
    expect(errorWords("authentication_failed")).toBe("הטוקן נדחה");
    expect(errorWords("timeout")).toBe("חריגת זמן");
    expect(errorWords("a_class_nobody_named")).toBe("a_class_nobody_named");
    expect(errorWords(null)).toBeNull();
  });

  it("has a word for every class the client can raise", () => {
    for (const kind of [
      "authentication_failed",
      "authorization_failed",
      "tls_error",
      "timeout",
      "connection_error",
      "rate_limited",
      "source_http_error",
      "dashboard_not_found",
      "datasource_not_found",
      "query_invalid",
      "response_malformed",
      "partial_source_failure",
      "not_asked",
    ]) {
      expect(ERROR_WORDS[kind], kind).toBeTruthy();
    }
  });
});

describe("what a request was for", () => {
  it.each([
    ["health", "בדיקת תקינות", null],
    ["search", "חיפוש לוחות", null],
    ["datasources", "מקורות נתונים", null],
    ["dashboard", "הגדרת הלוח", null],
    ["panel:7", "פאנל 7", 7],
    ["panel:123", "פאנל 123", 123],
  ])("%s is %s", (purpose, title, panel) => {
    const info = purposeInfo(purpose);

    expect(info.title).toBe(title);
    expect(info.panel).toBe(panel);
    expect(info.hint.length).toBeGreaterThan(0);
  });

  it("shows a purpose nobody named as it is, with no hint and no panel", () => {
    expect(purposeInfo("something_new")).toEqual({
      title: "something_new",
      hint: "",
      panel: null,
    });
    // Only a number after "panel:" is a panel.
    expect(purposeInfo("panel:abc").panel).toBeNull();
  });
});

describe("how a request ended", () => {
  it("is green for an answer, with the status in a word the colour does not carry alone", () => {
    expect(outcome(capture())).toEqual({ tone: "ok", label: "200", detail: null });
  });

  it("is red for a refusal, with Grafana's own sentence when it gave one", () => {
    const refused = capture({
      status_code: 403,
      error_kind: "authorization_failed",
      summary: { kind: "error", status: 403, message: "Permission denied", json: true },
    });

    expect(outcome(refused)).toEqual({ tone: "bad", label: "403", detail: "Permission denied" });
  });

  it("says the class of the failure when Grafana gave no sentence", () => {
    const refused = capture({
      status_code: 502,
      error_kind: "source_http_error",
      summary: { kind: "not_json", status: 502 },
    });

    expect(outcome(refused)).toEqual({ tone: "bad", label: "502", detail: "שגיאת שרת" });
  });

  it("is red for no answer at all, and says why", () => {
    const silent = capture({
      status_code: null,
      error_kind: "tls_error",
      error_message: "certificate verify failed",
      summary: { kind: "no_answer" },
    });

    expect(outcome(silent)).toEqual({ tone: "bad", label: "אין תשובה", detail: "שגיאת תעודה" });
    expect(
      outcome(capture({ ...silent, error_kind: null, error_message: "reset by peer" })).detail,
    ).toBe("reset by peer");
  });

  it("is amber for a 200 that holds a query which failed", () => {
    const first = QUERY_SUMMARY.results[0] as (typeof QUERY_SUMMARY.results)[number];
    const withError = capture({
      summary: { ...QUERY_SUMMARY, results: [{ ...first, error: "boom" }] },
    });
    const withStatus = capture({
      summary: { ...QUERY_SUMMARY, results: [{ ...first, status: 400 }] },
    });

    expect(outcome(withError)).toEqual({ tone: "warn", label: "200", detail: "שאילתה אחת נכשלה" });
    expect(outcome(withStatus).tone).toBe("warn");
    expect(outcome(capture({ summary: QUERY_SUMMARY })).tone).toBe("ok");
  });

  it("is quiet for a request that was never sent, with the reason", () => {
    const skipped = capture({
      status_code: null,
      error_kind: "not_asked",
      error_message: "limit reached",
      summary: { kind: "not_asked" },
    });

    expect(outcome(skipped)).toEqual({ tone: "quiet", label: "לא נשלחה", detail: "limit reached" });
  });
});

describe("what a refusal means for whoever must fix it", () => {
  it("says one sentence for each of the four that are worth it, and nothing for the rest", () => {
    expect(refusalHint(401)).toContain("טוקן");
    expect(refusalHint(403)).toContain("הרשאה");
    expect(refusalHint(404)).toContain("המזהה");
    expect(refusalHint(429)).toContain("קצב");
    expect(refusalHint(500)).toBeNull();
    expect(refusalHint(200)).toBeNull();
  });
});

describe("how often", () => {
  it.each([
    [1, "כל דקה"],
    [5, "כל 5 דקות"],
    [45, "כל 45 דקות"],
    [60, "כל שעה"],
    [120, "כל 2 שעות"],
    [90, "כל 90 דקות"],
  ])("%d minutes is %s", (minutes, words) => {
    expect(everyWords(minutes)).toBe(words);
  });
});

describe("the report of the shape", () => {
  const report = JSON.parse(schemaReport(grafanaOverview())) as Record<string, unknown>;

  it("names the host, the settings in force and which of the needed fields were found", () => {
    expect(report.grafana_host).toBe("company.grafana.example");
    expect(report.state).toBe("configured");
    expect(report.dashboard_uid).toBe("han62lx");
    expect(report.configured_panels).toEqual([1]);
    expect(report.configured_fields).toMatchObject({ site: "site", line: "link" });
    expect(report.contract).toEqual([
      { role: "site", field: "site", required: true, found: true },
      { role: "peer", field: "peer", required: true, found: true },
      { role: "line", field: "link", required: true, found: false },
    ]);
  });

  it("lists every field with its type, and the panels of each dashboard with their queries", () => {
    expect(report.fields_seen).toEqual([
      { name: "site", type: "string" },
      { name: "peer", type: "string" },
      { name: "bandwidth", type: "number" },
    ]);
    const dashboards = report.dashboards as Record<string, unknown>[];
    expect(dashboards).toHaveLength(1);
    expect(dashboards[0]).toMatchObject({
      uid: "han62lx",
      title: "DCI links",
      version: 14,
      folder: "Network",
      variables: [{ name: "dc", type: "query" }],
    });
    expect((dashboards[0]?.panels as Record<string, unknown>[])[0]).toMatchObject({
      id: 1,
      type: "table",
      title: "Links",
      datasource: "Infinity",
      queries: [{ ref_id: "A", datasource: "Infinity", text: "SELECT site, peer FROM links" }],
    });
  });

  it("has no row and no value of one: only the names, the types and how many rows there were", () => {
    const text = JSON.stringify(report);

    expect(text).not.toContain("TLV");
    expect(text).not.toContain("HFA");
    expect(report.queries).toEqual([
      {
        phase: "sync",
        purpose: "panel:1",
        status: 200,
        results: [
          {
            ref_id: "A",
            error: null,
            frames: [
              {
                name: "links",
                rows: 3,
                fields: [
                  { name: "site", type: "string" },
                  { name: "peer", type: "string" },
                  { name: "bandwidth", type: "number" },
                ],
              },
            ],
          },
        ],
      },
    ]);
  });

  it("lists what was refused, so a refusal is not read as an absence", () => {
    const refused = JSON.parse(
      schemaReport(
        grafanaOverview({
          captures: [
            capture({
              status_code: 403,
              error_kind: "authorization_failed",
              summary: { kind: "error", status: 403, message: "Permission denied", json: true },
            }),
            capture({
              purpose: "panel:2",
              status_code: null,
              error_kind: "timeout",
              error_message: "timed out",
              summary: { kind: "no_answer" },
            }),
          ],
        }),
      ),
    ) as { refused: Record<string, unknown>[] };

    expect(refused.refused).toEqual([
      {
        phase: "sync",
        purpose: "dashboard",
        path: "/api/dashboards/uid/han62lx",
        status: 403,
        error: "authorization_failed",
        message: "Permission denied",
      },
      {
        phase: "sync",
        purpose: "panel:2",
        path: "/api/dashboards/uid/han62lx",
        status: null,
        error: "timeout",
        message: "timed out",
      },
    ]);
  });

  it("is valid JSON, with nothing that is not data in it, whatever was recorded", () => {
    const text = schemaReport(grafanaOverview({ captures: [], fields_seen: [], contract: [] }));

    expect(JSON.parse(text)).toMatchObject({ dashboards: [], queries: [], refused: [] });
    expect(text).not.toContain("undefined");
  });

  it("lists the dashboards the token can see, by title and id", () => {
    const parsed = JSON.parse(
      schemaReport(
        grafanaOverview({
          captures: [
            capture({
              phase: "inspection",
              purpose: "search",
              summary: {
                kind: "search",
                dashboards_total: 1,
                folders_total: 0,
                dashboards: [{ uid: "abc", title: "Net", folder: null, tags: [], url: null }],
              },
            }),
          ],
        }),
      ),
    ) as { dashboards_visible: unknown };

    expect(parsed.dashboards_visible).toEqual([{ title: "Net", uid: "abc", folder: null }]);
  });
});
