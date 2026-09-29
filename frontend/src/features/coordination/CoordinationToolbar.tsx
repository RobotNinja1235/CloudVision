import type { BoardTitle } from "./calendar";
import { PresetName } from "./ActivityCard";
import {
  CALENDAR_VIEWS,
  PRESET_LABELS,
  VIEW_LABELS,
  WEEK_OFFSETS,
  isPresetSelected,
  isViewSelected,
  type CalendarView,
  type TimeSelection,
  type WeekOffset,
} from "./selection";

/**
 * The page's one time control.
 *
 * Three regions of a three-column grid, so the title is centred in the page
 * rather than in whatever space two unequal button groups happen to leave:
 *
 * - physical right - day / week / month, one of them at most;
 * - centre - the date or range being shown;
 * - physical left - the relative-week presets.
 *
 * The page is RTL, so the first grid column is the right one and each group's
 * first button is its rightmost: `השבוע הנוכחי` reads first, and physically the
 * presets run `שבוע +3 | שבוע +2 | שבוע הבא | השבוע הנוכחי` from the left.
 *
 * The two groups are two families. A preset highlight and a calendar highlight
 * never appear together, because the selection they read cannot hold both.
 * `היום` / `השבוע` / `החודש` light only while the board shows that current
 * period; after stepping away with the arrows, nothing is lit.
 */

const STEP_NAMES: Record<CalendarView, { previous: string; next: string }> = {
  day: { previous: "היום הקודם", next: "היום הבא" },
  week: { previous: "השבוע הקודם", next: "השבוע הבא" },
  month: { previous: "החודש הקודם", next: "החודש הבא" },
};

function Chevron({ pointing }: { pointing: "left" | "right" }) {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
      <path
        d={pointing === "left" ? "M15 5l-7 7 7 7" : "M9 5l7 7-7 7"}
        fill="none"
        stroke="currentColor"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export interface CoordinationToolbarProps {
  selection: TimeSelection;
  title: BoardTitle;
  /** `YYYY-MM-DD` in the application zone; decides which view button is lit. */
  today: string;
  onPreset: (week: WeekOffset) => void;
  onView: (view: CalendarView) => void;
  onStep: (direction: -1 | 1) => void;
}

export function CoordinationToolbar({
  selection,
  title,
  today,
  onPreset,
  onView,
  onStep,
}: CoordinationToolbarProps) {
  const steps = selection.kind === "calendar" ? STEP_NAMES[selection.view] : null;
  return (
    <div className="coord-toolbar">
      <div
        className="coord-toolbar__group coord-toolbar__views"
        role="group"
        aria-label="תצוגת לוח שנה"
      >
        {CALENDAR_VIEWS.map((view) => (
          <button
            key={view}
            type="button"
            className="coord-btn"
            aria-pressed={isViewSelected(selection, view, today)}
            onClick={() => onView(view)}
          >
            {VIEW_LABELS[view]}
          </button>
        ))}
      </div>

      <div className="coord-toolbar__center">
        {steps ? (
          <button
            type="button"
            className="coord-step"
            aria-label={steps.previous}
            onClick={() => onStep(-1)}
          >
            <Chevron pointing="right" />
          </button>
        ) : null}
        <div className="coord-toolbar__heading">
          <p className="coord-toolbar__title" dir={title.titleDir} aria-live="polite">
            {title.title}
          </p>
          {title.subtitle ? (
            <p className="coord-toolbar__subtitle">
              <PresetSubtitle text={title.subtitle} />
            </p>
          ) : null}
        </div>
        {steps ? (
          <button
            type="button"
            className="coord-step"
            aria-label={steps.next}
            onClick={() => onStep(1)}
          >
            <Chevron pointing="left" />
          </button>
        ) : null}
      </div>

      <div
        className="coord-toolbar__group coord-toolbar__presets"
        role="group"
        aria-label="שבועות לתיאום. לחיצה על שבוע סמוך מרחיבה את הטווח; לחיצה על שבוע שאינו סמוך מתחילה טווח חדש"
      >
        {WEEK_OFFSETS.map((week) => (
          <button
            key={week}
            type="button"
            className="coord-btn"
            aria-pressed={isPresetSelected(selection, week)}
            onClick={() => onPreset(week)}
          >
            <PresetName label={PRESET_LABELS[week]} />
          </button>
        ))}
      </div>
    </div>
  );
}

/** The subtitle names presets; keep each `+N` left-to-right. */
function PresetSubtitle({ text }: { text: string }) {
  const parts = text.split(/(\+\d+)/);
  return (
    <>
      {parts.map((part, index) =>
        /^\+\d+$/.test(part) ? (
          <bdi key={index} dir="ltr">
            {part}
          </bdi>
        ) : (
          part
        ),
      )}
    </>
  );
}
