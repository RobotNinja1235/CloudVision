/**
 * How the dashboards' charts enter, and when they must not.
 *
 * Every chart in the product animates from its baseline on first paint and on
 * a meaningful data change. Recharts grows a bar from the axis and reveals a
 * line along it, and at no point does it render a *number* that is not the
 * final one: the value labels, the tooltips and the accessible data table each
 * chart ships beside it all read from the same data throughout. The motion is
 * the only thing in transition.
 *
 * **Reduced motion is honoured from one place.** Four dashboards animate, and
 * a preference respected by three of them is not respected. The decision lives
 * here; the charts spread the result.
 *
 * Read at call time rather than through a hook. The alternative was a hook in
 * each of fourteen chart components, and a preference that one of them forgot
 * to consult is exactly the failure this module exists to prevent. The cost is
 * that a preference changed mid-session takes effect on the next render rather
 * than immediately — and any data change, filter change or navigation causes
 * one.
 */

const QUERY = "(prefers-reduced-motion: reduce)";

/** How long a chart's entrance takes when it is allowed to have one. */
export const CHART_ANIMATION_MS = 520;

/**
 * Whether this reader has asked for less motion.
 *
 * Defaults to *not* reduced when the browser cannot answer, which matches
 * every other product surface: `matchMedia` is absent only in environments
 * that are not painting to a screen at all.
 */
export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia(QUERY).matches;
}

export interface ChartMotion {
  isAnimationActive: boolean;
  animationDuration: number;
  animationEasing: "ease-out";
}

/**
 * The animation props a Recharts series should carry.
 *
 * The duration drops to zero as well as the flag, rather than only the flag:
 * a disabled animation that still declares half a second is half a second of
 * nothing happening on some Recharts code paths.
 */
export function chartMotion(): ChartMotion {
  const reduced = prefersReducedMotion();
  return {
    isAnimationActive: !reduced,
    animationDuration: reduced ? 0 : CHART_ANIMATION_MS,
    animationEasing: "ease-out",
  };
}
