/**
 * Geometry for the coordination board, as pure functions.
 *
 * Kept apart from the components so the rules that decide where a card goes -
 * which dates it paints, which lane it takes, which column it shares - can be
 * tested without a browser, and so every view reads the same answer.
 *
 * **Chronological first, physical last.** Everything here is in chronological
 * order: date index 0 is the earliest date. Turning that into right-to-left
 * pixels happens once, at the rendering boundary, where the RTL grid does it.
 * Reversing the data here as well would reverse it twice.
 */

import type { ZonedDate } from "@/features/time-range/zonedTime";

import { isWeekend } from "./calendar";

// --- columns -------------------------------------------------------------------

/** Friday and Saturday stay on the board at half a weekday's width. */
export const WEEKDAY_WEIGHT = 1;
export const WEEKEND_WEIGHT = 0.5;

export function columnWeights(dates: ZonedDate[]): number[] {
  return dates.map((date) => (isWeekend(date) ? WEEKEND_WEIGHT : WEEKDAY_WEIGHT));
}

/**
 * Each date's physical edges on a board `width` wide, earliest date at the
 * right: `right(i) = W - W * P[i] / sum(w)`, `left(i) = W - W * (P[i] + w[i]) / sum(w)`.
 *
 * The rendered board expresses the same weights as a CSS grid template; this
 * is the arithmetic that template must agree with, stated where it can be
 * asserted.
 */
export function columnBoundaries(
  dates: ZonedDate[],
  width: number,
): { left: number; right: number }[] {
  const weights = columnWeights(dates);
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  let before = 0;
  return weights.map((weight) => {
    const right = width - (width * before) / total;
    const left = width - (width * (before + weight)) / total;
    before += weight;
    return { left, right };
  });
}

/**
 * The CSS grid columns for a set of dates, in RTL grid order: the first track
 * is the rightmost, so the earliest date lands on the right and a trailing
 * gutter track lands on the physical left.
 *
 * `minmax` floors keep a 21-date board legible; below them the board scrolls
 * rather than shrinking type into nothing. The floors keep the same 2:1 ratio
 * as the weights, so a narrow board still has half-width weekends.
 */
export function gridTemplate(dates: ZonedDate[], gutter: string | null): string {
  const tracks: string[] = columnWeights(dates).map((weight) =>
    weight === WEEKDAY_WEIGHT ? "minmax(5.25rem, 2fr)" : "minmax(2.625rem, 1fr)",
  );
  if (gutter) tracks.push(gutter);
  return tracks.join(" ");
}

/** The narrowest the board may get before it scrolls, in rem: the sum of the floors. */
export function gridMinWidthRem(dates: ZonedDate[], gutterRem: number): number {
  return columnWeights(dates).reduce(
    (sum, weight) => sum + (weight === WEEKDAY_WEIGHT ? 5.25 : 2.625),
    gutterRem,
  );
}

// --- date segments ----------------------------------------------------------------

export interface TimedActivity {
  key: string;
  start: number;
  end: number;
}

export interface DateSegment {
  key: string;
  /** First and last date index the card paints, inclusive. */
  first: number;
  last: number;
  continuesBefore: boolean;
  continuesAfter: boolean;
}

/**
 * The dates an activity paints on a board whose date `bounds` are given.
 *
 * Half-open throughout: an activity is on the board when
 * `start < rangeEnd && end > rangeStart`, and it paints a date when some of its
 * interval falls inside that date. An activity ending exactly at midnight does
 * not paint the day that midnight begins.
 */
export function segmentOn(activity: TimedActivity, bounds: number[]): DateSegment | null {
  const rangeStart = bounds[0]!;
  const rangeEnd = bounds[bounds.length - 1]!;
  if (!(activity.start < rangeEnd && activity.end > rangeStart)) return null;
  const start = Math.max(activity.start, rangeStart);
  const end = Math.min(activity.end, rangeEnd);
  let first = 0;
  let last = 0;
  for (let index = 0; index < bounds.length - 1; index += 1) {
    if (bounds[index]! <= start) first = index;
    if (bounds[index]! < end) last = index;
  }
  return {
    key: activity.key,
    first,
    last,
    continuesBefore: activity.start < rangeStart,
    continuesAfter: activity.end > rangeEnd,
  };
}

/**
 * Collision-free lanes over *painted* footprints.
 *
 * Two same-date activities take two lanes even when their hours do not meet,
 * because both cards fill that date's column. Order is start, then the longer
 * first, then identity - so the same data always packs the same way.
 */
export function allocateLanes<T extends { key: string; first: number; last: number }>(
  segments: T[],
): { lanes: Map<string, number>; count: number } {
  const ordered = [...segments].sort(
    (a, b) =>
      a.first - b.first ||
      b.last - b.first - (a.last - a.first) ||
      (a.key < b.key ? -1 : a.key > b.key ? 1 : 0),
  );
  const laneEnds: number[] = [];
  const lanes = new Map<string, number>();
  for (const segment of ordered) {
    let lane = laneEnds.findIndex((end) => end < segment.first);
    if (lane === -1) {
      lane = laneEnds.length;
      laneEnds.push(segment.last);
    } else {
      laneEnds[lane] = segment.last;
    }
    lanes.set(segment.key, lane);
  }
  return { lanes, count: laneEnds.length };
}

// --- the day view -------------------------------------------------------------------

export interface DayBlock {
  key: string;
  /** Pixels from the top of the day. */
  top: number;
  /** The true height of the interval. */
  height: number;
  /** The height actually painted - never less than the readable minimum. */
  paintedHeight: number;
  /** Column within its overlap group, 0 at the inline start (physical right). */
  column: number;
  /** How many columns its overlap group needs. */
  columns: number;
  continuesBefore: boolean;
  continuesAfter: boolean;
}

/**
 * Place a day's activities on a vertical time axis, `heightPx` tall.
 *
 * Position comes from instants, not wall-clock hours, so a 23- or 25-hour day
 * is scaled truthfully. Overlap is computed on the *painted* box: a short
 * activity drawn at the readable minimum height occupies that much of the
 * column, and a neighbour that would sit under its label gets a column of its
 * own rather than being covered.
 */
export function layoutDay(
  activities: TimedActivity[],
  dayStart: number,
  dayEnd: number,
  heightPx: number,
  minHeightPx: number,
): DayBlock[] {
  const scale = heightPx / (dayEnd - dayStart);
  const blocks: (DayBlock & { bottom: number })[] = [];
  for (const activity of activities) {
    if (!(activity.start < dayEnd && activity.end > dayStart)) continue;
    const start = Math.max(activity.start, dayStart);
    const end = Math.min(activity.end, dayEnd);
    const height = (end - start) * scale;
    const paintedHeight = Math.max(height, minHeightPx);
    const top = Math.min((start - dayStart) * scale, heightPx - paintedHeight);
    blocks.push({
      key: activity.key,
      top,
      height,
      paintedHeight,
      column: 0,
      columns: 1,
      continuesBefore: activity.start < dayStart,
      continuesAfter: activity.end > dayEnd,
      bottom: top + paintedHeight,
    });
  }
  blocks.sort((a, b) => a.top - b.top || b.bottom - a.bottom || (a.key < b.key ? -1 : 1));

  let group: typeof blocks = [];
  let groupBottom = -Infinity;
  let columnBottoms: number[] = [];
  const close = () => {
    for (const block of group) block.columns = columnBottoms.length;
  };
  for (const block of blocks) {
    if (block.top >= groupBottom) {
      close();
      group = [];
      columnBottoms = [];
    }
    let column = columnBottoms.findIndex((bottom) => bottom <= block.top);
    if (column === -1) {
      column = columnBottoms.length;
      columnBottoms.push(block.bottom);
    } else {
      columnBottoms[column] = block.bottom;
    }
    block.column = column;
    group.push(block);
    groupBottom = Math.max(groupBottom, block.bottom);
  }
  close();
  return blocks.map(({ bottom: _bottom, ...block }) => block);
}

/** One tick per elapsed hour, from the day's first instant - never from wall-clock hours. */
export function hourTicks(dayStart: number, dayEnd: number): number[] {
  const ticks: number[] = [];
  for (let instant = dayStart; instant < dayEnd; instant += 3_600_000) ticks.push(instant);
  return ticks;
}
