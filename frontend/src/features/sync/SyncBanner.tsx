import { type SyncHealth, type SyncProblem, useSyncHealth } from "@/api/syncHealth";
import { useAppTimeZone } from "@/api/uiConfig";

import { behindText } from "./behind";

/**
 * The notice that the system is not synchronised (the owner, 2026-11-07).
 *
 * A system that stopped for a while and came back has to say so, on every page, until the first round
 * after the gap has been read - and say what it will do: the next round reads everything that changed
 * since the position it stopped at, once, on its own hour. Nothing here asks the person to press
 * anything, and nothing is asked of ServiceNow: the backend answers from what it stored.
 *
 * It says nothing while the data is current, nothing where there is no ServiceNow to be behind, and
 * nothing when it cannot find out (a diagnostic must never be what takes a page down, or what claims
 * something it has not checked).
 */

function moment(value: string | null, timeZone: string): string | null {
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
  });
  const time = when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
  return `${date} ${time}`;
}

function clock(value: string | null, timeZone: string): string | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  return when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
}

/** What each source is called when it is named in the notice. */
function sourceName(source: string): string {
  return source === "activity_children" ? "מחזור הפעילויות" : source;
}

function Problems({ problems }: { problems: SyncProblem[] }) {
  if (problems.length === 0) {
    return null;
  }
  return (
    <ul className="sync-banner__problems">
      {problems.map((problem) => (
        <li
          key={problem.source}
          className="sync-banner__problem"
          title={problem.last_error ?? undefined}
        >
          <bdi dir="ltr">{sourceName(problem.source)}</bdi>
          {problem.last_status === "failed" ? " · נכשל" : ""}
        </li>
      ))}
    </ul>
  );
}

function headline(health: SyncHealth): string {
  if (health.state === "never_synced") {
    return "טרם הושלם סנכרון ראשון עם ServiceNow";
  }
  return health.state === "out_of_sync"
    ? "המערכת לא מסונכרנת עם ServiceNow"
    : "הסנכרון עם ServiceNow מתעכב";
}

/** The states the notice speaks of; any other state - or a body that is not a report - is silence. */
const SPOKEN_STATES: readonly string[] = ["delayed", "out_of_sync", "never_synced"];

/**
 * Whether the payload is a report the notice can draw.
 *
 * A diagnostic must never be the thing that takes a page down: this notice is on every page, so an
 * unrecognised body (an older server, a proxy's error page, a test double that answers everything with
 * `{}`) is treated like a failed request - it says nothing.
 */
function isReport(value: unknown): value is SyncHealth {
  const candidate = value as Partial<SyncHealth> | null | undefined;
  return (
    typeof candidate?.state === "string" &&
    SPOKEN_STATES.includes(candidate.state) &&
    Array.isArray(candidate.problems) &&
    typeof candidate.missed_rounds === "number"
  );
}

export function SyncBanner() {
  const health = useSyncHealth();
  const timeZone = useAppTimeZone();
  const data = health.data;

  if (health.isError || !isReport(data)) {
    return null;
  }

  const last = moment(data.last_success_at, timeZone);
  const next = clock(data.next_round_at, timeZone);
  const from = moment(data.resumes_from, timeZone);
  const severe = data.state !== "delayed";

  return (
    <section
      className={`sync-banner sync-banner--${severe ? "out" : "late"}`}
      role={severe ? "alert" : "status"}
      aria-label="מצב הסנכרון עם ServiceNow"
    >
      <p className="sync-banner__headline">{headline(data)}</p>
      <p className="sync-banner__line">
        {data.state === "never_synced"
          ? "הנתונים שמוצגים עלולים להיות חלקיים."
          : "הנתונים שמוצגים עלולים להיות לא מעודכנים."}
        {last && data.behind_minutes !== null ? (
          <>
            {" "}
            הסנכרון האחרון הצליח ב-<bdi dir="ltr">{last}</bdi>, לפני{" "}
            {behindText(data.behind_minutes)}
            {data.missed_rounds > 0
              ? data.missed_rounds === 1
                ? ", וסבב אחד לא הושלם."
                : `, ו-${data.missed_rounds} סבבים לא הושלמו.`
              : "."}
          </>
        ) : null}
      </p>
      <p className="sync-banner__line">
        {next ? (
          <>
            הסבב הבא ב-<bdi dir="ltr">{next}</bdi> ימשוך{" "}
          </>
        ) : (
          "הסבב הבא ימשוך "
        )}
        {from ? (
          <>
            את כל מה שהשתנה מאז <bdi dir="ltr">{from}</bdi>.
          </>
        ) : (
          "את כל מה שהשתנה מאז הסנכרון האחרון."
        )}{" "}
        אין צורך לעשות דבר.
      </p>
      <Problems problems={data.problems} />
    </section>
  );
}
