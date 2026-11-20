import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SyncHealth } from "@/api/syncHealth";
import { behindText } from "@/features/sync/behind";
import { SyncBanner } from "@/features/sync/SyncBanner";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The notice that the system is not synchronised (the owner, 2026-11-07).
 *
 * After an outage it has to say so, since when, how many rounds were missed, when the next round runs
 * and from where it will read - and say nothing while the data is current, where there is no ServiceNow,
 * or when it cannot find out.
 */

const NOW = "2026-11-07T15:00:00+00:00";

function health(overrides: Partial<SyncHealth> = {}): SyncHealth {
  return {
    state: "out_of_sync",
    generated_at: NOW,
    interval_minutes: 60,
    last_success_at: "2026-11-07T10:03:00+00:00",
    behind_minutes: 297,
    missed_rounds: 4,
    next_round_at: "2026-11-07T15:08:41+00:00",
    resumes_from: "2026-11-07T10:00:00+00:00",
    problems: [
      {
        source: "incident",
        freshness: "stale",
        last_success_at: "2026-11-07T10:03:00+00:00",
        last_status: "failed",
        last_error: "ServiceNow answered 503",
      },
      {
        source: "activity_children",
        freshness: "stale",
        last_success_at: "2026-11-07T10:05:00+00:00",
        last_status: null,
        last_error: null,
      },
    ],
    ...overrides,
  };
}

function serve(body: SyncHealth | Error): void {
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    if (url.includes("/ui-config")) {
      return jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
    }
    if (url.includes("/sync/health")) {
      return body instanceof Error ? jsonResponse({ detail: "no" }, 500) : jsonResponse(body);
    }
    return jsonResponse({});
  });
}

describe("the notice that the system is not synchronised", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("says nothing while the data is current", async () => {
    serve(health({ state: "ok", problems: [], missed_rounds: 0 }));
    renderWithProviders(<SyncBanner />);

    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());

    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("says nothing where there is no ServiceNow to be behind", async () => {
    serve(health({ state: "not_configured", problems: [], missed_rounds: 0 }));
    renderWithProviders(<SyncBanner />);

    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());

    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says nothing when it cannot find out", async () => {
    serve(new Error("down"));
    renderWithProviders(<SyncBanner />);

    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());

    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("after hours without a round it is an alert that names the gap and the catch-up", async () => {
    serve(health());
    renderWithProviders(<SyncBanner />);

    const banner = await screen.findByRole("alert", { name: "מצב הסנכרון עם ServiceNow" });

    expect(within(banner).getByText("המערכת לא מסונכרנת עם ServiceNow")).toBeInTheDocument();
    // Since when the data is current to, how long ago, and how many rounds did not complete.
    expect(banner.textContent).toContain("לפני 4 שעות");
    expect(banner.textContent).toContain("4 סבבים לא הושלמו");
    // What happens next: the next round, once, from where it stopped - nothing for the person to do.
    expect(banner.textContent).toContain("ימשוך את כל מה שהשתנה מאז");
    expect(banner.textContent).toContain("אין צורך לעשות דבר");
  });

  it("names the sources that are behind and the reason of a failure", async () => {
    serve(health());
    renderWithProviders(<SyncBanner />);

    const banner = await screen.findByRole("alert");

    const incident = within(banner).getByText(/incident/);
    expect(incident.closest("li")).toHaveAttribute("title", "ServiceNow answered 503");
    expect(incident.closest("li")?.textContent).toContain("נכשל");
    expect(within(banner).getByText(/מחזור הפעילויות/)).toBeInTheDocument();
  });

  it("is a quiet status, not an alert, while only one round is late", async () => {
    serve(
      health({
        state: "delayed",
        behind_minutes: 100,
        missed_rounds: 1,
        problems: [],
        resumes_from: null,
      }),
    );
    renderWithProviders(<SyncBanner />);

    const banner = await screen.findByRole("status", { name: "מצב הסנכרון עם ServiceNow" });

    expect(within(banner).getByText("הסנכרון עם ServiceNow מתעכב")).toBeInTheDocument();
    expect(banner.textContent).toContain("סבב אחד לא הושלם");
    expect(screen.queryByRole("alert")).toBeNull();
    // No position is known: it says so in words and does not make one up.
    expect(banner.textContent).toContain("מאז הסנכרון האחרון");
  });

  it("says that no synchronisation has completed yet", async () => {
    serve(
      health({
        state: "never_synced",
        last_success_at: null,
        behind_minutes: null,
        missed_rounds: 0,
        resumes_from: null,
        problems: [],
      }),
    );
    renderWithProviders(<SyncBanner />);

    expect(await screen.findByText("טרם הושלם סנכרון ראשון עם ServiceNow")).toBeInTheDocument();
  });
});

describe("how far behind is said", () => {
  it.each([
    [1, "דקה"],
    [45, "45 דקות"],
    [60, "שעה"],
    [120, "שעתיים"],
    [297, "4 שעות"],
    [3 * 24 * 60, "3 ימים"],
  ])("%i minutes is %s", (minutes, text) => {
    expect(behindText(minutes)).toBe(text);
  });
});
