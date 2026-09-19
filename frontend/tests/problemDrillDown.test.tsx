/**
 * CV-16-001 on the browser side: three states, three requests, three cache entries.
 *
 * The API can distinguish "no filter" from "the rows with no team" only if the
 * page asks it to. Two things had to hold and neither was free: the request
 * has to carry the NULL flag rather than simply omitting the value, and the
 * cache key has to tell the three questions apart — otherwise opening "no
 * team" straight after "all teams" is served the previous answer and the bar
 * and the list disagree again, this time without a request being made at all.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { ANY_VALUE, NULL_BUCKET, narrowingKey, only } from "@/types/problems";

import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/statistics/problems";
const TEAM_ID = "a".repeat(32);

const UI_CONFIG = { timezone: "Asia/Jerusalem", default_preset: "last_month" };
const APPLIED = {
  start: "2026-08-01T00:00:00+03:00",
  end: "2026-09-01T00:00:00+03:00",
  timezone: "Asia/Jerusalem",
};
const AXIS = { time_axis: "opened", axis_field: "opened_at" };

const BY_TEAM = {
  applied_range: APPLIED,
  axis: AXIS,
  teams: [
    { team_id: TEAM_ID, team_name: null, mapping_status: "unmapped", count: 7 },
    { team_id: null, team_name: null, mapping_status: "none", count: 5 },
  ],
  total: 12,
};

const BY_SERVICE = {
  applied_range: APPLIED,
  axis: AXIS,
  services: [{ service_id: null, service_name: null, mapping_status: "none", count: 12 }],
  total: 12,
};

const BY_STATE = {
  applied_range: APPLIED,
  axis: AXIS,
  states: [{ state: null, label: "מצב לא ידוע", display_value: null, sort_order: 0, count: 12 }],
  total: 12,
};

const EMPTY_RECORDS = { applied_range: APPLIED, axis: AXIS, problems: [], total: 0 };

function routeFetch(url: unknown) {
  const path = String(url);
  if (path.includes("/ui-config")) return Promise.resolve(jsonResponse(UI_CONFIG));
  if (path.includes("/problems/by-team")) return Promise.resolve(jsonResponse(BY_TEAM));
  if (path.includes("/problems/by-service")) return Promise.resolve(jsonResponse(BY_SERVICE));
  if (path.includes("/problems/by-state")) return Promise.resolve(jsonResponse(BY_STATE));
  if (path.includes("/problems/records")) return Promise.resolve(jsonResponse(EMPTY_RECORDS));
  if (path.includes("/problems/trend")) {
    return Promise.resolve(
      jsonResponse({
        applied_range: APPLIED,
        axis: AXIS,
        timezone: "Asia/Jerusalem",
        bucket: "day",
        points: [{ bucket_start: "2026-08-01T00:00:00+03:00", opened: 12 }],
        opened_total: 12,
      }),
    );
  }
  if (path.includes("/problems/summary")) {
    return Promise.resolve(
      jsonResponse({
        applied_range: APPLIED,
        axis: AXIS,
        opened_count: 12,
        still_open_count: 12,
        closed_count: 0,
        unknown_active_count: 0,
        state_disagreement_count: 0,
        resolution_duration: {
          average_seconds: null,
          qualifying_count: 0,
          contributing_count: 0,
        },
      }),
    );
  }
  if (path.includes("/problems/resolution/longest")) {
    return Promise.resolve(
      jsonResponse({ applied_range: APPLIED, axis: AXIS, problems: [], excluded_count: 12 }),
    );
  }
  if (path.includes("/problems/open/longest")) {
    return Promise.resolve(
      jsonResponse({
        captured_at: "2026-08-28T10:00:00+03:00",
        problems: [],
        missing_opened_at_count: 0,
        invalid_future_opened_at_count: 0,
      }),
    );
  }
  return Promise.resolve(jsonResponse({}));
}

function recordCalls(): string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes("/problems/records"));
}

describe("the request a NULL bar makes", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(routeFetch));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("asks for the null bucket rather than omitting the filter", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await screen.findByRole("region", { name: "בעיות לפי צוות" });

    await userEvent.click(await screen.findByRole("button", { name: "הצג בעיות: ללא צוות" }));

    await waitFor(() => expect(recordCalls().length).toBeGreaterThan(0));
    const asked = recordCalls().at(-1) as string;
    expect(asked).toContain("team_null=true");
    // The bug, named: omitting the value is how the page says "do not filter".
    expect(asked).not.toMatch(/[?&]team_id=/);
  });

  it("asks for a named group by its identity", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await screen.findByRole("region", { name: "בעיות לפי צוות" });

    await userEvent.click(
      await screen.findByRole("button", { name: `הצג בעיות: צוות לא ממופה · aaaaaaaa` }),
    );

    await waitFor(() => expect(recordCalls().length).toBeGreaterThan(0));
    const asked = recordCalls().at(-1) as string;
    expect(asked).toContain(`team_id=${TEAM_ID}`);
    expect(asked).not.toContain("team_null");
  });

  it("asks for the null service bucket", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await screen.findByRole("region", { name: "בעיות לפי שירות" });

    await userEvent.click(await screen.findByRole("button", { name: "הצג בעיות: ללא שירות" }));

    await waitFor(() => expect(recordCalls().length).toBeGreaterThan(0));
    expect(recordCalls().at(-1)).toContain("service_null=true");
  });

  it("asks for the null state bucket", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await screen.findByRole("region", { name: "בעיות לפי מצב" });

    await userEvent.click(await screen.findByRole("button", { name: "הצג בעיות: מצב לא ידוע" }));

    await waitFor(() => expect(recordCalls().length).toBeGreaterThan(0));
    expect(recordCalls().at(-1)).toContain("state_null=true");
  });

  it("makes a fresh request when the reader switches buckets", async () => {
    // The cache-key half. Serving the previous answer would put the wrong
    // list under the new heading with no request to show for it.
    renderWithProviders(<App />, { route: ROUTE });
    await screen.findByRole("region", { name: "בעיות לפי צוות" });

    await userEvent.click(
      await screen.findByRole("button", { name: `הצג בעיות: צוות לא ממופה · aaaaaaaa` }),
    );
    await waitFor(() => expect(recordCalls().length).toBe(1));

    await userEvent.click(await screen.findByRole("button", { name: "הצג בעיות: ללא צוות" }));

    await waitFor(() => expect(recordCalls().length).toBe(2));
    expect(recordCalls()[0]).toContain(`team_id=${TEAM_ID}`);
    expect(recordCalls()[1]).toContain("team_null=true");
  });

  it("says which bucket the list belongs to", async () => {
    renderWithProviders(<App />, { route: ROUTE });
    await screen.findByRole("region", { name: "בעיות לפי צוות" });

    await userEvent.click(await screen.findByRole("button", { name: "הצג בעיות: ללא צוות" }));

    const panel = await screen.findByRole("region", { name: "בעיות: ללא צוות" });
    expect(within(panel).getByText("אין בעיות בקטגוריה זו בטווח שנבחר.")).toBeInTheDocument();
  });
});

describe("the cache key", () => {
  it("gives the three states three different tokens", () => {
    expect(narrowingKey(ANY_VALUE)).toBe("any");
    expect(narrowingKey(NULL_BUCKET)).toBe("null");
    expect(narrowingKey(only("abc"))).toBe("value:abc");
  });

  it("never lets the null bucket share a token with no-filter", () => {
    // Stated on its own because these two being equal *is* CV-16-001.
    expect(narrowingKey(NULL_BUCKET)).not.toBe(narrowingKey(ANY_VALUE));
  });

  it("gives two values two tokens", () => {
    expect(narrowingKey(only("abc"))).not.toBe(narrowingKey(only("def")));
  });
});
