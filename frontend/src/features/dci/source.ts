import type { DciTopologyResponse } from "@/types/dci";

import { formatAgo, formatClockSeconds, formatSpan } from "./formatting";
import { errorKindLabel } from "./labels";

/**
 * What the page must say about its source before anyone reads the picture.
 *
 * Every condition here is one the backend reported - not configured, never
 * published, stale by its own threshold, a failed last attempt, a site count
 * the configuration did not expect. The page decides only the words and how
 * loudly to say them. Nothing is inferred from the browser's clock.
 *
 * A notice appears only when something needs saying. There is no permanent
 * "DCI health" card: the owner removed that block, and a banner that is always
 * present stops being read.
 */

export type NoticeTone = "error" | "warn" | "info";

export interface SourceNotice {
  key: string;
  tone: NoticeTone;
  text: string;
}

export function sourceNotices(topology: DciTopologyResponse, timeZone: string): SourceNotice[] {
  const { source } = topology;
  const notices: SourceNotice[] = [];
  const attempt = source.last_attempt;
  const failedAttempt =
    attempt !== null && (attempt.status === "failed" || attempt.status === "partial")
      ? attempt
      : null;
  const published = source.published_at
    ? `${formatClockSeconds(source.published_at, timeZone)}, ${formatAgo(source.published_at, topology.as_of)}`
    : null;

  if (!source.configured) {
    notices.push({
      key: "unconfigured",
      tone: "error",
      text:
        "מקור ה-DCI אינו מוגדר בשרת, ולכן CloudVision אינו קורא נתונים חדשים מ-Grafana." +
        (published ? ` מוצג הפרסום האחרון שהתקבל (${published}).` : ""),
    });
  } else if (!source.published_at) {
    notices.push({
      key: "never-published",
      tone: "warn",
      text:
        "טרם התקבל פרסום ממקור ה-DCI, ולכן אין עדיין טופולוגיה להציג." +
        (failedAttempt ? ` הניסיון האחרון נכשל: ${errorKindLabel(failedAttempt.error_kind)}.` : ""),
    });
  } else if (source.is_stale) {
    notices.push({
      key: "stale",
      tone: "warn",
      text:
        `הנתונים אינם עדכניים: הפרסום האחרון התקבל ב-${published}, ` +
        `מעבר לסף העדכניות של ${formatSpan(source.freshness_threshold_seconds)}. ` +
        'קווים שאין עליהם תצפית עדכנית מוצגים במצב "לא ידוע".' +
        (failedAttempt ? ` הניסיון האחרון נכשל: ${errorKindLabel(failedAttempt.error_kind)}.` : ""),
    });
  } else if (failedAttempt) {
    notices.push({
      key: "attempt-failed",
      tone: "info",
      text:
        `הניסיון האחרון לקרוא את המקור נכשל: ${errorKindLabel(failedAttempt.error_kind)}. ` +
        `מוצג הפרסום הקודם (${published}), שעדיין בתוך סף העדכניות.`,
    });
  }

  if (topology.sites.length !== source.expected_site_count) {
    notices.push({
      key: "site-count",
      tone: "warn",
      text:
        `המקור מדווח ${topology.sites.length} אתרים, והמערכת מוגדרת לצפות ל-${source.expected_site_count}. ` +
        "האתרים מוצגים כפי שדווחו, בלי להשלים אתר חסר ובלי להסתיר אתר עודף.",
    });
  }
  return notices;
}
