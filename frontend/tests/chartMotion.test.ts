/**
 * Chart entrance animation, and the decision that it always runs.
 *
 * Asserted at the decision rather than through a rendered chart: Recharts
 * animates on a timer inside an SVG that jsdom does not lay out, so a test that
 * watched the bars would be testing jsdom. What can be checked - and what
 * actually broke in practice - is the props the charts pass along.
 *
 * The product used to follow the operating system's "reduce motion" setting. On
 * a Windows machine with animations turned off that setting is on for every
 * browser, so the animations never ran for the person who owns the product and
 * nothing on screen said why. They asked for the animations to simply run, with
 * no switch to find; these tests are what keeps that true.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import { CHART_ANIMATION_MS, chartMotion } from "@/features/analytics/motion";

/** A browser whose system setting asks for less motion, and nothing else. */
function systemAsksForLessMotion() {
  const matchMedia = vi.fn((query: string) => ({
    matches: query.includes("prefers-reduced-motion"),
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.stubGlobal("matchMedia", matchMedia);
  return matchMedia;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the charts' entrance", () => {
  it("animates", () => {
    expect(chartMotion().isAnimationActive).toBe(true);
  });

  it("uses the shared duration", () => {
    expect(chartMotion().animationDuration).toBe(CHART_ANIMATION_MS);
  });

  it("eases out, so the bar settles rather than stopping dead", () => {
    expect(chartMotion().animationEasing).toBe("ease-out");
  });
});

describe("when the operating system asks for less motion", () => {
  it("animates anyway", () => {
    systemAsksForLessMotion();

    expect(chartMotion().isAnimationActive).toBe(true);
    expect(chartMotion().animationDuration).toBe(CHART_ANIMATION_MS);
  });

  it("does not even ask", () => {
    const matchMedia = systemAsksForLessMotion();

    chartMotion();

    expect(matchMedia).not.toHaveBeenCalled();
  });
});

describe("when the browser cannot say", () => {
  it("does not crash", () => {
    vi.stubGlobal("matchMedia", undefined);

    expect(() => chartMotion()).not.toThrow();
  });
});

describe("what the animation is allowed to touch", () => {
  it("never carries a value of its own", () => {
    // The whole surface, listed. Anything else here would be a chance for the
    // transition to state a number the data does not contain.
    expect(Object.keys(chartMotion()).sort()).toEqual([
      "animationDuration",
      "animationEasing",
      "isAnimationActive",
    ]);
  });
});
