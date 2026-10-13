import type { CSSProperties } from "react";

import { dayOfWeek, type ZonedDate } from "@/features/time-range/zonedTime";
import type { CoordinationActivity } from "@/types/coordination";

import { ActivityCard } from "./ActivityCard";
import { HEBREW_WEEKDAYS, dayBoundaries, isWeekend, type VisibleRange } from "./calendar";
import {
  allocateLanes,
  gridMinWidthRem,
  gridTemplate,
  segmentOn,
  type DateSegment,
} from "./layout";

/**
 * A real month: complete Sunday-to-Saturday rows, Sunday on the right, the
 * leading and trailing dates of the neighbouring months muted but live.
 *
 * Each week row is its own grid on the same weighted tracks as the timeline -
 * half-width Friday and Saturday included. A multi-day activity is one
 * connected card across the dates it touches in that row, and continues into
 * the next row at the break, with its continuation marked; both pieces open the
 * same record.
 *
 * There is no "+3 more". A date with ten activities makes its week row taller,
 * and the month scrolls; a count that hides the eleventh activity is the one
 * thing this view may not do.
 */

export interface MonthCalendarProps {
  range: VisibleRange;
  activities: CoordinationActivity[];
  timeZone: string;
  onOpen: (sysId: string) => void;
  selectedSysId: string | null;
  loading: boolean;
  /** The date that is today, in the application zone; its cell is tinted. */
  today?: ZonedDate | null;
}

export function MonthCalendar({
  range,
  activities,
  timeZone,
  onOpen,
  selectedSysId,
  loading,
  today = null,
}: MonthCalendarProps) {
  const template = gridTemplate(range.weeks[0]!.dates, null);
  const style = {
    "--coord-cols": template,
    minWidth: `${gridMinWidthRem(range.weeks[0]!.dates, 0)}rem`,
  } as CSSProperties;
  const focus = range.month;

  return (
    <section
      className="coord-board coord-month"
      aria-label="לוח פעילויות חודשי"
      aria-busy={loading}
    >
      <div className="coord-scroll">
        <div className="coord-grid" style={style}>
          <div className="coord-row coord-row--days">
            {range.weeks[0]!.dates.map((date, index) => (
              <div
                key={index}
                className={`coord-dayhead coord-dayhead--month${isWeekend(date) ? " coord-dayhead--weekend" : ""}`}
                style={{ gridColumn: index + 1 }}
              >
                <span className="coord-dayhead__name">{HEBREW_WEEKDAYS[dayOfWeek(date)]}</span>
              </div>
            ))}
          </div>

          {range.weeks.map((week, weekIndex) => {
            const bounds = dayBoundaries(week.dates, timeZone);
            const placed: { activity: CoordinationActivity; segment: DateSegment }[] = [];
            if (!loading) {
              for (const activity of activities) {
                const segment = segmentOn(
                  {
                    key: activity.sys_id,
                    start: Date.parse(activity.planned_start),
                    end: Date.parse(activity.planned_end),
                  },
                  bounds,
                );
                if (segment) placed.push({ activity, segment });
              }
            }
            const { lanes, count } = allocateLanes(placed.map((item) => item.segment));
            return (
              <div
                key={weekIndex}
                className="coord-row coord-month__week"
                style={{
                  gridTemplateRows: `2rem repeat(${count}, minmax(var(--coord-card-h), auto)) minmax(0.5rem, 1fr)`,
                }}
              >
                {week.dates.map((date, index) => {
                  const outside =
                    focus !== null && (date.month !== focus.month || date.year !== focus.year);
                  const isToday =
                    today !== null &&
                    date.year === today.year &&
                    date.month === today.month &&
                    date.day === today.day;
                  return (
                    <div
                      key={index}
                      className={[
                        "coord-cell",
                        "coord-month__cell",
                        isWeekend(date) ? "coord-cell--weekend" : "",
                        isToday ? "coord-cell--today" : "",
                        outside ? "coord-month__cell--outside" : "",
                      ]
                        .filter(Boolean)
                        .join(" ")}
                      style={{ gridColumn: index + 1, gridRow: "1 / -1" }}
                    >
                      <span
                        className={`coord-month__date${isToday ? " coord-month__date--today" : ""}`}
                        aria-hidden={outside ? "true" : undefined}
                      >
                        {date.day}
                      </span>
                    </div>
                  );
                })}
                {placed.map(({ activity, segment }) => (
                  <ActivityCard
                    key={activity.sys_id}
                    activity={activity}
                    timeZone={timeZone}
                    onOpen={onOpen}
                    variant="month"
                    continuesBefore={segment.continuesBefore}
                    continuesAfter={segment.continuesAfter}
                    selected={activity.sys_id === selectedSysId}
                    style={{
                      gridColumn: `${segment.first + 1} / ${segment.last + 2}`,
                      gridRow: (lanes.get(activity.sys_id) ?? 0) + 2,
                    }}
                  />
                ))}
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
