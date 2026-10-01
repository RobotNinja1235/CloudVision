/**
 * How the dashboards' charts enter.
 *
 * Every chart in the product animates from its baseline on first paint and on
 * a meaningful data change. Recharts grows a bar from the axis and reveals a
 * line along it, and at no point does it render a *number* that is not the
 * final one: the value labels, the tooltips and the accessible data table each
 * chart ships beside it all read from the same data throughout. The motion is
 * the only thing in transition.
 *
 * **The charts always animate.** This module used to follow the operating
 * system's "reduce motion" setting, and on a Windows machine with "Show
 * animations in Windows" turned off - which reports "reduce" to every browser -
 * that meant the product's animations never ran for the person who owns it,
 * with nothing on screen to say why. They asked for the animations to simply
 * run, with no switch to find, so they do.
 *
 * The decision is still made in one place and read at call time rather than
 * through a hook: fourteen chart components spread the result, and the day the
 * product needs a setting again it is one function to change rather than
 * fourteen components to remember.
 */

/** How long a chart's entrance takes. */
export const CHART_ANIMATION_MS = 520;

export interface ChartMotion {
  isAnimationActive: boolean;
  animationDuration: number;
  animationEasing: "ease-out";
}

/** The animation props a Recharts series should carry. */
export function chartMotion(): ChartMotion {
  return {
    isAnimationActive: true,
    animationDuration: CHART_ANIMATION_MS,
    animationEasing: "ease-out",
  };
}
