/**
 * What happens between mounting and learning the configured timezone.
 *
 * There is a real window here: the shell renders before `/api/ui-config`
 * answers, so the first paint uses the product fallback. Presets recompute
 * when the authoritative zone arrives because they are derived on every
 * render - but the custom dates are *state*, initialised once, and state does
 * not recompute on its own.
 *
 * That gap is only visible when the two zones are on different local calendar
 * dates, which is exactly why the instant below is chosen so they are:
 * 09:30 UTC is the afternoon of 12 August in Jerusalem and still the evening
 * of the 11th in Honolulu.
 *
 * The second half of the contract matters just as much. Reconciling untouched
 * defaults is correct; reconciling a date the user typed is data loss. So the
 * provider tracks whether the value was edited rather than comparing it to
 * whatever it would have generated.
 */

import { QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";
import { zoneLabel } from "@/features/time-range/zoneLabel";
import { useTimeRange } from "@/features/time-range/timeRangeState";

import { createTestQueryClient, jsonResponse } from "./testUtils";

/** 12 August 2026, 09:30 UTC: the 12th in Jerusalem, the 11th in Honolulu. */
const NOW = Date.UTC(2026, 7, 12, 9, 30);

const JERUSALEM_DATE = "2026-08-12";
const HONOLULU_DATE = "2026-08-11";

/** Lets a test decide exactly when `/api/ui-config` answers. */
function deferredConfig() {
  let resolveWith: (body: unknown) => void = () => {};
  let rejectWith: (error: Error) => void = () => {};
  const pending = new Promise<Response>((resolve, reject) => {
    resolveWith = (body) => resolve(jsonResponse(body));
    rejectWith = reject;
  });
  return { pending, resolveWith, rejectWith };
}

function Probe() {
  const { custom, timezone } = useTimeRange();
  // The query status gives every test a deterministic settle point. Without
  // one, a case asserting that the zone *stays* on the fallback would pass
  // simply because the response had not been processed yet - proving nothing.
  const { status } = useUiConfig();
  return (
    <div>
      <span data-testid="config-status">{status}</span>
      <span data-testid="zone">{timezone}</span>
      <span data-testid="start">{custom.start}</span>
      <span data-testid="end">{custom.end}</span>
    </div>
  );
}

/** Wait until the UI-config request has succeeded or failed. */
async function configSettled() {
  await waitFor(() => expect(screen.getByTestId("config-status").textContent).not.toBe("pending"));
}

function renderProvider() {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TimeRangeProvider now={NOW}>
        <TimeRangeSelector />
        <Probe />
      </TimeRangeProvider>
    </QueryClientProvider>,
  );
}

const start = () => screen.getByTestId("start").textContent;
const end = () => screen.getByTestId("end").textContent;
const zone = () => screen.getByTestId("zone").textContent;

describe("timezone arriving after the first render", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("starts on the product fallback while the config is still loading", () => {
    const { pending } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();

    expect(zone()).toBe(FALLBACK_TIMEZONE);
    expect(start()).toBe(JERUSALEM_DATE);
  });

  it("reconciles untouched custom defaults to the authoritative timezone", async () => {
    // The defect: defaults initialised under the fallback and never revisited,
    // leaving the custom range anchored to a day the application is not on.
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();
    expect(start()).toBe(JERUSALEM_DATE);

    resolveWith({ timezone: "Pacific/Honolulu" });
    await configSettled();

    expect(zone()).toBe("Pacific/Honolulu");
    expect(start()).toBe(HONOLULU_DATE);
    expect(end()).toBe(HONOLULU_DATE);
  });

  it("preserves dates the user edited before the config arrived", async () => {
    // Reconciliation must not become "overwrite whatever is there". A date
    // someone typed is not a default, and losing it would be worse than the
    // bug being fixed.
    const user = userEvent.setup();
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
    await user.clear(screen.getByLabelText("מתאריך"));
    await user.type(screen.getByLabelText("מתאריך"), "2026-01-05");

    resolveWith({ timezone: "Pacific/Honolulu" });
    await configSettled();

    expect(zone()).toBe("Pacific/Honolulu");
    expect(start()).toBe("2026-01-05");
  });

  it("treats an edit to either date as an edit to the selection", async () => {
    const user = userEvent.setup();
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
    await user.clear(screen.getByLabelText("עד תאריך"));
    await user.type(screen.getByLabelText("עד תאריך"), "2026-09-30");

    resolveWith({ timezone: "Pacific/Honolulu" });
    await configSettled();

    // The end was edited, so neither date is a default any more.
    expect(end()).toBe("2026-09-30");
    expect(start()).toBe(JERUSALEM_DATE);
  });

  it("recomputes presets for the authoritative timezone too", async () => {
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();

    resolveWith({ timezone: "Pacific/Honolulu" });
    await configSettled();

    // Scoped to the selector's applied-window line: the probe also prints the
    // zone, and finding it there would say nothing about the filter.
    expect(
      screen.getByText(zoneLabel("Pacific/Honolulu"), { selector: ".time-range__zone" }),
    ).toBeInTheDocument();
  });

  it("does not reconcile when the timezone never changes", async () => {
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();

    resolveWith({ timezone: FALLBACK_TIMEZONE });
    await configSettled();

    expect(start()).toBe(JERUSALEM_DATE);
  });
});

describe("when the configuration cannot be read", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("keeps working on the product fallback when the request fails", async () => {
    // A small configuration request failing must not take the product down,
    // and must not quietly hand authority to the browser's zone.
    vi.mocked(fetch).mockRejectedValue(new TypeError("Failed to fetch"));

    renderProvider();
    await configSettled();

    expect(zone()).toBe(FALLBACK_TIMEZONE);
    expect(start()).toBe(JERUSALEM_DATE);
  });

  it("ignores a timezone the platform cannot resolve", async () => {
    // Defence against contract drift. The backend validates this, but one bad
    // response must not reach Intl and throw a RangeError that unmounts the
    // whole shell.
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();

    resolveWith({ timezone: "Mars/Olympus" });
    await configSettled();

    expect(zone()).toBe(FALLBACK_TIMEZONE);
    expect(start()).toBe(JERUSALEM_DATE);
  });

  it("ignores a response with no timezone at all", async () => {
    const { pending, resolveWith } = deferredConfig();
    vi.mocked(fetch).mockReturnValue(pending);

    renderProvider();

    resolveWith({});
    await configSettled();

    expect(zone()).toBe(FALLBACK_TIMEZONE);
  });

  it("is a fixed product constant, not the host's zone", async () => {
    /*
     * Host-independent by construction. Asserting `!== hostZone` proves
     * nothing on a machine whose zone already matches the fallback - which is
     * exactly the machine this was first written on. So the host zone is
     * stubbed to something else and the module re-imported: if the constant
     * were derived from the browser it would come back as the stub.
     */
    const spy = vi
      .spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions")
      .mockReturnValue({ timeZone: "America/New_York" } as Intl.ResolvedDateTimeFormatOptions);
    try {
      vi.resetModules();
      const reloaded = await import("@/api/uiConfig");
      expect(reloaded.FALLBACK_TIMEZONE).toBe("Asia/Jerusalem");
    } finally {
      spy.mockRestore();
      vi.resetModules();
    }
  });

  it("never substitutes the browser timezone", async () => {
    // The host running these tests is in some zone. Whatever it is, it must
    // not become the application's answer.
    const hostZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    vi.mocked(fetch).mockRejectedValue(new TypeError("Failed to fetch"));

    renderProvider();
    await configSettled();

    if (hostZone !== FALLBACK_TIMEZONE) {
      expect(zone()).not.toBe(hostZone);
    }
    expect(zone()).toBe(FALLBACK_TIMEZONE);
  });
});

/**
 * The clock snapshot.
 *
 * `last_week` and `last_month` end at `now`, so the resolved window is only as
 * stable as the instant it came from - and `range.from`/`range.to` are the
 * dashboard query keys. A reading taken during render would give every render
 * a different key and refetch every panel on the page, for ever.
 *
 * The reading is therefore held, and refreshed when the user asks a new
 * question. These tests use the real clock rather than the injected one,
 * because the injected `now` is exactly the mechanism under test.
 */
describe("the resolved window between renders", () => {
  function Window() {
    const { range, setPreset } = useTimeRange();
    const [, force] = useState(0);
    return (
      <div>
        <span data-testid="from">{range?.from}</span>
        <span data-testid="to">{range?.to}</span>
        <button type="button" onClick={() => force((n) => n + 1)}>
          render
        </button>
        <button type="button" onClick={() => setPreset("last_month")}>
          switch
        </button>
      </div>
    );
  }

  function renderWindow() {
    return render(
      <QueryClientProvider client={createTestQueryClient()}>
        <TimeRangeProvider timezone={FALLBACK_TIMEZONE}>
          <Window />
        </TimeRangeProvider>
      </QueryClientProvider>,
    );
  }

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ timezone: FALLBACK_TIMEZONE })),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("does not move when the component merely re-renders", async () => {
    const user = userEvent.setup();
    renderWindow();
    const before = {
      from: screen.getByTestId("from").textContent,
      to: screen.getByTestId("to").textContent,
    };

    await user.click(screen.getByRole("button", { name: "render" }));
    await user.click(screen.getByRole("button", { name: "render" }));

    expect(screen.getByTestId("from").textContent).toBe(before.from);
    expect(screen.getByTestId("to").textContent).toBe(before.to);
  });

  it("takes a fresh reading when the selection changes", async () => {
    // A new preset is a new question. Answering it against a clock reading
    // from whenever the page was opened would quietly narrow the window by
    // however long the tab had been sitting there.
    const user = userEvent.setup();
    renderWindow();
    const clickedAt = Date.now();

    await user.click(screen.getByRole("button", { name: "switch" }));

    // The default is a day-aligned window; the rolling one it is switched to ends at
    // the reading taken for the new question, which cannot be older than the click.
    const after = screen.getByTestId("to").textContent;
    expect(Date.parse(after as string)).toBeGreaterThanOrEqual(clickedAt);
    // And the new window is the rolling thirty days, ending at that reading.
    const from = Date.parse(screen.getByTestId("from").textContent as string);
    expect(Date.parse(after as string) - from).toBe(30 * 24 * 60 * 60 * 1000);
  });
});
