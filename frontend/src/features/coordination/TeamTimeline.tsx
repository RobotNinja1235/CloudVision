import type { CSSProperties } from "react";

import type { CoordinationActivity } from "@/types/coordination";

import { ActivityCard, PresetName } from "./ActivityCard";
import {
  HEBREW_WEEKDAYS,
  dayBoundaries,
  hebrewDayRange,
  isWeekend,
  shortDate,
  type VisibleRange,
} from "./calendar";
import {
  allocateLanes,
  gridMinWidthRem,
  gridTemplate,
  segmentOn,
  type DateSegment,
} from "./layout";
import { PRESET_LABELS, type WeekOffset } from "./selection";
import { NO_TEAM_LABEL, teamKey, type TeamPalette } from "./teamPalette";
import { usePaletteFor } from "./teamPaletteContext";
import { dayOfWeek, type ZonedDate } from "@/features/time-range/zonedTime";

/**
 * The team timeline: one to four weeks of dates across, one band per team down.
 *
 * **Dates, not hours.** A column is a local date. A same-day activity fills its
 * date's column and prints its hours; a multi-day one spans every date its
 * interval touches. On a 21-date board an hour-proportional bar for a
 * two-hour change would be a sliver nobody could read or click - the day view
 * is where hours are drawn to scale.
 *
 * **One grid template for everything.** The week headers, the date headers and
 * every team band share the same column tracks, so a card, the date above it
 * and the grid line beside it cannot drift apart. In the RTL grid the first
 * track is the rightmost: the earliest date is on the right, and the team
 * gutter - the last track - is on the physical left, as in the reference.
 *
 * **Bands are as tall as their own lanes.** A team with one activity is one
 * lane tall; a team running three things at once is three. No band is padded
 * to match the tallest, which is where the large empty bands came from.
 */

const GUTTER = "minmax(9.75rem, 10.5rem)";

const sameDate = (a: ZonedDate, b: ZonedDate) =>
  a.year === b.year && a.month === b.month && a.day === b.day;

interface Band {
  key: string;
  label: string;
  accent: string;
  lanes: number;
  cards: { activity: CoordinationActivity; segment: DateSegment; lane: number }[];
}

function buildBands(
  activities: CoordinationActivity[],
  bounds: number[],
  paletteFor: (team: string | null) => TeamPalette,
): Band[] {
  const byTeam = new Map<
    string,
    { label: string | null; items: { activity: CoordinationActivity; segment: DateSegment }[] }
  >();
  for (const activity of activities) {
    const segment = segmentOn(
      {
        key: activity.sys_id,
        start: Date.parse(activity.planned_start),
        end: Date.parse(activity.planned_end),
      },
      bounds,
    );
    if (!segment) continue;
    const key = teamKey(activity.team) ?? "";
    const entry = byTeam.get(key) ?? { label: activity.team?.trim() ?? null, items: [] };
    entry.items.push({ activity, segment });
    byTeam.set(key, entry);
  }

  const bands: Band[] = [];
  for (const [key, entry] of byTeam) {
    const { lanes, count } = allocateLanes(entry.items.map((item) => item.segment));
    bands.push({
      key,
      label: entry.label ?? NO_TEAM_LABEL,
      accent: paletteFor(entry.label).accent,
      lanes: count,
      cards: entry.items.map((item) => ({ ...item, lane: lanes.get(item.segment.key) ?? 0 })),
    });
  }
  // Alphabetical by team, stable across refreshes; unassigned work last.
  return bands.sort((a, b) =>
    a.key === ""
      ? 1
      : b.key === ""
        ? -1
        : a.label.localeCompare(b.label, "en", { sensitivity: "base" }),
  );
}

export interface TeamTimelineProps {
  range: VisibleRange;
  activities: CoordinationActivity[];
  timeZone: string;
  onOpen: (sysId: string) => void;
  showWeekGroups: boolean;
  selectedSysId: string | null;
  loading: boolean;
  /** A week header was clicked: show that relative week alone. */
  onSelectWeek?: (week: WeekOffset) => void;
  /** A date header was clicked: show that day. */
  onSelectDay?: (date: ZonedDate) => void;
  /** The date that is today, in the application zone; its column is tinted. */
  today?: ZonedDate | null;
}

export function TeamTimeline({
  range,
  activities,
  timeZone,
  onOpen,
  showWeekGroups,
  selectedSysId,
  loading,
  onSelectWeek,
  onSelectDay,
  today = null,
}: TeamTimelineProps) {
  const dates = range.dates;
  const bounds = dayBoundaries(dates, timeZone);
  const paletteFor = usePaletteFor();
  const bands = loading ? [] : buildBands(activities, bounds, paletteFor);
  const gutterColumn = dates.length + 1;
  const style = {
    "--coord-cols": gridTemplate(dates, GUTTER),
    minWidth: `${gridMinWidthRem(dates, 9.75)}rem`,
  } as CSSProperties;
  const cellClass = (date: ZonedDate, index: number, base: string) =>
    [
      base,
      isWeekend(date) ? `${base}--weekend` : "",
      today && sameDate(date, today) ? `${base}--today` : "",
      index > 0 && dayOfWeek(date) === 0 ? `${base}--week-start` : "",
    ]
      .filter(Boolean)
      .join(" ");

  return (
    <section
      className="coord-board coord-board--timeline"
      aria-label="לוח פעילויות לפי צוות"
      aria-busy={loading}
    >
      <div className="coord-scroll">
        <div className="coord-grid" style={style}>
          {showWeekGroups ? (
            <div className="coord-row coord-row--weeks">
              {range.weeks.map((week, index) => {
                const offset = week.offset;
                const text = (
                  <>
                    {offset !== null ? <PresetName label={PRESET_LABELS[offset]} /> : null}
                    {` (${hebrewDayRange(week.dates[0]!, week.dates[6]!)})`}
                  </>
                );
                return (
                  <div
                    key={index}
                    className={`coord-weekhead${offset !== null && onSelectWeek ? " coord-head--clickable" : ""}`}
                    style={{ gridColumn: `${index * 7 + 1} / span 7` }}
                  >
                    {offset !== null && onSelectWeek ? (
                      <button
                        type="button"
                        className="coord-headbutton"
                        title="הצגת שבוע זה בלבד"
                        onClick={() => onSelectWeek(offset)}
                      >
                        {text}
                      </button>
                    ) : (
                      text
                    )}
                  </div>
                );
              })}
              <div
                className="coord-gutter coord-gutter--head"
                style={{ gridColumn: gutterColumn }}
              />
            </div>
          ) : null}

          <div className="coord-row coord-row--days">
            {dates.map((date, index) => {
              const text = (
                <>
                  <span className="coord-dayhead__name">{HEBREW_WEEKDAYS[dayOfWeek(date)]}</span>{" "}
                  <span className="coord-dayhead__date" dir="ltr">
                    {shortDate(date)}
                  </span>
                </>
              );
              return (
                <div
                  key={index}
                  className={`${cellClass(date, index, "coord-dayhead")}${onSelectDay ? " coord-head--clickable" : ""}`}
                  style={{ gridColumn: index + 1 }}
                >
                  {onSelectDay ? (
                    <button
                      type="button"
                      className="coord-headbutton coord-headbutton--day"
                      title="הצגת יום זה"
                      onClick={() => onSelectDay(date)}
                    >
                      {text}
                    </button>
                  ) : (
                    text
                  )}
                </div>
              );
            })}
            <div className="coord-gutter coord-gutter--head" style={{ gridColumn: gutterColumn }} />
          </div>

          {loading
            ? [0, 1, 2].map((row) => (
                <div
                  key={row}
                  className="coord-row coord-band coord-band--loading"
                  style={{ gridTemplateRows: "0.3rem var(--coord-card-h) 0.3rem" }}
                >
                  <div
                    className="coord-gutter"
                    style={{ gridColumn: gutterColumn, gridRow: "1 / -1" }}
                  >
                    <span className="skeleton coord-skeleton-label" />
                  </div>
                  {dates.map((date, index) => (
                    <div
                      key={index}
                      className={cellClass(date, index, "coord-cell")}
                      style={{ gridColumn: index + 1, gridRow: "1 / -1" }}
                    />
                  ))}
                  <span
                    className="skeleton coord-skeleton-card"
                    style={{ gridColumn: `${((row * 2) % dates.length) + 1} / span 2`, gridRow: 2 }}
                  />
                </div>
              ))
            : null}

          {!loading && bands.length === 0 ? (
            <div className="coord-row coord-empty-row">
              <p className="coord-empty" style={{ gridColumn: `1 / ${gutterColumn + 1}` }}>
                אין פעילויות בטווח התאריכים שנבחר
              </p>
            </div>
          ) : null}

          {bands.map((band) => (
            <div
              key={band.key}
              className="coord-row coord-band"
              style={{
                // A lane is at least one card tall and grows with the longest
                // title in it: names are shown in full, never cut to "…".
                gridTemplateRows: `0.3rem repeat(${band.lanes}, minmax(var(--coord-card-h), auto)) 0.3rem`,
              }}
              aria-label={`צוות ${band.label}`}
              role="group"
            >
              <div className="coord-gutter" style={{ gridColumn: gutterColumn, gridRow: "1 / -1" }}>
                <span
                  className="coord-gutter__dot"
                  style={{ background: band.accent }}
                  aria-hidden="true"
                />
                <bdi className="coord-gutter__name">{band.label}</bdi>
              </div>
              {dates.map((date, index) => (
                <div
                  key={index}
                  aria-hidden="true"
                  className={cellClass(date, index, "coord-cell")}
                  style={{ gridColumn: index + 1, gridRow: "1 / -1" }}
                />
              ))}
              {band.cards.map(({ activity, segment, lane }) => (
                <ActivityCard
                  key={activity.sys_id}
                  activity={activity}
                  timeZone={timeZone}
                  onOpen={onOpen}
                  variant="timeline"
                  continuesBefore={segment.continuesBefore}
                  continuesAfter={segment.continuesAfter}
                  selected={activity.sys_id === selectedSysId}
                  style={{
                    gridColumn: `${segment.first + 1} / ${segment.last + 2}`,
                    gridRow: lane + 2,
                  }}
                />
              ))}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
