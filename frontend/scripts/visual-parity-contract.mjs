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
 *
 * A page is held to golden images when its background is a picture (the
 * dashboards' blue halo) and to assertions alone when its background is a
 * decision about a surface (the AI page, a white working surface). An entry
 * with no `references` is checked by its assertions only.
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
     * No golden image, on purpose.
     *
     * Through Phase 17.1 this page was a wallpaper, and the gate compared its pixels with the
     * owner's artwork. The reference is now `page-ai3.png`: a populated conversation on a white
     * working surface. Most of that screenshot's pixels are *content* - a question, an answer, a
     * table - which no gate can reproduce without the data behind it, and the part that is the
     * design's own decision is the surface under the content. So this page is held to what the
     * reference says about the surface, as assertions, and not to the screenshot's pixels.
     *
     * The points are on exposed surface at `VIEWPORT` with the page empty - the greeting centred
     * in the pane - so a point cannot land on a card: the gutters either side of the reading
     * column, the strip above the greeting, the strip below the composer, and the history column
     * between its rows and the control at its foot.
     */
    references: [],
    points: {
      "main-gutter-left": [0.22, 0.5],
      "main-gutter-right": [0.965, 0.5],
      "main-crown": [0.6, 0.12],
      "main-foot": [0.6, 0.97],
      "sidebar-list": [0.06, 0.8],
    },
    /**
     * What the reference says about the surface, and the states it replaced.
     *
     * Each fails for something that actually happened: the wallpaper's pink-to-indigo wash
     * behind the text (the reason the page was hard to read), a glass panel that let the wash
     * through the history column, and a "calm" surface that drifted to grey or to a tint.
     */
    assertions: [
      {
        id: "the-conversation-sits-on-a-pale-wash",
        describe: "the pane around the conversation is the pale pastel background, never dark or saturated",
        check: ({ points, luminance }) => {
          const main = ["main-gutter-left", "main-gutter-right", "main-crown", "main-foot"];
          const dark = main.filter((name) => luminance(points[name]) < 225);
          return (
            dark.length === 0 ||
            `these points are too dark for the soft background: ${dark.map((n) => `${n} rgb(${points[n]})`).join(", ")}`
          );
        },
      },
      {
        id: "the-history-is-a-pale-solid-panel",
        describe: "the history column is a pale, nearly colourless panel",
        check: ({ points, luminance }) => {
          const [r, g, b] = points["sidebar-list"];
          const spread = Math.max(r, g, b) - Math.min(r, g, b);
          return (
            (luminance([r, g, b]) >= 238 && spread <= 14) ||
            `history rgb(${r},${g},${b}) is not a pale panel (needs luminance >= 238 and a channel spread <= 14)`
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
