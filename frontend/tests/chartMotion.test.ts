/**
 * Chart entrance animation, and the preference that switches it off.
 *
 * Asserted at the decision rather than through a rendered chart: Recharts
 * animates on a timer inside an SVG that jsdom does not lay out, so a test
 * that watched the bars would be testing jsdom. What can be checked — and what
 * actually broke in practice — is whether the props the charts pass along
 * honour the reader's stated preference.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import { CHART_ANIMATION_MS, chartMotion, prefersReducedMotion } from "@/features/analytics/motion";

/** Answer the reduced-motion query one way, and every other query the other. */
function statePreference(reduced: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: query.includes("prefers-reduced-motion") ? reduced : false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("when the reader has asked for less motion", () => {
  it("switches the animation off", () => {
    statePreference(true);

    expect(chartMotion().isAnimationActive).toBe(false);
  });

  it("takes the duration to zero as well as the flag", () => {
    // A disabled animation that still declares half a second is half a second
    // of nothing happening on some Recharts paths.
    statePreference(true);

    expect(chartMotion().animationDuration).toBe(0);
  });

  it("reports the preference directly", () => {
    statePreference(true);

    expect(prefersReducedMotion()).toBe(true);
  });
});

describe("when the reader has not", () => {
  it("animates", () => {
    statePreference(false);

    expect(chartMotion().isAnimationActive).toBe(true);
  });

  it("uses the shared duration", () => {
    statePreference(false);

    expect(chartMotion().animationDuration).toBe(CHART_ANIMATION_MS);
  });

  it("eases out, so the bar settles rather than stopping dead", () => {
    statePreference(false);

    expect(chartMotion().animationEasing).toBe("ease-out");
  });
});

describe("when the browser cannot say", () => {
  it("does not crash", () => {
    vi.stubGlobal("matchMedia", undefined);

    expect(() => chartMotion()).not.toThrow();
  });

  it("treats the preference as unstated rather than as reduced", () => {
    vi.stubGlobal("matchMedia", undefined);

    expect(prefersReducedMotion()).toBe(false);
  });
});

describe("what the animation is allowed to touch", () => {
  it("never carries a value of its own", () => {
    // The whole surface, listed. Anything else here would be a chance for the
    // transition to state a number the data does not contain.
    statePreference(false);

    expect(Object.keys(chartMotion()).sort()).toEqual([
      "animationDuration",
      "animationEasing",
      "isAnimationActive",
    ]);
  });
});
