import type { TimePreset } from "@/types/timeRange";
import { TIME_PRESET_LABELS, TIME_PRESETS } from "@/types/timeRange";

import { useTimeRange } from "./timeRangeState";

/**
 * The shared dashboard time filter.
 *
 * Shared code, not a widget owned by whichever dashboard is built first. Every
 * Cloud Statistics page mounts this same control and receives the same
 * resolved range, so "last month" cannot come to mean two things.
 *
 * The custom date inputs are inclusive, as a person reads a date range. The
 * conversion to an exclusive upper bound happens in the resolver, not here -
 * this component never does date arithmetic.
 */
export function TimeRangeSelector() {
  const { preset, custom, range, error, timezone, setPreset, setCustom } = useTimeRange();

  return (
    <section className="time-range" aria-label="מסנן טווח זמן">
      <div className="time-range__presets">
        <label className="time-range__label" htmlFor="time-range-preset">
          טווח זמן
        </label>
        <select
          id="time-range-preset"
          className="time-range__select"
          value={preset}
          onChange={(event) => setPreset(event.target.value as TimePreset)}
        >
          {TIME_PRESETS.map((option) => (
            <option key={option} value={option}>
              {TIME_PRESET_LABELS[option]}
            </option>
          ))}
        </select>
      </div>

      {preset === "custom" ? (
        <div className="time-range__custom">
          <label className="time-range__label" htmlFor="time-range-start">
            מתאריך
          </label>
          <input
            id="time-range-start"
            className="time-range__date"
            type="date"
            value={custom.start}
            onChange={(event) => setCustom({ ...custom, start: event.target.value })}
          />
          <label className="time-range__label" htmlFor="time-range-end">
            עד תאריך
          </label>
          <input
            id="time-range-end"
            className="time-range__date"
            type="date"
            value={custom.end}
            onChange={(event) => setCustom({ ...custom, end: event.target.value })}
          />
        </div>
      ) : null}

      {error ? (
        <p className="time-range__error" role="alert">
          {error}
        </p>
      ) : (
        <p className="time-range__applied">
          {/*
            The applied window is shown rather than assumed. A preset the user
            did not think carefully about is still a filter on every number on
            the page, and the timezone is named because it is the one thing
            that makes those dates mean something specific.
          */}
          <span>{range?.label}</span>
          <span className="time-range__zone technical" dir="ltr">
            {timezone}
          </span>
        </p>
      )}
    </section>
  );
}
