import { bidiDir } from "@/components/bidi";
import { dayOfWeek, zonedDateAt, type ZonedDate } from "@/features/time-range/zonedTime";
import type { FieldValue } from "@/types/coordination";

import { HEBREW_WEEKDAYS, clockTime, fullDateTime } from "./calendar";
import { ClockIcon } from "./recordIcons";
import { buildRibbon, durationDisagrees, standing } from "./schedule";
import { formatDurationLong } from "./text";
import { EMPTY, TechName } from "./Value";

/**
 * An activity's schedule, drawn as one thing.
 *
 * The start, the end and the planned duration are one fact written three ways - the
 * duration is always the gap between the two dates - so the record does not list them
 * as three unrelated fields. It draws the interval: the start on the reading side,
 * the end opposite, the length between them in a pill, and under it a ruler of the
 * days the activity touches with the activity marked on it, so *when in the day* it
 * happens (the small hours, working hours, across midnight) is seen and not worked
 * out. A thin line marks the clock when it falls inside the ruler, and a sentence says
 * where the activity stands - from its *status*, not from the dates alone: not approved
 * yet and when it is (was) to start, approved and not started, in execution, or closed
 * and how long ago.
 *
 * Every value is still there as text, under its ServiceNow label and - when the reader
 * asked for names - its technical name, so nothing is only in the picture. If the
 * stated duration disagrees with the gap between the dates the page says so quietly
 * and shows both.
 */

interface Parts {
  weekday: string;
  date: string;
  time: string;
}

function parts(ms: number, timeZone: string): Parts {
  const day: ZonedDate = zonedDateAt(ms, timeZone);
  return {
    weekday: `יום ${HEBREW_WEEKDAYS[dayOfWeek(day)]}`,
    date: fullDateTime(ms, timeZone).split(" ")[0]!,
    time: clockTime(ms, timeZone),
  };
}

function instantOf(field: FieldValue | null | undefined): number | null {
  if (!field?.value) return null;
  const parsed = Date.parse(field.value);
  return Number.isNaN(parsed) ? null : parsed;
}

function Point({
  field,
  parsed,
  edge,
  muteDate,
  showNames,
}: {
  field: FieldValue | null;
  parsed: Parts | null;
  edge: "start" | "end";
  muteDate: boolean;
  showNames: boolean;
}) {
  return (
    <div className={`coord-sched__point coord-sched__point--${edge}`} data-field={field?.name}>
      <span className="coord-sched__caption">
        <span dir="rtl">{edge === "start" ? "תאריך התחלה מתוכנן" : "תאריך סיום מתוכנן"}</span>
        {showNames && field ? <TechName name={field.name} /> : null}
      </span>
      {parsed ? (
        <>
          <span className="coord-sched__time">{parsed.time}</span>
          <span className="coord-sched__weekday">{parsed.weekday}</span>
          <span className={`coord-sched__date${muteDate ? " coord-sched__date--muted" : ""}`}>
            {parsed.date}
          </span>
        </>
      ) : (
        <span className="coord-value coord-value--empty">{EMPTY}</span>
      )}
    </div>
  );
}

export function ScheduleRibbon({
  start,
  duration,
  end,
  timeZone,
  showNames,
  state,
  stateSince,
  now = Date.now(),
}: {
  start: FieldValue | null;
  duration: FieldValue | null;
  end: FieldValue | null;
  timeZone: string;
  showNames: boolean;
  /** The activity's status (`u_state`), which decides what the sentence says. */
  state: number | null;
  /** When the activity entered that status, ISO; null when CloudVision never saw it. */
  stateSince: string | null;
  /** The clock the schedule is read against. The real one by default. */
  now?: number;
}) {
  const startMs = instantOf(start);
  const endMs = instantOf(end);
  const statedSeconds =
    duration?.value !== null && duration?.value !== undefined ? Number(duration.value) : NaN;
  const stated = Number.isFinite(statedSeconds) ? statedSeconds : null;
  // The pill says the stated duration, or - when there is none - the gap itself.
  const length =
    stated ??
    (startMs !== null && endMs !== null && endMs > startMs ? (endMs - startMs) / 1000 : null);
  if (startMs === null && endMs === null && length === null) return null;

  const ribbon =
    startMs !== null && endMs !== null ? buildRibbon(startMs, endMs, now, timeZone) : null;
  const sinceMs = stateSince === null ? null : Date.parse(stateSince);
  const where = standing({
    state,
    start: startMs,
    now,
    timeZone,
    stateSince: sinceMs === null || Number.isNaN(sinceMs) ? null : sinceMs,
  });
  const disagrees =
    startMs !== null &&
    endMs !== null &&
    stated !== null &&
    durationDisagrees(startMs, endMs, stated);

  return (
    <section className="coord-sched" aria-label="לוח זמנים של הפעילות">
      <Point
        field={start}
        parsed={startMs === null ? null : parts(startMs, timeZone)}
        edge="start"
        muteDate={false}
        showNames={showNames}
      />

      <div className="coord-sched__track" data-field={duration?.name}>
        <span className="coord-sched__caption">
          <span dir={bidiDir(duration?.label ?? "משך מתוכנן")}>
            {duration?.label ?? "משך מתוכנן"}
          </span>
          {showNames && duration ? <TechName name={duration.name} /> : null}
        </span>
        <span className="coord-sched__pill">
          <ClockIcon className="coord-sched__pill-icon" />
          {length === null ? EMPTY : formatDurationLong(length)}
        </span>

        {where ? (
          <span className={`coord-sched__standing coord-sched__standing--${where.kind}`}>
            {where.kind === "running" ? (
              <span className="coord-sched__live" aria-hidden="true" />
            ) : null}
            {where.text}
          </span>
        ) : null}
        {disagrees && startMs !== null && endMs !== null ? (
          <span className="coord-sched__warn" role="note">
            {`הפרש התאריכים הוא ${formatDurationLong((endMs - startMs) / 1000)}, שונה מהמשך המתוכנן`}
          </span>
        ) : null}
      </div>

      <Point
        field={end}
        parsed={endMs === null ? null : parts(endMs, timeZone)}
        edge="end"
        muteDate={ribbon?.sameDay === true}
        showNames={showNames}
      />
    </section>
  );
}
