import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";

import { useDatabaseTables, useServiceNowOutput, useServiceNowQueries } from "@/api/sessions";
import { useAppTimeZone } from "@/api/uiConfig";
import { copyText } from "@/components/copyText";
import { ModalDialog } from "@/components/ModalDialog";
import type { GeneralSyncTable, ServiceNowQuery, ServiceNowQueryRules } from "@/types/sessions";

import { DatabaseTablesPanel } from "./DatabaseTablesPanel";
import { GeneralSyncSummary, StatusChip } from "./GeneralSyncPanel";
import { tableSentence } from "./generalSyncWords";
import { KEY_LINE, formatBytes, indentJson } from "./jsonText";
import { splitAddress } from "./queryAddress";

/**
 * The requests CloudVision sends to ServiceNow, table by table.
 *
 * For every table the hourly pull reads, the address of the last GET that left for it - written the
 * way the instance's own transaction log writes it - with a way to see all of it and a way to copy it.
 * The reason it exists is a single question the owner asks again and again: *did the instance answer
 * `{"result": []}` to this window, or did it not?* The address is the same request, so it can be pasted
 * into a browser tab that is signed in to the instance and looked at.
 *
 * Everything shown was recorded as the request left (the backend's dispatch gate), so this window
 * answers when the instance does not, and opening it sends nothing to ServiceNow.
 */

export const QUERIES_TITLE = "פרטי בקשות GET לטבלאות בServiceNow";

/**
 * What every request of the pull is called: the hourly feed.
 *
 * Underneath, the backend tags each request with the reason it is made - the delta of a mirrored
 * table, a feed of the record facts, the list of the files - and an earlier version of this window
 * showed those as three different labels. To the person reading it they are one thing, the hourly
 * pull, so the label is one; the reason is in the tooltip for whoever asks.
 */
const FEED_LABEL = "פיד שעתי";

/** The reason a request is made, for the tooltip of the label. A reason not named shows as it is. */
const PURPOSE_HINTS: Record<string, string> = {
  delta_scan: "סנכרון שוטף של העדכונים בטבלה, מהמיקום האחרון שלה",
  feed_sync: "נתוני עזר לדשבורדים: יומן, משתני בקשות, אנשי קשר ו-SLA",
  files_window_list: "רשימת הקבצים של הפעילויות בחלון הזמן",
  first_response: "זמן תגובה ראשונה",
  request_variables: "משתני בקשות",
  sla_matches: "התאמת SLA",
  parent_refresh: "רענון רשומת אב",
  version_revalidation: "אימות גרסת קובץ",
  general_sync: "הסנכרון הכללי: כל מה שנוצר ב-12 החודשים האחרונים, פעם אחת",
};

/**
 * Where a request came from, when it was not the schedule's own round.
 *
 * Said on the row, because the address is then not the one the hourly round sends: a command run by
 * hand reads the way a catch-up does, and the round that follows replaces it.
 */
const ORIGINS: Record<string, { label: string; hint: string }> = {
  manual: {
    label: "ידני",
    hint: "הורצה בפקודה, לא בסבב השעתי. זו הכתובת של אותה הרצה, והסבב הבא יחליף אותה.",
  },
  startup: {
    label: "בעליית המערכת",
    hint: "נשלחה כשה-scheduler עלה, לא בסבב השעתי.",
  },
};

// --- families -----------------------------------------------------------------------------------

/**
 * A table and the tables whose reading hangs on it are one *family*, drawn in one colour (2026-11-07).
 *
 * The owner asked to see, at a glance and in order, which table depends on which: the files and the six
 * related tables are read because of the activities, the journal because of the tickets. The backend says
 * it (`family`, `depends_on`, `link`, `role`), this only draws it: a header for the family, the parent
 * first, what hangs on it indented under it and saying what it hangs on. The colour is never the only
 * signal.
 */
const FAMILIES: Record<string, { title: string; hue: number }> = {
  change_request: { title: "פעילויות", hue: 1 },
  incident: { title: "טיקטים", hue: 2 },
  problem: { title: "תקלות", hue: 3 },
  sc_req_item: { title: "בקשות", hue: 4 },
  reference: { title: "קטלוג השירותים", hue: 5 },
};

/** The colour of a family nobody named. */
const OTHER_HUE = 6;

/** What a read hangs on its parent for, for the tooltip of the "depends on" mark. */
const LINK_TEXT: Record<string, string> = {
  files: "רשימת הקבצים של הפעילויות שנמשכו, והקבצים שהשתנו בעצמם",
  related_rows: "טבלת פירוט של הפעילות, מקושרת אליה",
  journal: "ההערות של טיקטים דחופים שעוד לא נענו",
  sla: "רשומות ה-SLA של הטיקטים",
  sla_answers: "סוף המחזור הראשון של ה-SLA של כל טיקט, שהוא התגובה הראשונה אליו",
  sla_definitions: "ההגדרות של ה-SLA שהרשומות משתמשות בהן",
  variables: "התשובות שמולאו בטופס הבקשה",
};

/** What the last round decided about a read, in the words the row says it in. */
const DECISION_TEXT: Record<string, string> = {
  quiet: "דולגה: טבלת האב לא השתנתה, ולכן אין מה לקרוא",
  parent_moved: "נקראה: טבלת האב השתנתה",
  retry: "נקראה: הקריאה הקודמת נכשלה, וחוזרים עליה",
  never_read: "נקראה: זו הקריאה הראשונה",
  off: "נקראה: הדילוג כבוי",
};

/** A table of the general sync's category: the backend sends its state beside its request. */
function isGeneral(query: ServiceNowQuery): query is GeneralSyncTable {
  return query.cadence === "general" && "status" in query;
}

/** What the general sync did with a table, said the way the hourly rows say what the round did. */
function generalRound(table: GeneralSyncTable): Sentence {
  return {
    before: tableSentence(table),
    name: null,
    after: "",
    pulled: table.status === "loaded" || table.status === "handed_over" ? true : null,
  };
}

interface TableGroup {
  family: string;
  hue: number;
  title: string;
  tables: ServiceNowQuery[];
}

/** The tables in the order the backend sent them, a family at a time (the backend already sorts them so). */
function groupByFamily(tables: ServiceNowQuery[]): TableGroup[] {
  const groups: TableGroup[] = [];
  for (const table of tables) {
    const last = groups[groups.length - 1];
    if (last && last.family === table.family) {
      last.tables.push(table);
      continue;
    }
    const known = FAMILIES[table.family];
    groups.push({
      family: table.family,
      hue: known?.hue ?? OTHER_HUE,
      title: known?.title ?? table.family,
      tables: [table],
    });
  }
  return groups;
}

// --- how each table is read --------------------------------------------------------------------

/** How often a table that is read now and then is read: "פעם בשבוע", "פעם ביום", "פעם ב-12 שעות". */
function rhythmPhrase(hours: number | null): string {
  if (hours === 168) {
    return "פעם בשבוע";
  }
  if (hours === 24) {
    return "פעם ביום";
  }
  return hours === null ? "מדי פעם" : `פעם ב-${hours} שעות`;
}

/** What a request of the pull is called: the hourly feed, or - for a table read now and then - its own. */
function feedLabelOf(query: ServiceNowQuery): string {
  if (query.cadence !== "periodic") {
    return FEED_LABEL;
  }
  if (query.every_hours === 168) {
    return "פיד שבועי";
  }
  return query.every_hours === 24 ? "פיד יומי" : "פיד תקופתי";
}

/** How long a request took, said short: "0.4 שנ'" / "1.2 שנ'". */
function durationText(milliseconds: number): string {
  return milliseconds < 100
    ? `${milliseconds} מילישניות`
    : `${(milliseconds / 1000).toFixed(1)} שניות`;
}

/** The sentence of the last round: the words before and after a table name, which is drawn apart. */
interface Sentence {
  before: string;
  name: string | null;
  after: string;
  pulled: boolean | null;
}

/**
 * What the last round did with a table, in one sentence on the line under its address.
 *
 * Said the same way for every table (2026-11-07, the owner): a table that waits for its parent says
 * whether the parent's output was empty; a table read in every round says so; the weekly one says
 * that it is not read in every round. Only what is known is claimed: a table whose last request is
 * older than a round is "not pulled in the last round".
 */
function roundSentence(
  query: ServiceNowQuery,
  asOf: string | null,
  intervalMinutes: number,
  lastRoundAt: string | null,
): Sentence {
  if (query.decision === "skipped" && query.depends_on) {
    return {
      before: "לא נשלפה בסבב האחרון כי הoutput של טבלת ",
      name: query.depends_on,
      after: " ריק.",
      pulled: false,
    };
  }
  if (query.decision === "sent" && query.depends_on) {
    if (query.decision_reason === "parent_moved") {
      return {
        before: "נשלפה בסבב האחרון כי הoutput של טבלת ",
        name: query.depends_on,
        after: " לא ריק.",
        pulled: true,
      };
    }
    const reason = query.decision_reason ? DECISION_TEXT[query.decision_reason] : undefined;
    return {
      before: `נשלפה בסבב האחרון${reason ? `: ${reason.replace(/^נקראה: /, "")}` : ""}.`,
      name: null,
      after: "",
      pulled: true,
    };
  }
  if (query.requested_at === null) {
    return { before: "טרם נשלפה.", name: null, after: "", pulled: null };
  }
  if (query.cadence === "periodic") {
    return {
      before: `לא נשלפת בכל סבב: נשלפת ${rhythmPhrase(query.every_hours)}.`,
      name: null,
      after: "",
      pulled: false,
    };
  }
  const last = new Date(query.requested_at).getTime();
  // Pulled in the last round = asked at or after that round began (a minute of slack: the round's own
  // moment is read when it starts). Without the round's start, a request younger than a round and a half.
  const began = lastRoundAt ? new Date(lastRoundAt).getTime() : Number.NaN;
  const reference = asOf ? new Date(asOf).getTime() : Number.NaN;
  let fresh = true;
  if (!Number.isNaN(last) && !Number.isNaN(began)) {
    fresh = last >= began - 60_000;
  } else if (!Number.isNaN(last) && !Number.isNaN(reference)) {
    fresh = reference - last <= intervalMinutes * 60_000 * 1.5;
  }
  if (query.depends_on) {
    // A child that no cycle writes a decision for (the journal waits for its tickets; the SLA reads are
    // asked every round): what it did in the last round is read from when it was last asked.
    if (fresh && !answeredWell(query)) {
      return { before: "הבקשה בסבב האחרון נכשלה.", name: null, after: "", pulled: false };
    }
    if (query.link === "sla" || query.link === "sla_definitions") {
      return fresh
        ? {
            before: "נשלפה בסבב האחרון: קריאת ה-SLA נשלפת בכל סבב, גם כשהoutput של טבלת ",
            name: query.depends_on,
            after: " ריק.",
            pulled: true,
          }
        : { before: "לא נשלפה בסבב האחרון.", name: null, after: "", pulled: false };
    }
    return fresh
      ? {
          before: "נשלפה בסבב האחרון כי הoutput של טבלת ",
          name: query.depends_on,
          after: " לא ריק.",
          pulled: true,
        }
      : {
          before: "לא נשלפה בסבב האחרון כי הoutput של טבלת ",
          name: query.depends_on,
          after: " ריק.",
          pulled: false,
        };
  }
  return fresh
    ? { before: "נשלפת בכל סבב של הסנכרון.", name: null, after: "", pulled: true }
    : { before: "לא נשלפה בסבב האחרון.", name: null, after: "", pulled: false };
}

/** A request ended with an answer: a status in the 2xx range and no error. */
function answeredWell(query: ServiceNowQuery): boolean {
  return (
    query.error === null &&
    query.status_code !== null &&
    query.status_code >= 200 &&
    query.status_code < 300
  );
}

/**
 * Where a table that is read now and then stands: when it is due again, said as a date.
 *
 * Counted from its last good request to `asOf` (the moment the backend produced the answer), so what is
 * written does not move with the reader's clock. The date is "about" - a round reads the clock when it
 * begins and the rounds are an hour apart - and a read that failed, never happened or is already due is
 * said to be the next round's, because that is what the schedule does.
 */
function nextReadText(query: ServiceNowQuery, asOf: string | null, timeZone: string): string {
  if (query.requested_at === null) {
    return "טרם נקראה - תיקרא בסבב הבא.";
  }
  if (!answeredWell(query)) {
    return "הקריאה האחרונה נכשלה - תנוסה שוב בסבב הבא.";
  }
  const last = new Date(query.requested_at).getTime();
  const reference = asOf ? new Date(asOf).getTime() : Number.NaN;
  if (query.every_hours === null || Number.isNaN(last) || Number.isNaN(reference)) {
    return "";
  }
  const due = new Date(last + query.every_hours * 3_600_000);
  if (due.getTime() <= reference) {
    return "הגיע זמנה - תיקרא בסבב הבא.";
  }
  const day = due.toLocaleDateString("he-IL", { timeZone, day: "2-digit", month: "2-digit" });
  return `הקריאה הבאה בערך ב-${day}.`;
}

/** Table names, each isolated so a Latin name does not pull the Hebrew around it out of order. */
function Names({ tables }: { tables: string[] }) {
  return (
    <>
      {tables.map((name, index) => (
        <Fragment key={name}>
          {index > 0 ? " · " : null}
          <bdi dir="ltr">{name}</bdi>
        </Fragment>
      ))}
    </>
  );
}

/**
 * The few lines that say how the tables are read (2026-11-07, the owner: organised and brief).
 *
 * Nothing here is remembered by the page: which tables are read every round, which now and then and
 * which not by a request at all comes from each row's `cadence`, and whether a table waits for its
 * parent from `rules`. A kind that no table has is not mentioned. It opens from a mark in the summary
 * bar - on hover, on focus or on a press - and is not part of the list.
 */
function CadenceGuide({
  tables,
  rules,
  intervalMinutes,
}: {
  tables: ServiceNowQuery[];
  rules: ServiceNowQueryRules | null;
  intervalMinutes: number;
}) {
  const hourly = tables.filter((table) => table.cadence === "hourly");
  const periodic = tables.filter((table) => table.cadence === "periodic");
  const derived = tables.filter((table) => table.cadence === "derived");
  const waiting = hourly.filter((table) => table.role === "dependent");
  const sourcesOfDerived = Array.from(new Set(derived.flatMap((table) => table.derived_from)));
  if (tables.length === 0) {
    return null;
  }
  return (
    <ul className="sn-guide" aria-label="איך הטבלאות נקראות">
      {hourly.length > 0 ? (
        <li className="sn-guide__item" data-kind="hourly">
          <span className="sn-guide__label">{everyHour(intervalMinutes)}</span>
          <p className="sn-guide__text">בכל סבב נשלחת בקשה אחת לכל טבלה, מהמיקום האחרון שלה.</p>
        </li>
      ) : null}
      {rules?.quiet_enabled && waiting.length > 0 ? (
        <li className="sn-guide__item" data-kind="waiting">
          <span className="sn-guide__label">טבלאות תלויות</span>
          <p className="sn-guide__text">
            טבלה שתלויה בטבלת אב לא נשלפת כשהפלט של האב ריק. ההמתנה לא מאבדת כלום: כשהאב משתנה,
            הבקשה הבאה לוקחת את כל הפער. עדכון שנעשה רק בטבלה התלויה יימצא כשהאב ישתנה.
          </p>
        </li>
      ) : null}
      {periodic.length > 0 ? (
        <li className="sn-guide__item" data-kind="periodic">
          <span className="sn-guide__label">{rhythmPhrase(periodic[0]?.every_hours ?? null)}</span>
          <p className="sn-guide__text">
            <span className="sn-guide__names">
              <Names tables={periodic.map((table) => table.table)} />
            </span>{" "}
            הסבבים שבין לבין מדלגים, והמיקום נשמר - ולכן הקריאה הבאה לוקחת את כל מה שהשתנה.
          </p>
        </li>
      ) : null}
      {derived.length > 0 ? (
        <li className="sn-guide__item" data-kind="derived">
          <span className="sn-guide__label">בלי בקשה</span>
          <p className="sn-guide__text">
            <span className="sn-guide__names">
              <Names tables={derived.map((table) => table.table)} />
            </span>{" "}
            {sourcesOfDerived.length > 0 ? (
              <>
                התוכן נבנה מהרשומות של <Names tables={sourcesOfDerived} />, שנקראות בכל סבב, ולכן
                אין צורך בבקשה נוספת.
              </>
            ) : (
              "התוכן נבנה מהרשומות עצמן, ולכן אין צורך בבקשה נוספת."
            )}
          </p>
        </li>
      ) : null}
    </ul>
  );
}

// --- marks -------------------------------------------------------------------------------------

interface IconProps {
  className?: string;
}

function Svg({ className, children }: IconProps & { children: React.ReactNode }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

/**
 * A console: a window with a prompt in it. Not the chain of the link beside it (that opens the
 * instance) and not the cylinder of the popup (that is where the data lives) - this one is the
 * request itself, the thing typed and sent.
 */
function QueryIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="3" y="4.5" width="18" height="15" rx="2.6" />
      <path d="M3 9.5h18" />
      <path d="M7.4 13l2.5 1.9-2.5 1.9" />
      <path d="M12.6 16.8h4" />
    </Svg>
  );
}

function CopyIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="9" y="9" width="11" height="11" rx="2.2" />
      <path d="M5 15V6.2C5 5.5 5.5 5 6.2 5H15" />
    </Svg>
  );
}

function CheckIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M5 12.5l4.5 4.5L19 7.5" />
    </Svg>
  );
}

function ChevronIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M6 9.5l6 6 6-6" />
    </Svg>
  );
}

function InfoIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <circle cx="12" cy="12" r="8.6" />
      <path d="M12 11v5.2" />
      <path d="M12 7.9h.01" />
    </Svg>
  );
}

function ClockIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <circle cx="12" cy="12" r="8.6" />
      <path d="M12 7.4V12l3 1.9" />
    </Svg>
  );
}

function RefreshIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M20 11a8 8 0 1 0-2.3 5.7" />
      <path d="M20 5v6h-6" />
    </Svg>
  );
}

// --- the address -------------------------------------------------------------------------------

/** A value with a place to break after each comma and caret, so a long list wraps at a name. */
function Breakable({ text }: { text: string }) {
  return (
    <>
      {text.split(/([,^])/).map((piece, index) =>
        piece === "," || piece === "^" ? (
          <Fragment key={index}>
            {piece}
            <wbr />
          </Fragment>
        ) : (
          <Fragment key={index}>{piece}</Fragment>
        ),
      )}
    </>
  );
}

// --- one table ---------------------------------------------------------------------------------

/** Day-month-year and a clock, the way the rest of the product writes a time, in `timeZone`. */
function formatWhen(
  value: string | null,
  timeZone: string,
): { short: string; long: string } | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  const date = when.toLocaleDateString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
  const time = when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
  return {
    short: `${date} ${time}`,
    long: when.toLocaleString("he-IL", { timeZone, dateStyle: "medium", timeStyle: "medium" }),
  };
}

/** The name of a zone for a reader: Israel's own is said as the clock they know. */
function zoneName(timeZone: string): string {
  return timeZone === "Asia/Jerusalem" ? "שעון ישראל" : timeZone;
}

/** The clock alone: "16:06", in `timeZone`. */
function formatClock(value: string | null, timeZone: string): string | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  return when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
}

function rowsLabel(count: number): string {
  return count === 1 ? "רשומה אחת" : `${count} רשומות`;
}

/**
 * How the request ended, and what the answer held.
 *
 * The chip of the answer is also the way to see it: it says `output`, it has a small arrow, and
 * pressing it opens the output under the address. An empty answer is a quiet chip, because it is the
 * common state and not a fault; an answer with rows is the one in the accent colour, because that is
 * the thing being waited for.
 */
function Outcome({
  query,
  open,
  onToggle,
  controls,
  part,
}: {
  query: ServiceNowQuery;
  /** `status`: how the request ended; `rows`: what the answer held (and the way to open it). */
  part: "status" | "rows";
  open: boolean;
  onToggle: () => void;
  controls: string | undefined;
}) {
  const chips: React.ReactNode[] = [];
  if (query.error) {
    chips.push(
      <span
        key="error"
        className="sn-query__chip sn-query__chip--bad"
        dir="ltr"
        title="הבקשה הסתיימה בלי תשובה"
      >
        {query.error}
      </span>,
    );
  } else if (query.status_code !== null) {
    const good = query.status_code >= 200 && query.status_code < 300;
    chips.push(
      <span
        key="status"
        className={`sn-query__chip ${good ? "sn-query__chip--ok" : "sn-query__chip--bad"}`}
        dir="ltr"
        title="קוד התשובה של ServiceNow"
      >
        {query.status_code}
      </span>,
    );
  } else {
    chips.push(
      <span key="none" className="sn-query__chip sn-query__chip--quiet">
        ללא תשובה
      </span>,
    );
  }
  const statusChips = chips.splice(0);
  if (query.result_rows !== null) {
    const empty = query.result_rows === 0;
    const className = `sn-query__chip ${empty ? "sn-query__chip--quiet" : "sn-query__chip--rows"}`;
    const label = empty ? "output ריק" : `output · ${rowsLabel(query.result_rows)}`;
    chips.push(
      query.url ? (
        <button
          key="rows"
          type="button"
          className={`${className} sn-query__chip--toggle`}
          aria-expanded={open}
          aria-controls={controls}
          title={empty ? '{"result": []} - הצג את ה-output' : "הצג את ה-output"}
          onClick={onToggle}
        >
          {label}
          <ChevronIcon className="sn-query__chip-arrow" />
        </button>
      ) : (
        <span key="rows" className={className}>
          {label}
        </span>
      ),
    );
  }
  return <>{part === "status" ? statusChips : chips}</>;
}

/** How long a confirmation stays, and how long a failure does (it carries an instruction). */
const CONFIRMATION_MS = 1800;
const FAILURE_MS = 6000;

type CopyState = "idle" | "done" | "failed";

/** The answer, indented, with the name of each member marked. */
function Json({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <>
      {lines.map((line, index) => {
        const member = KEY_LINE.exec(line);
        return (
          <Fragment key={index}>
            {member ? (
              <>
                {member[1]}
                <span className="sn-json__key">{member[2]}</span>
                {member[3]}
                {member[4]}
              </>
            ) : (
              line
            )}
            {index < lines.length - 1 ? "\n" : null}
          </Fragment>
        );
      })}
    </>
  );
}

/**
 * Why a request has no output to show - the one sentence that is true, and nothing it cannot keep.
 *
 * Two things can be the reason, because a request that ended without an answer has no chip to press.
 * The keeping is switched off (`SERVICENOW_LAST_ANSWER_BYTES` is 0). Or the request left before
 * answers were kept at all - the state of every request sent by a scheduler that started before this
 * feature, and no later request of that scheduler changes it: only a request sent by current code
 * keeps its answer.
 */
function whyNoOutput(keepsAnswers: boolean, nextRound: string | null) {
  if (!keepsAnswers) {
    return "שמירת הפלט כבויה (SERVICENOW_LAST_ANSWER_BYTES=0), ולכן אין פלט להציג.";
  }
  return (
    "הבקשה הזו נשלחה לפני ששמירת הפלטים התחילה, ולכן אין לה פלט. " +
    `הפלט נשמר מבקשה שתישלח מהקוד העדכני${nextRound ? ` - הסבב הבא ב-${nextRound}, אם ה-scheduler הופעל מחדש` : ""}.`
  );
}

/**
 * What the instance answered to the request, as much of it as was kept.
 *
 * Asked for when it is opened, one table at a time: the list never carries an answer. An empty one
 * is shown as what it is, `{"result": []}`; one that did not fit is shown as its first records, with
 * how many are left out; one that was not kept says why.
 */
function OutputPanel({
  id,
  query,
  keepsAnswers,
  nextRound,
}: {
  id: string;
  query: ServiceNowQuery;
  keepsAnswers: boolean;
  nextRound: string | null;
}) {
  const table = query.table;
  const requestedAt = query.requested_at;
  const output = useServiceNowOutput(
    table,
    requestedAt,
    true,
    query.cadence === "general" ? "general" : "hourly",
  );
  const [copied, setCopied] = useState<CopyState>("idle");
  const body = useRef<HTMLPreElement | null>(null);
  const timer = useRef<number | null>(null);
  const data = output.data;
  const pretty = useMemo(() => (data?.output ? indentJson(data.output) : null), [data?.output]);

  useEffect(
    () => () => {
      if (timer.current !== null) {
        window.clearTimeout(timer.current);
      }
    },
    [],
  );

  async function copy() {
    if (!pretty) {
      return;
    }
    const done = await copyText(pretty);
    if (!done && body.current) {
      // Not on the clipboard: select it, so Ctrl+C is the only thing left to do.
      const selection = window.getSelection();
      if (selection) {
        const range = document.createRange();
        range.selectNodeContents(body.current);
        selection.removeAllRanges();
        selection.addRange(range);
      }
    }
    setCopied(done ? "done" : "failed");
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
    }
    timer.current = window.setTimeout(() => setCopied("idle"), done ? CONFIRMATION_MS : FAILURE_MS);
  }

  const shown = data && data.result_rows !== null ? data.result_rows - data.omitted : null;

  return (
    <div
      id={id}
      className="sn-query__output"
      role="region"
      aria-label={`הפלט של ${table}`}
      aria-busy={output.isFetching ? true : undefined}
    >
      {output.isPending ? (
        <p className="sn-query__output-note" role="status">
          טוען את הפלט…
        </p>
      ) : output.isError ? (
        <p className="sn-query__output-note" role="alert">
          לא ניתן לטעון את הפלט.{" "}
          <button type="button" className="panel__retry" onClick={() => void output.refetch()}>
            ניסיון נוסף
          </button>
        </p>
      ) : data && pretty !== null ? (
        <>
          <div className="sn-query__output-bar">
            <span className="sn-query__output-stat">
              {data.result_rows === 0
                ? "תשובה ריקה"
                : data.result_rows !== null
                  ? rowsLabel(data.result_rows)
                  : "תשובה"}
            </span>
            {data.output_bytes !== null ? (
              <span>
                <bdi dir="ltr">{formatBytes(data.output_bytes)}</bdi>
              </span>
            ) : null}
            {data.omitted > 0 ? (
              <span className="sn-query__output-cut">
                הפלט נחתך: {shown !== null ? `מוצגות ${shown} הראשונות, ` : ""}
                {data.omitted} לא נשמרו
              </span>
            ) : null}
            <button type="button" className="sn-query__output-copy" onClick={() => void copy()}>
              {copied === "done" ? <CheckIcon /> : <CopyIcon />}
              {copied === "done"
                ? "הועתק"
                : copied === "failed"
                  ? "ההעתקה נחסמה — Ctrl+C"
                  : "העתק output"}
            </button>
          </div>
          <pre ref={body} className="sn-query__output-body" dir="ltr" tabIndex={0}>
            <Json text={pretty} />
          </pre>
        </>
      ) : (
        <p className="sn-query__output-note" role="note">
          {whyNoOutput(keepsAnswers, nextRound)}
        </p>
      )}
    </div>
  );
}

function QueryRow({
  query,
  keepsAnswers,
  nextRound,
  expandAll,
  presses,
  asOf,
  intervalMinutes,
  lastRoundAt,
}: {
  query: ServiceNowQuery;
  keepsAnswers: boolean;
  nextRound: string | null;
  /** The moment the backend produced the list: the "now" a due date is counted against. */
  asOf: string | null;
  /** How often a round runs: a request older than a round and a half was not in the last one. */
  intervalMinutes: number;
  /** When the last round began (the next one less an interval); null when not known. */
  lastRoundAt: string | null;
  /** The window's "show every address in full": a row follows it until it is touched on its own. */
  expandAll: boolean;
  /** How many times that button was pressed: a row's own choice outlives only the press it was made after. */
  presses: number;
}) {
  // A row's own choice holds until the window's button is pressed again: every press takes every
  // row along, the ones touched by hand included.
  const [own, setOwn] = useState<{ open: boolean; presses: number } | null>(null);
  const open = own !== null && own.presses === presses ? own.open : expandAll;
  const setOpen = (next: boolean | ((current: boolean) => boolean)) =>
    setOwn({ open: typeof next === "function" ? next(open) : next, presses });
  const [copied, setCopied] = useState<CopyState>("idle");
  const [showOutput, setShowOutput] = useState(false);
  const address = useRef<HTMLElement | null>(null);
  const timer = useRef<number | null>(null);
  const addressId = useId();
  const outputId = useId();
  const timeZone = useAppTimeZone();

  useEffect(
    () => () => {
      if (timer.current !== null) {
        window.clearTimeout(timer.current);
      }
    },
    [],
  );

  const url = query.url;
  const when = formatWhen(query.requested_at, timeZone);
  const hint = query.purpose ? (PURPOSE_HINTS[query.purpose] ?? query.purpose) : undefined;
  const general = isGeneral(query) ? query : null;
  // A request of the general sync was run by hand, and nobody replaces it: no word about the next round.
  const origin = !general && query.context ? (ORIGINS[query.context] ?? null) : null;
  const linkText = query.link ? (LINK_TEXT[query.link] ?? null) : null;
  const decisionText = query.decision_reason
    ? (DECISION_TEXT[query.decision_reason] ?? null)
    : null;
  // A table asked before addresses were kept has no address, but the evidence still knows when it
  // was asked and how it ended - and that is shown rather than a promise about the next round.
  const known = url !== null || query.status_code !== null || query.error !== null;
  const round = general
    ? generalRound(general)
    : roundSentence(query, asOf, intervalMinutes, lastRoundAt);

  async function copy() {
    if (!url) {
      return;
    }
    const done = await copyText(url);
    if (!done) {
      // Not on the clipboard: show all of it, selected, so Ctrl+C is the only thing left to do.
      setOpen(true);
      const selection = window.getSelection();
      if (selection && address.current) {
        const range = document.createRange();
        range.selectNodeContents(address.current);
        selection.removeAllRanges();
        selection.addRange(range);
      }
    }
    setCopied(done ? "done" : "failed");
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
    }
    timer.current = window.setTimeout(() => setCopied("idle"), done ? CONFIRMATION_MS : FAILURE_MS);
  }

  return (
    <li
      className={`sn-query sn-query--${query.role}`}
      data-role={query.role}
      data-depth={query.depth}
      data-family={query.family}
    >
      <div className="sn-query__head">
        <code className="sn-query__table" dir="ltr" title={hint}>
          {query.table}
        </code>
        {query.cadence === "periodic" ? (
          <span className="sn-query__purpose" title={hint}>
            {feedLabelOf(query)}
          </span>
        ) : null}
        {origin ? (
          <span className="sn-query__chip sn-query__chip--quiet" title={origin.hint}>
            {origin.label}
          </span>
        ) : null}
        {general ? <StatusChip status={general.status} /> : null}
        {/* The far end of the head: what the table is to the others, then when it was last pulled. */}
        <span className="sn-query__tail">
          {query.depends_on ? (
            <span className="sn-query__depends" title={linkText ?? undefined}>
              תלוי בטבלת <bdi dir="ltr">{query.depends_on}</bdi>
            </span>
          ) : query.role === "parent" ? (
            <span
              className="sn-query__depends sn-query__depends--parent"
              title="טבלאות אחרות נקראות בעקבותיה"
            >
              טבלת אב
            </span>
          ) : null}
          <span className="sn-query__facts">
            {/* Where the eye already is after pressing the button, and with nothing under it. */}
            {copied !== "idle" ? (
              <span
                className={`sn-query__chip sn-query__chip--flash ${
                  copied === "done" ? "sn-query__chip--ok" : "sn-query__chip--bad"
                }`}
                aria-hidden="true"
              >
                {copied === "done" ? "הועתק" : "ההעתקה נחסמה — לחצו Ctrl+C"}
              </span>
            ) : null}
            {when ? (
              <time
                className="sn-query__when"
                dateTime={query.requested_at ?? undefined}
                title={
                  decisionText && query.decision === "sent"
                    ? `${when.long} - ${decisionText}`
                    : when.long
                }
              >
                נשלפה לאחרונה <bdi dir="ltr">{when.short}</bdi>
              </time>
            ) : null}
          </span>
        </span>
      </div>

      {query.cadence === "periodic" ? (
        <p className="sn-query__cadence">
          נקראת {rhythmPhrase(query.every_hours)}, והסבבים שבין לבין מדלגים עליה.{" "}
          {nextReadText(query, asOf, timeZone)}
        </p>
      ) : null}

      {url ? (
        <div className="sn-query__address">
          <code
            ref={address}
            id={addressId}
            className={`sn-query__url${open ? " sn-query__url--open" : ""}`}
            dir="ltr"
          >
            {/* The clamp is on this, not on the padded box: a clamp on a box with padding shows the
                top of the next line in the padding. */}
            <span className="sn-query__clamp">
              {splitAddress(url).map((line, index) => (
                <span key={index} className="sn-query__line">
                  {line.lead}
                  {line.name !== null ? <span className="sn-query__param">{line.name}</span> : null}
                  <Breakable text={line.rest} />
                </span>
              ))}
            </span>
          </code>
          <div className="sn-query__actions">
            <button
              type="button"
              className="sn-query__button"
              aria-expanded={open}
              aria-controls={addressId}
              aria-label={`${open ? "כיווץ" : "הצגת כל"} הכתובת של ${query.table}`}
              title={open ? "כיווץ הכתובת" : "הצגת כל הכתובת"}
              onClick={() => setOpen((current) => !current)}
            >
              <ChevronIcon className="sn-query__chevron" />
            </button>
            <button
              type="button"
              className={`sn-query__button${copied === "done" ? " sn-query__button--done" : ""}`}
              aria-label={`העתקת הכתובת של ${query.table}`}
              title="העתקת הכתובת"
              onClick={() => void copy()}
            >
              {copied === "done" ? <CheckIcon /> : <CopyIcon />}
            </button>
          </div>
        </div>
      ) : (
        <p className="sn-query__pending">
          {general
            ? "לא נשלחה בקשה לטבלה הזו בסנכרון הכללי."
            : query.requested_at
              ? "הבקשה האחרונה יצאה לפני שהכתובות נשמרו. הכתובת תופיע מהסבב הבא."
              : "טרם נשמרה בקשה לטבלה הזו. היא תופיע כאן אחרי הסבב הבא של הסנכרון."}
        </p>
      )}

      {/* What the last round did with the table and, at the far end of the same line, how the
          request ended: the time it took, then the status and the answer as one joined control. */}
      <div className="sn-query__foot">
        <span
          className={`sn-query__round${round.pulled === true ? " sn-query__round--pulled" : ""}`}
          title={when ? `נמשכה לאחרונה ${when.short}` : "טרם נמשכה"}
        >
          {round.before}
          {round.name !== null ? <bdi dir="ltr">{round.name}</bdi> : null}
          {round.after}
        </span>
        {known ? (
          <span className="sn-query__answer">
            <span className="sn-query__segment">
              <span
                className={`sn-query__duration${query.duration_ms === null ? " sn-query__duration--unknown" : ""}`}
                title="כמה זמן לקחה הבקשה"
              >
                <ClockIcon className="sn-query__duration-icon" />
                {query.duration_ms !== null ? durationText(query.duration_ms) : "טרם נמדד"}
              </span>
              <Outcome
                part="rows"
                query={query}
                open={showOutput}
                onToggle={() => setShowOutput((current) => !current)}
                controls={showOutput ? outputId : undefined}
              />
              <Outcome
                part="status"
                query={query}
                open={showOutput}
                onToggle={() => setShowOutput((current) => !current)}
                controls={showOutput ? outputId : undefined}
              />
            </span>
          </span>
        ) : null}
      </div>

      {showOutput && url ? (
        <OutputPanel
          id={outputId}
          query={query}
          keepsAnswers={keepsAnswers}
          nextRound={general ? null : nextRound}
        />
      ) : null}

      {/* Always present, so that what it says is announced when it changes. */}
      <span className="visually-hidden" role="status">
        {copied === "done"
          ? `הכתובת של ${query.table} הועתקה`
          : copied === "failed"
            ? `לא ניתן היה להעתיק את הכתובת של ${query.table}; היא מסומנת, אפשר ללחוץ Ctrl+C`
            : ""}
      </span>
    </li>
  );
}

// --- the window --------------------------------------------------------------------------------

function everyHour(minutes: number): string {
  if (minutes === 60) {
    return "כל שעה";
  }
  return minutes % 60 === 0 ? `כל ${minutes / 60} שעות` : `כל ${minutes} דקות`;
}

/**
 * The mark in the summary bar that shows the short explanation (2026-11-07, the owner: not on the page,
 * "if I rest the mouse on it, it shows").
 *
 * It opens on hover and on keyboard focus, and stays open when pressed (for a touch screen, or for a
 * longer read); a second press, a click elsewhere in the bar or leaving it closes it.
 */
function GuideMark({ children }: { children: React.ReactNode }) {
  const [near, setNear] = useState(false);
  const [pinned, setPinned] = useState(false);
  const panel = useId();
  const open = near || pinned;
  return (
    <span
      className="sn-queries__help"
      onMouseEnter={() => setNear(true)}
      onMouseLeave={() => {
        setNear(false);
        setPinned(false);
      }}
      onFocus={() => setNear(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setNear(false);
          setPinned(false);
        }
      }}
    >
      <button
        type="button"
        className="sn-queries__help-button"
        aria-expanded={open}
        aria-controls={open ? panel : undefined}
        onClick={() => setPinned((current) => !current)}
      >
        <InfoIcon className="sn-queries__help-icon" />
        איך קוראים את החלון
      </button>
      {open ? (
        <div
          id={panel}
          className="sn-queries__popover"
          role="region"
          aria-label="איך הטבלאות נקראות"
        >
          {children}
        </div>
      ) : null}
    </span>
  );
}

/** The three lists of the window: what the hourly pull asks, what the first sync asked, what the database holds. */
type Category = "hourly" | "general" | "database";

const CATEGORY_LABELS: Record<Category, string> = {
  hourly: "סנכרון שעתי",
  general: "סנכרון כללי",
  database: "טבלאות מהDB",
};

const CATEGORY_ORDER: Category[] = ["hourly", "general", "database"];

export function ServiceNowQueriesDialog({ onClose }: { onClose: () => void }) {
  const titleId = useId();
  const [category, setCategory] = useState<Category>("hourly");
  const [all, setAll] = useState({ on: false, presses: 0 });
  const expandAll = all.on;
  const query = useServiceNowQueries(true);
  const data = query.data;
  const databaseTables = useDatabaseTables(category === "database");
  const timeZone = useAppTimeZone();
  const updated = query.dataUpdatedAt
    ? formatWhen(new Date(query.dataUpdatedAt).toISOString(), timeZone)
    : null;
  const nextRound = formatClock(data?.next_round_at ?? null, timeZone);
  const literalZone = data?.query_literal_zone ?? "UTC";
  // A table that is filled from the records of others has no request, so it is no row: the short
  // explanation names it (and says where its content comes from).
  const asked = useMemo(
    () => (data?.tables ?? []).filter((table) => table.cadence !== "derived"),
    [data?.tables],
  );
  // Two kinds of request (the owner, 2026-11-09): those that go out every round, and the weekly ones
  // (the knowledge categories). Each kind is its own section, with the families of its tables.
  const hourlyGroups = useMemo(
    () => groupByFamily(asked.filter((table) => table.cadence !== "periodic")),
    [asked],
  );
  const weeklyGroups = useMemo(
    () => groupByFamily(asked.filter((table) => table.cadence === "periodic")),
    [asked],
  );
  // The general sync's tables, drawn the way the hourly ones are: a family at a time, the parent first.
  const generalGroups = useMemo(
    () => groupByFamily(data?.general?.tables ?? []),
    [data?.general?.tables],
  );
  const lastRoundAt =
    data?.next_round_at && data.interval_minutes
      ? new Date(
          new Date(data.next_round_at).getTime() - data.interval_minutes * 60_000,
        ).toISOString()
      : null;
  const renderGroups = (list: TableGroup[]) =>
    data
      ? list.map((group) => (
          <li
            key={group.family}
            className={`sn-family sn-family--${group.hue}`}
            data-family={group.family}
          >
            <div className="sn-family__head">
              <span className="sn-family__title">{group.title}</span>
              <bdi className="sn-family__table" dir="ltr">
                {group.family === "reference"
                  ? group.tables.map((item) => item.table).join(" · ")
                  : group.family}
              </bdi>
              {group.tables.length > 1 ? (
                <span className="sn-family__count">
                  {group.tables.length === 2 ? "שתי טבלאות" : `${group.tables.length} טבלאות`}
                </span>
              ) : null}
            </div>
            <ul className="sn-family__rows">
              {group.tables.map((item) => (
                <QueryRow
                  key={item.table}
                  query={item}
                  keepsAnswers={data.keeps_answers}
                  nextRound={nextRound}
                  expandAll={expandAll}
                  presses={all.presses}
                  asOf={data.generated_at}
                  intervalMinutes={data.interval_minutes}
                  lastRoundAt={lastRoundAt}
                />
              ))}
            </ul>
          </li>
        ))
      : null;

  return (
    <ModalDialog titleId={titleId} onClose={onClose} className="sn-queries">
      <header className="sn-queries__header">
        {/* First, so on a page that reads right to left it is the rightmost thing in the header. */}
        <button type="button" className="sn-queries__close" aria-label="סגירה" onClick={onClose}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
        <div className="sn-queries__heading">
          <div className="sn-queries__headline">
            <h2 id={titleId} className="sn-queries__title" tabIndex={-1}>
              {QUERIES_TITLE}
            </h2>
            <p className="sn-queries__lede">הבקשה האחרונה שנשלחה לכל טבלה בServiceNow.</p>
          </div>
        </div>
        <button
          type="button"
          className="sn-queries__refresh"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshIcon className="sn-queries__refresh-icon" />
          {query.isFetching ? "מרענן…" : "רענון"}
        </button>
      </header>

      <div className="sn-tabs" role="tablist" aria-label="קטגוריות של הבקשות">
        {CATEGORY_ORDER.map((name, index) => {
          const selected = category === name;
          const total =
            name === "hourly"
              ? data
                ? asked.length
                : null
              : name === "general"
                ? (data?.general?.tables.length ?? (data ? 0 : null))
                : (databaseTables.data?.total_tables ?? null);
          return (
            <button
              key={name}
              type="button"
              role="tab"
              id={`${titleId}-tab-${name}`}
              aria-selected={selected}
              aria-controls={`${titleId}-panel`}
              tabIndex={selected ? 0 : -1}
              className="sn-tabs__tab"
              data-category={name}
              onClick={() => setCategory(name)}
              onKeyDown={(event) => {
                // The page runs right to left: the left arrow goes on, the right one goes back.
                const step = event.key === "ArrowLeft" ? 1 : event.key === "ArrowRight" ? -1 : 0;
                if (step === 0) {
                  return;
                }
                event.preventDefault();
                const next =
                  CATEGORY_ORDER[(index + step + CATEGORY_ORDER.length) % CATEGORY_ORDER.length];
                if (next) {
                  setCategory(next);
                  document.getElementById(`${titleId}-tab-${next}`)?.focus();
                }
              }}
            >
              {CATEGORY_LABELS[name]}
              {total !== null ? <span className="sn-tabs__count">{total}</span> : null}
            </button>
          );
        })}
      </div>

      {data && category === "hourly" ? (
        <div className="sn-queries__summary">
          <span>{asked.length === 1 ? "טבלה אחת" : `${asked.length} טבלאות`}</span>
          <span>סבב {everyHour(data.interval_minutes)}</span>
          {nextRound ? (
            <span>
              הסבב הבא ב-<bdi dir="ltr">{nextRound}</bdi>
            </span>
          ) : null}
          {updated ? <span>עודכן {updated.short}</span> : null}
          {data.tables.length > 0 ? (
            <GuideMark>
              <CadenceGuide
                tables={data.tables}
                rules={data.rules}
                intervalMinutes={data.interval_minutes}
              />
            </GuideMark>
          ) : null}
          {asked.length > 0 ? (
            <button
              type="button"
              className="sn-queries__refresh sn-queries__expand-all"
              aria-pressed={expandAll}
              onClick={() =>
                setAll((current) => ({ on: !current.on, presses: current.presses + 1 }))
              }
            >
              <ChevronIcon className="sn-queries__refresh-icon" />
              {expandAll ? "כווץ את כל ה-URLים" : "הצג את כל הURLים"}
            </button>
          ) : null}
        </div>
      ) : null}

      <div
        className="sn-queries__body"
        id={`${titleId}-panel`}
        role="tabpanel"
        aria-labelledby={`${titleId}-tab-${category}`}
        aria-busy={
          (category === "database" ? databaseTables.isFetching : query.isFetching)
            ? true
            : undefined
        }
      >
        {category === "database" ? (
          databaseTables.isPending ? (
            <div role="status" className="sn-queries__state">
              <span className="visually-hidden">סופר את הטבלאות…</span>
              {[0, 1, 2].map((index) => (
                <span key={index} className="skeleton sn-queries__skeleton" />
              ))}
            </div>
          ) : databaseTables.isError ? (
            <div role="alert" className="sn-queries__state">
              לא ניתן לטעון את רשימת הטבלאות.
              <button
                type="button"
                className="panel__retry"
                onClick={() => void databaseTables.refetch()}
              >
                ניסיון נוסף
              </button>
            </div>
          ) : (
            <DatabaseTablesPanel data={databaseTables.data} />
          )
        ) : query.isPending ? (
          <div role="status" className="sn-queries__state">
            <span className="visually-hidden">טוען את הבקשות…</span>
            {[0, 1, 2].map((index) => (
              <span key={index} className="skeleton sn-queries__skeleton" />
            ))}
          </div>
        ) : query.isError ? (
          <div role="alert" className="sn-queries__state">
            לא ניתן לטעון את רשימת הבקשות.
            <button type="button" className="panel__retry" onClick={() => void query.refetch()}>
              ניסיון נוסף
            </button>
          </div>
        ) : data && category === "general" ? (
          <>
            <GeneralSyncSummary
              general={data.general}
              format={(value) => formatWhen(value, timeZone)?.short ?? null}
            />
            {generalGroups.length > 0 ? (
              <ul className="sn-queries__list">{renderGroups(generalGroups)}</ul>
            ) : null}
          </>
        ) : data && data.tables.length === 0 ? (
          <p className="sn-queries__state" role="note">
            עדיין לא נשמרה אף בקשה. הסבב השעתי הבא ימלא את הרשימה.
          </p>
        ) : data ? (
          <>
            <section
              className="sn-cadence"
              data-cadence="hourly"
              aria-labelledby={`${titleId}-hourly`}
            >
              <h3 className="sn-cadence__title" id={`${titleId}-hourly`}>
                בקשות כל שעה
                <span className="sn-cadence__count">
                  {hourlyGroups.reduce((sum, group) => sum + group.tables.length, 0)}
                </span>
              </h3>
              <ul className="sn-queries__list">{renderGroups(hourlyGroups)}</ul>
            </section>
            <section
              className="sn-cadence"
              data-cadence="weekly"
              aria-labelledby={`${titleId}-weekly`}
            >
              <h3 className="sn-cadence__title" id={`${titleId}-weekly`}>
                בקשות שבועיות
                <span className="sn-cadence__count">
                  {weeklyGroups.reduce((sum, group) => sum + group.tables.length, 0)}
                </span>
              </h3>
              {weeklyGroups.length > 0 ? (
                <ul className="sn-queries__list">{renderGroups(weeklyGroups)}</ul>
              ) : (
                <p className="sn-cadence__empty">
                  עדיין לא נשמרה בקשה שבועית. היא תופיע כאן אחרי הקריאה הראשונה, למשל של
                  kb_category.
                </p>
              )}
            </section>
            <p className="sn-queries__note">
              הכתובות מוצגות כפי שהן נראות ביומן העסקאות של ServiceNow, בלי קידוד.{" "}
              {literalZone === "UTC"
                ? "הזמנים שבתוך הכתובת הם UTC - כך ServiceNow קורא את טקסט השאילתה, גם כשהחשבון מוגדר לשעון ישראל."
                : `הזמנים שבתוך הכתובת הם ב${zoneName(literalZone)}: הביטוי gs.dateGenerate מתפרש לפי אזור הזמן של חשבון ה-API.`}{" "}
              שעת הבקשה מוצגת בשעון המקומי.
            </p>
          </>
        ) : null}
      </div>
    </ModalDialog>
  );
}

/**
 * The mark beside the link to the instance: opens the window above.
 *
 * The same size and manner as the link, so the two read as a pair; a button, not a link, because it
 * opens something here rather than going somewhere.
 */
export function ServiceNowQueriesButton({ onOpen }: { onOpen: () => void }) {
  return (
    <button
      type="button"
      className="knowledge__link knowledge__link--button"
      aria-label={QUERIES_TITLE}
      title={QUERIES_TITLE}
      aria-haspopup="dialog"
      onClick={onOpen}
    >
      <QueryIcon className="knowledge__link-icon" />
    </button>
  );
}
