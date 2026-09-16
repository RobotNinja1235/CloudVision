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
    /**
     * The owner-approved artwork, and only it.
     *
     * Phase 16.1 compared against two references because the page *approximated*
     * a design with stacked gradients, and the pair bracketed how much the
     * approximation was allowed to differ. Phase 17.1 paints the file itself, so
     * there is nothing to bracket: the page either renders this artwork or it
     * does not. `page-ai2.png` and `background-ai2.png` describe the previous
     * design and would now fail a correct page.
     */
    references: ["new-background-ai.png"],
    /**
     * Sample the reference the way the page draws it.
     *
     * The artwork is 1344x752 and the viewport is 1449x1086, so `cover` scales
     * by height and crops the sides. Without this the check would read fraction
     * 0.988 of the *file* and compare it to fraction 0.988 of the *page*, which
     * are different parts of the picture.
     */
    fit: "cover",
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
     * Re-derived in Phase 17.1 from the new artwork's own measured pixels, not
     * carried over: the previous set encoded a blue-footed design and three of
     * its four assertions describe colours this artwork does not contain. What
     * is preserved is their *purpose* - each still fails for the states that
     * actually went wrong before: a centre drained to pale grey-lavender, a foot
     * gone white, a crown that lost its warmth.
     *
     * Measured on `new-background-ai.png` under `cover` at this viewport:
     *   warm-upper-right rgb(253,207,155)  pane-centre     rgb(238,149,157)
     *   pane-mid-left    rgb(201,117,162)  lower-band      rgb(111, 75,150)
     *   right-gutter-low rgb(118, 71,142)  below-dock      rgb( 47, 43,129)
     */
    assertions: [
      {
        id: "centre-is-warm-not-pale",
        describe: "the pane centre keeps its warm pink, not a pale lavender",
        /**
         * Warmth rather than luminance. The old rule capped centre luminance at
         * 165 because the washed-out build measured 197; this artwork's centre
         * is a bright warm pink at 168, so the same cap would fail a correct
         * page. What separates the two is hue, not brightness: the artwork
         * measures r-b = +81 and the washed-out build measured r-b = -38.
         */
        check: ({ points }) => {
          const [r, g, b] = points["pane-centre"];
          return (
            r - b >= 30 ||
            `pane centre rgb(${r},${g},${b}) has lost its warmth ` +
              `(needs r-b >= 30, artwork measures +81, the washed-out build measured -38)`
          );
        },
      },
      {
        id: "lower-region-stays-deep",
        describe: "the lower region stays deep, not near-white",
        /** Unchanged threshold: the artwork measures 88, 86 and 50 against it. */
        check: ({ points, luminance }) => {
          const bad = ["lower-band", "right-gutter-low", "below-dock"].filter(
            (p) => luminance(points[p]) > 150,
          );
          return bad.length === 0 || `lower points are too light: ${bad.join(", ")}`;
        },
      },
      {
        id: "deep-indigo-foot",
        describe: "the foot of the pane keeps its deep indigo",
        /**
         * The artwork's foot is rgb(47,43,129) - indigo, not the previous
         * design's royal blue rgb(0,58,178). The bounds are set around what is
         * there, and a white or pale foot still fails every one of them.
         */
        check: ({ points, luminance }) => {
          const [r, g, b] = points["below-dock"];
          return (
            (b - r >= 50 && b >= 100 && r <= 90 && luminance([r, g, b]) <= 90) ||
            `foot rgb(${r},${g},${b}) is not a deep indigo ` +
              `(needs b-r >= 50, b >= 100, r <= 90, luminance <= 90)`
          );
        },
      },
      {
        id: "warm-crown-survives",
        describe: "the upper-right stays warm",
        check: ({ points }) => {
          const [r, g, b] = points["warm-upper-right"];
          return r > b || `upper-right rgb(${r},${g},${b}) is not warm (needs r > b)`;
        },
      },
      {
        id: "the-page-runs-warm-to-deep",
        describe: "the crown is far lighter than the foot",
        /**
         * The artwork's defining structure: warm and bright at the top, deep and
         * cool at the bottom. Measured span is 213 - 50 = 163. A flat fill, a
         * missing image or an inverted one all fail this even if every point
         * happens to land inside its own envelope.
         */
        check: ({ points, luminance }) => {
          const top = luminance(points["warm-upper-right"]);
          const foot = luminance(points["below-dock"]);
          return (
            top - foot >= 90 ||
            `crown ${top} is not meaningfully lighter than foot ${foot} ` +
              `(needs a span of 90, artwork measures 163)`
          );
        },
      },
    ],
  },
  {
    name: "changes",
    path: "/statistics/changes",
    root: ".all-dashboards-and-big-project",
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
