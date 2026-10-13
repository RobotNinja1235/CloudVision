import type { TimePreset } from "@/types/timeRange";
import { TIME_PRESET_LABELS, TIME_PRESETS } from "@/types/timeRange";

import { useTimeRange, type TimeRangeState } from "./timeRangeState";
import { zoneLabel } from "./zoneLabel";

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
 *
 * `state` overrides where the selection is read from and written to. The
 * Change dashboard keeps its filters in the URL, so its selector must write
 * there; without the override it would write to the provider instead and the
 * page's URL sync would immediately overwrite the user's choice with the one
 * still in the address. Everything else about the control - the options and
 * the labels - stays shared, which is the point of it being one component.
 *
 * `showAppliedWindow` is the one piece of chrome a caller can drop. On a
 * toolbar the control floats above the page and the applied window is the only
 * thing saying what it resolved to; inside the Change dashboard's filter card
 * the preset sits in a labelled field of its own and the sentence beneath it
 * reads as a third control. The *error* is never optional - a selection that
 * does not resolve has to say so wherever it is mounted.
 */
export function TimeRangeSelector({
  state,
  showAppliedWindow = true,
  presets = TIME_PRESETS,
  customInput = "date",
  labels,
}: {
  state?: TimeRangeState;
  showAppliedWindow?: boolean;
  /**
   * The options, in the order offered. The shared list by default; the DCI page
   * passes its own, which starts with the hour presets.
   */
  presets?: readonly TimePreset[];
  /**
   * What the two custom fields hold. A day by default - every dashboard's
   * question is about days - and a day *and a time* for the page whose question
   * is about hours, in the one field rather than a second one beside it.
   */
  customInput?: "date" | "datetime-local";
  /**
   * Words for some presets other than the shared ones, for a page that says them differently -
   * the Tickets, Requests and Problems dashboards call the rolling month "30 הימים האחרונים".
   * The preset, the window it resolves to and every other label are the shared ones.
   */
  labels?: Partial<Record<TimePreset, string>>;
} = {}) {
  const shared = useTimeRange();
  const { preset, custom, range, error, timezone, setPreset, setCustom } = state ?? shared;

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
          {presets.map((option) => (
            <option key={option} value={option}>
              {labels?.[option] ?? TIME_PRESET_LABELS[option]}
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
            type={customInput}
            value={custom.start}
            onChange={(event) => setCustom({ ...custom, start: event.target.value })}
          />
          <label className="time-range__label" htmlFor="time-range-end">
            עד תאריך
          </label>
          <input
            id="time-range-end"
            className="time-range__date"
            type={customInput}
            value={custom.end}
            onChange={(event) => setCustom({ ...custom, end: event.target.value })}
          />
        </div>
      ) : null}

      {error ? (
        <p className="time-range__error" role="alert">
          {error}
        </p>
      ) : showAppliedWindow ? (
        <p className="time-range__applied">
          {/*
            The applied window is shown rather than assumed. A preset the user
            did not think carefully about is still a filter on every number on
            the page, and the zone is named because it is the one thing that
            makes those dates mean something specific.
          */}
          <span>{range?.label}</span>
          <span className="time-range__zone">{zoneLabel(timezone)}</span>
        </p>
      ) : null}
    </section>
  );
}
