/**
 * What "the background matches the reference" means, as numbers.
 *
 * Kept apart from the runner so the contract can be read - and reviewed -
 * without wading through CDP plumbing, and so a future test can import it.
 *
 * The points are fractions of the viewport at `VIEWPORT`, chosen to land on
 * *exposed background* in both the live page and the golden reference: page
 * gutters, and the band between the transcript and the dock. A point that
 * drifts onto a card measures the card, which is how a visual check comes to
 * pass while the page is visibly wrong.
 */

/** The viewport both the references and the live pages are compared at. */
export const VIEWPORT = { width: 1449, height: 1086 };

/**
 * How far a channel may sit outside the envelope the two references span.
 *
 * Generous on purpose. The goal is not pixel equality - the references were
 * produced at a different content width and the cards do not fall in the same
 * places - it is to catch a background that has drifted to a different colour
 * or drained of colour entirely. 45/255 is about 18%: wide enough that a
 * deliberate design nudge does not fail, narrow enough that the washed-out
 * implementation this guard was written for fails on six points at once.
 */
export const TOLERANCE = 45;

export const PAGES = [
  {
    name: "ai",
    path: "/ai",
    /** The element whose background is under test; absence is a hard failure. */
    root: ".page--ai",
    references: ["page-ai2.png", "background-ai2.png"],
    points: {
      "warm-upper-right": [0.988, 0.11],
      "pane-mid-left": [0.25, 0.5],
      "pane-centre": [0.5, 0.5],
      "lower-band": [0.5, 0.78],
      "right-gutter-low": [0.965, 0.8],
      "below-dock": [0.5, 0.99],
    },
    /**
     * The failures that are worth naming, rather than leaving to the envelope.
     *
     * Each was a real state of this page: a centre that had gone pale
     * grey-lavender, a foot that had gone white, and a top-right that had lost
     * the warm corner entirely.
     */
    assertions: [
      {
        id: "centre-is-not-pale",
        describe: "the pane centre is saturated, not pale grey-lavender",
        check: ({ points, luminance }) =>
          luminance(points["pane-centre"]) <= 165 ||
          `pane centre luminance ${luminance(points["pane-centre"])} > 165 (was 197 when washed out)`,
      },
      {
        id: "lower-region-is-blue",
        describe: "the lower region is a real blue, not near-white",
        check: ({ points, luminance }) => {
          const bad = ["lower-band", "right-gutter-low", "below-dock"].filter(
            (p) => luminance(points[p]) > 150,
          );
          return bad.length === 0 || `lower points are too light: ${bad.join(", ")}`;
        },
      },
      {
        id: "deep-blue-foot",
        describe: "the foot of the pane keeps its deep blue",
        check: ({ points }) => {
          const [r, g, b] = points["below-dock"];
          return (
            (b - r >= 90 && b >= 140 && r <= 110) ||
            `foot rgb(${r},${g},${b}) is not a deep blue (needs b-r >= 90, b >= 140, r <= 110)`
          );
        },
      },
      {
        id: "warm-corner-survives",
        describe: "the upper-right corner is warm",
        check: ({ points }) => {
          const [r, g, b] = points["warm-upper-right"];
          return r > b || `upper-right rgb(${r},${g},${b}) is not warm (needs r > b)`;
        },
      },
    ],
  },
  {
    name: "changes",
    path: "/statistics/changes",
    root: ".change-dashboard",
    references: ["page-changes2.png", "background-changes2.png"],
    points: {
      "outer-left-upper": [0.012, 0.22],
      "outer-left-mid": [0.012, 0.5],
      "outer-right-mid": [0.988, 0.5],
      "outer-left-low": [0.012, 0.8],
      "outer-right-low": [0.988, 0.8],
    },
    assertions: [
      {
        id: "halo-exists",
        describe: "the outer gutters carry a visible blue halo",
        check: ({ points }) => {
          // Blueness, as the gap between the blue and red channels. The
          // washed-out build measured 11 here; the reference measures 80-176.
          const weak = Object.entries(points)
            .filter(([, [r, , b]]) => b - r < 40)
            .map(([name, rgb]) => `${name} rgb(${rgb})`);
          return (
            weak.length === 0 ||
            `these gutters have no halo (blue minus red < 40):\n      ${weak.join("\n      ")}`
          );
        },
      },
      {
        id: "gutters-are-not-white",
        describe: "the outer gutters are not near-white",
        check: ({ points, luminance }) => {
          const white = Object.entries(points)
            .filter(([, rgb]) => luminance(rgb) > 232)
            .map(([name, rgb]) => `${name} rgb(${rgb})`);
          return (
            white.length === 0 ||
            `these gutters are effectively white:\n      ${white.join("\n      ")}`
          );
        },
      },
      {
        id: "lower-outer-is-stronger",
        describe: "the halo deepens toward the lower edge",
        check: ({ points, luminance }) =>
          luminance(points["outer-left-low"]) < luminance(points["outer-left-upper"]) ||
          `lower-left (${luminance(points["outer-left-low"])}) is not deeper than upper-left (${luminance(points["outer-left-upper"])})`,
      },
    ],
  },
];

/** Rec. 709 luminance, the same measure the review reported. */
export function luminance([r, g, b]) {
  return Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b);
}

/** HSL saturation, as a percentage. */
export function saturation([r, g, b]) {
  const mx = Math.max(r, g, b) / 255;
  const mn = Math.min(r, g, b) / 255;
  const l = (mx + mn) / 2;
  const d = mx - mn;
  return Math.round((d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1))) * 100);
}

/**
 * Whether a sampled colour sits inside what the two references allow.
 *
 * The envelope is per channel: the span between the two reference values,
 * widened by `TOLERANCE`. Two references rather than one because they disagree
 * deliberately - the full page shows the wash under the real cards, the
 * background-only asset shows it undiluted - and anything between them is
 * faithful to both.
 */
export function envelopeFailure(live, references) {
  const labels = ["r", "g", "b"];
  const outside = [];
  for (let i = 0; i < 3; i += 1) {
    const values = references.map((ref) => ref[i]);
    const low = Math.min(...values) - TOLERANCE;
    const high = Math.max(...values) + TOLERANCE;
    if (live[i] < low || live[i] > high) {
      outside.push(`${labels[i]}=${live[i]} outside [${Math.max(0, low)}, ${Math.min(255, high)}]`);
    }
  }
  return outside.length ? outside.join(", ") : null;
}
