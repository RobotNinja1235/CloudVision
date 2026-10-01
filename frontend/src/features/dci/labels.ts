import type {
  DciFamilyState,
  DciLineState,
  DciOutageEnd,
  DciPairReason,
  DciPairState,
  DciUnknownReason,
} from "@/types/dci";

/**
 * Every Hebrew word the DCI page uses for a backend state, in one place.
 *
 * The page never decides a state; it only names one. Keeping the names here
 * means a tile, a drawer row, a table cell and an accessible label cannot call
 * the same state two different things.
 *
 * The vocabulary is deliberately neither `תקלה` nor `בעיה`. Those two words
 * name ServiceNow Incidents and Problems everywhere else in the product, and a
 * circuit going down is neither - it is a `נפילה`, observed by monitoring.
 */

/**
 * Lines rarely fail, so what matters about a failure is how many of the same kind
 * are left to carry the traffic. That is the whole scale: `חלקי` (some are down,
 * and at least two remain), `בסיכון` (one remains - the next failure is an
 * outage) and `השבתה` (none remains). The last used to carry the generic word
 * for "critical"; an outage is what it is, so it is called one.
 */
export const PAIR_STATE_LABELS: Record<DciPairState, string> = {
  HEALTHY: "תקין",
  PARTIAL: "חלקי",
  AT_RISK: "בסיכון",
  CRITICAL: "השבתה",
  UNKNOWN: "לא ידוע",
};

/** Said under a state's name wherever there is room: what it means, not just its colour. */
export const PAIR_STATE_NOTES: Record<DciPairState, string> = {
  HEALTHY: "כל הקווים למעלה",
  PARTIAL: "קווים למטה, ונותרה יתירות",
  AT_RISK: "באחד הסוגים נותר קו פעיל אחד",
  CRITICAL: "באחד הסוגים אין קו פעיל",
  UNKNOWN: "אין עדות עדכנית",
};

/** Why the backend put a pair in its state. */
export const PAIR_REASON_LABELS: Record<DciPairReason, string> = {
  all_lines_up: "כל הקווים למעלה",
  family_partial: "חלק מהקווים למטה, ובכל סוג נותרו לפחות שני קווים פעילים",
  data_family_last_line: "נותר קו DATA פעיל אחד: עוד נפילה אחת היא השבתה",
  oob_family_last_line: "נותר קו OOB פעיל אחד: עוד נפילה אחת היא השבתה",
  all_families_last_line: "בכל סוג נותר קו פעיל אחד: עוד נפילה אחת היא השבתה",
  family_unresolved: "לחלק מהקווים אין מצב עדכני ודאי",
  data_family_down: "כל קווי ה-DATA למטה",
  oob_family_down: "כל קווי ה-OOB למטה",
  all_families_down: "כל הקווים למטה",
};

export const LINE_STATE_LABELS: Record<DciLineState, string> = {
  UP: "למעלה",
  DOWN: "למטה",
  UNKNOWN: "לא ידוע",
};

export const FAMILY_STATE_LABELS: Record<DciFamilyState, string> = {
  UP: "למעלה",
  DOWN: "למטה",
  PARTIAL: "חלקי",
  AT_RISK: "קו אחד פעיל",
  UNKNOWN: "לא ידוע",
  ABSENT: "אין קווים",
};

export const UNKNOWN_REASON_LABELS: Record<DciUnknownReason, string> = {
  no_observation: "אין עדיין תצפית על הקו",
  stale: "הדיווח האחרון ישן מסף העדכניות",
  // Said as a question to ask the source, not as a fact about it. Phase 19 maps
  // three different things to this one reason: a status value it does not
  // recognise, an explicit "unknown", and the two directions of one circuit
  // reporting different states at the same instant. The API does not say which,
  // and "the source reported unknown" read as the first when the cause that
  // actually happened in live use was the third.
  reported_unknown:
    "אין מצב חד-משמעי מהמקור: ערך שאינו מוכר, או ששני כיווני הקו מדווחים מצבים שונים",
  missing_from_inventory: "הקו לא הופיע במלאי האחרון שהמקור החזיר",
};

export const OUTAGE_END_LABELS: Record<DciOutageEnd, string> = {
  recovered: "חזר לפעולה",
  evidence_lost: "אין עדות מעבר לכך",
  down_at_range_end: "עדיין למטה בסוף הטווח",
};

/**
 * The measurements the page knows how to name.
 *
 * A presentation registry, not a list of what exists: whether a metric is
 * available is the API's `available_metrics`, and a key missing from here is
 * shown as the raw key rather than dropped.
 */
export const METRIC_LABELS: Record<string, string> = {
  capacity: "קיבולת",
  throughput: "תעבורה",
  utilization: "ניצול",
  latency: "השהייה",
};

export function metricLabel(key: string): string {
  return METRIC_LABELS[key] ?? key;
}

/** Why the last read of the source did not succeed, as the operator reads it. */
const ERROR_KIND_LABELS: Record<string, string> = {
  not_configured: "מקור ה-DCI אינו מוגדר",
  authentication_failed: "האימות מול Grafana נכשל",
  authorization_failed: "אין הרשאה לקרוא את לוח ה-DCI",
  tls_error: "אימות ה-TLS מול Grafana נכשל",
  timeout: "Grafana לא ענה בזמן",
  connection_error: "אין חיבור ל-Grafana",
  rate_limited: "Grafana הגביל את קצב הבקשות",
  source_http_error: "Grafana החזיר שגיאה",
  dashboard_not_found: "לוח ה-DCI לא נמצא ב-Grafana",
  datasource_not_found: "מקור הנתונים של הלוח לא נמצא",
  query_invalid: "שאילתת הלוח אינה נתמכת",
  response_malformed: "התשובה מ-Grafana אינה תקינה",
  partial_source_failure: "חלק משאילתות הלוח לא החזירו תשובה",
  mapping_ambiguous: "לא ניתן היה למפות את נתוני המקור באופן חד-משמעי",
  site_count_invalid: "מספר האתרים במקור שונה מהמספר הצפוי",
  line_identity_invalid: "זיהוי קו במקור אינו תקין",
  line_type_unrecognized: "המקור דיווח סוג קו לא מוכר",
  timestamp_invalid: "חותמת זמן לא תקינה במקור",
  persistence_failure: "שמירת הנתונים נכשלה",
  internal_error: "שגיאה פנימית בקליטת הנתונים",
  abandoned: "הקליטה נקטעה לפני שהסתיימה",
};

export function errorKindLabel(kind: string | null): string {
  if (!kind) return "סיבה לא ידועה";
  return ERROR_KIND_LABELS[kind] ?? kind;
}
