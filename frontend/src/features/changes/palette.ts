/**
 * The activity-classification palette, keyed by category name.
 *
 * Its own module rather than a constant inside the chart file, so it can be
 * asserted directly without exporting a non-component from a component module.
 *
 * **The name is the identity, not the position.** A category's colour is
 * looked up by its Hebrew label, so a category keeps the same colour whether
 * it is first or last in the API's response, whether a team filter drops
 * three categories from the population, or whether next month's data brings
 * a category back that this month's did not have. The previous version keyed
 * colour by array index - `TYPE_COLOURS[index]` - which meant the *set* of
 * categories present, not the category itself, decided the colour: filter to
 * a team that happens not to have used `שדרוג` this month, and `גיבוי ושחזור`
 * silently inherits the colour `שדרוג` had a moment ago.
 *
 * **The seven categories, inspected from the source rather than guessed.**
 * `db_change_type` is CloudVision's own seven-value ChangeForge taxonomy -
 * see `app/services/change_classification/taxonomy.py` on the backend, the
 * single place that vocabulary is declared closed. It is not ServiceNow's raw
 * `u_type` field (`תיאום פעילות יחידתי` / `פעילות מתפרצת` / `נוהל תקלה`), which
 * is a different dimension this chart has never drawn from - see
 * `types_by_team()`'s own note that it reads `db_change_type`, "never
 * `u_type`". A colour keyed to `נוהל תקלה` would be a colour this chart could
 * never show: nothing that dimension emits reaches here.
 *
 * `טיפול בתקלה` ("handling of a fault") is the real category that carries the
 * fault/incident meaning within this taxonomy, and is the one given the alert
 * red.
 *
 * **Fallback is free.** `effective_change_type()` coalesces an unclassified
 * activity to `תחזוקה` before this ever sees it, so there is no eighth,
 * "unclassified" bucket to colour - a fallback row is, by the time it reaches
 * this module, indistinguishable from a genuinely classified `תחזוקה`, and
 * correctly receives the same maintenance pink automatically.
 */

/**
 * The seven labels `db_change_type` can hold, exactly as
 * `app/services/change_classification/taxonomy.py` declares them. A union
 * rather than a plain `string`, so a typo in a colour key below is a
 * compile error instead of a silently-uncoloured category.
 */
export type ChangeType =
  "תחזוקה" | "שדרוג" | "גיבוי ושחזור" | "מיגרציה" | "גריטה" | "חידוש תעודות" | "טיפול בתקלה";

/** Every category the backend's ChangeForge taxonomy can produce. */
export const CHANGE_TYPES: readonly ChangeType[] = [
  "תחזוקה",
  "שדרוג",
  "גיבוי ושחזור",
  "מיגרציה",
  "גריטה",
  "חידוש תעודות",
  "טיפול בתקלה",
];

/**
 * The fixed name -> colour mapping.
 *
 * Each colour is a saturated-but-not-neon shade, chosen to read cleanly
 * against the white cards this chart sits in and to stay distinguishable from
 * every other entry at legend-swatch size and in a thin stacked-bar segment.
 */
export const TYPE_COLOURS_BY_TYPE: Readonly<Record<ChangeType, string>> = {
  תחזוקה: "#dfd400", // pink-600 - the default category; the most common colour in the chart
  שדרוג: "#8f4ffd", // violet-600
  "גיבוי ושחזור": "#11b44d", // green-600
  מיגרציה: "#1dd5d2", // cyan-600
  גריטה: "#ff9e2e", // amber-600 - "being retired"
  "חידוש תעודות": "#1052e2", // blue-600
  "טיפול בתקלה": "#e05353", // red-600 - the fault/incident category
};

/** A colour a genuinely unrecognised label gets, so a taxonomy drift is a visibly odd grey bar rather than a silently reused colour. */
const FALLBACK_COLOUR = "#6b7280"; // gray-500

/**
 * The colour for one category label.
 *
 * A plain object lookup would already do this, but going through a function
 * means an API label the seven-value taxonomy does not recognise renders
 * visibly (a neutral grey) instead of throwing or silently borrowing a
 * neighbour's colour - the taxonomy is declared closed on the backend, so
 * this should never fire, and if it ever does, the chart says so instead of
 * lying quietly.
 */
export function colourForType(label: string): string {
  return (TYPE_COLOURS_BY_TYPE as Record<string, string>)[label] ?? FALLBACK_COLOUR;
}

/**
 * Retained for the sequence that used to matter - `changeTypePalette.test.ts`
 * still needs one array of "every colour" to check for duplicates.
 * Order carries no meaning here; the mapping above is the source of truth.
 */
export const TYPE_COLOURS: readonly string[] = CHANGE_TYPES.map(
  (type) => TYPE_COLOURS_BY_TYPE[type],
);
