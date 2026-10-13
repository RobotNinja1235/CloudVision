import { useEffect, useRef, useState } from "react";

import type { CoordinationActivity } from "@/types/coordination";

import { ActivityCard } from "./ActivityCard";
import { clockTime } from "./calendar";
import { hourTicks, layoutDay } from "./layout";

/**
 * One day on a true vertical time axis.
 *
 * Unlike the reference picture, whose cards float at hours unrelated to the
 * times printed on them, a card's top and height here *are* its start and
 * duration, measured in elapsed time from the day's first instant - so a
 * 23- or 25-hour day is drawn at its real length. Activities that overlap in
 * time, from any team, take separate columns and never cover each other.
 *
 * The hour gutter is on the physical left, as in the reference. The whole day
 * is reachable by scrolling. It opens at 06:00, as the reference does, and any
 * activity outside the visible hours is announced by a button above or below
 * the grid - overnight work is never silently out of view.
 */

/** Pixels per elapsed hour: 06:00 - 22:00 fits a reference-sized screen. */
const HOUR_PX = 37;
/** Where the day view opens. */
const OPEN_AT_HOUR = 6;
/** The shortest a card is drawn, so a five-minute activity stays clickable. */
const MIN_CARD_PX = 30;

export interface DayGridProps {
  dayStart: number;
  dayEnd: number;
  activities: CoordinationActivity[];
  timeZone: string;
  onOpen: (sysId: string) => void;
  selectedSysId: string | null;
  loading: boolean;
  /** The day shown is today: the whole column is tinted. */
  isToday?: boolean;
}

function tickLabels(ticks: number[], timeZone: string): string[] {
  const plain = ticks.map((tick) => clockTime(tick, timeZone));
  const repeated = new Set(plain.filter((label, index) => plain.indexOf(label) !== index));
  if (repeated.size === 0) return plain;
  // A repeated hour - the night clocks go back - is two different hours.
  // Name each by its offset so the two are never the same label.
  const offset = new Intl.DateTimeFormat("en-US", { timeZone, timeZoneName: "shortOffset" });
  return ticks.map((tick, index) => {
    const label = plain[index]!;
    if (!repeated.has(label)) return label;
    const zone =
      offset.formatToParts(new Date(tick)).find((part) => part.type === "timeZoneName")?.value ??
      "";
    return `${label} ${zone}`;
  });
}

export function DayGrid({
  dayStart,
  dayEnd,
  activities,
  timeZone,
  onOpen,
  selectedSysId,
  loading,
  isToday = false,
}: DayGridProps) {
  const hours = (dayEnd - dayStart) / 3_600_000;
  const height = hours * HOUR_PX;
  const ticks = hourTicks(dayStart, dayEnd);
  const labels = tickLabels(ticks, timeZone);
  const byKey = new Map(activities.map((activity) => [activity.sys_id, activity]));
  const blocks = loading
    ? []
    : layoutDay(
        activities.map((a) => ({
          key: a.sys_id,
          start: Date.parse(a.planned_start),
          end: Date.parse(a.planned_end),
        })),
        dayStart,
        dayEnd,
        height,
        MIN_CARD_PX,
      );

  const scrollRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ top: 0, height: 0 });
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    // Located by the tick that reads 06:00, not by six hours of elapsed time:
    // on the night clocks change, 06:00 is not six hours after midnight.
    const tick = ticks.findIndex((instant) => clockTime(instant, timeZone) === "06:00");
    element.scrollTop = Math.max(0, (tick === -1 ? OPEN_AT_HOUR : tick) * HOUR_PX - 10);
    setView({ top: element.scrollTop, height: element.clientHeight });
    // Only when the day changes: re-scrolling on every refresh would yank the
    // reader away from where they were looking.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dayStart]);

  // The day opens at 06:00, so work outside the visible hours is announced
  // rather than left for the reader to discover by scrolling.
  // "Out of view" includes a card showing only a sliver, which nobody reads.
  const SLIVER = 16;
  const above = blocks.filter((block) => block.top + block.paintedHeight <= view.top + SLIVER);
  const below = view.height
    ? blocks.filter((block) => block.top >= view.top + view.height - SLIVER)
    : [];
  const scrollTo = (top: number) => {
    scrollRef.current?.scrollTo({ top: Math.max(0, top - 8) });
  };

  return (
    <section
      className={`coord-board coord-day${isToday ? " coord-day--today" : ""}`}
      aria-label="לוח פעילויות יומי"
      aria-busy={loading}
    >
      {above.length > 0 ? (
        <button
          type="button"
          className="coord-day__more coord-day__more--above"
          onClick={() => scrollTo(Math.min(...above.map((block) => block.top)))}
        >
          {`↑ ${above.length} ${above.length === 1 ? "פעילות מוקדמת יותר" : "פעילויות מוקדמות יותר"}`}
        </button>
      ) : null}
      {below.length > 0 ? (
        <button
          type="button"
          className="coord-day__more coord-day__more--below"
          onClick={() => scrollTo(Math.min(...below.map((block) => block.top)))}
        >
          {`↓ ${below.length} ${below.length === 1 ? "פעילות מאוחרת יותר" : "פעילויות מאוחרות יותר"}`}
        </button>
      ) : null}
      <div
        className="coord-day__scroll"
        ref={scrollRef}
        onScroll={(event) =>
          setView({ top: event.currentTarget.scrollTop, height: event.currentTarget.clientHeight })
        }
      >
        <div className="coord-day__canvas" style={{ height }}>
          <div className="coord-day__area">
            {ticks.map((tick, index) => (
              <div
                key={tick}
                className="coord-day__line"
                style={{ top: index * HOUR_PX }}
                aria-hidden="true"
              />
            ))}
            {!loading && blocks.length === 0 ? (
              <p className="coord-empty coord-day__empty">אין פעילויות ביום זה</p>
            ) : null}
            {blocks.map((block) => {
              const activity = byKey.get(block.key)!;
              const width = 100 / block.columns;
              return (
                <ActivityCard
                  key={block.key}
                  activity={activity}
                  timeZone={timeZone}
                  onOpen={onOpen}
                  variant="day"
                  continuesBefore={block.continuesBefore}
                  continuesAfter={block.continuesAfter}
                  selected={block.key === selectedSysId}
                  trueHeightPx={block.paintedHeight > block.height ? block.height : undefined}
                  style={{
                    top: block.top,
                    height: block.paintedHeight,
                    // Column 0 at the physical right: the page is RTL, and the
                    // first of a set of concurrent activities reads first.
                    right: `calc(${block.column * width}% + 2px)`,
                    width: `calc(${width}% - 4px)`,
                  }}
                />
              );
            })}
            {loading ? <span className="skeleton coord-skeleton-day" /> : null}
          </div>
          <div className="coord-day__gutter" aria-hidden="true">
            {labels.map((label, index) => (
              <span
                key={ticks[index]}
                className="coord-day__tick"
                style={{ top: index * HOUR_PX }}
                dir="ltr"
              >
                {label}
              </span>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
