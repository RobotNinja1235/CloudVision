/**
 * The scale under a chart: round numbers, counted in round steps.
 */

/** Steps a person would count in, within one decade. */
const STEPS = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8];

/**
 * An axis that ends on a round number and counts in round steps: 0, 30, 60, 90, 120.
 *
 * Recharts' own bound is "nice" only to the decimal, and with room added for the value label it
 * produced 0, 35, 70, 105, 132. This picks the smallest round step that reaches the longest bar
 * (and a little past it, for the label) in four intervals, or five when four will not do.
 */
export function niceAxis(max: number): { max: number; ticks: number[] } {
  if (!(max > 0)) return { max: 1, ticks: [0, 1] };
  const target = max * 1.05;
  const base = 10 ** Math.floor(Math.log10(target / 8) - 1);
  for (const limit of [4, 5, 6]) {
    for (let decade = 0; decade < 6; decade += 1) {
      for (const multiple of STEPS) {
        const step = multiple * base * 10 ** decade;
        const intervals = Math.ceil(target / step);
        if (intervals <= limit) {
          return {
            max: Number((step * intervals).toFixed(6)),
            ticks: Array.from({ length: intervals + 1 }, (_, index) =>
              Number((index * step).toFixed(6)),
            ),
          };
        }
      }
    }
  }
  return { max, ticks: [0, max] };
}
