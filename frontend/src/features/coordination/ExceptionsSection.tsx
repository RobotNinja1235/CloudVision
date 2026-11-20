import { useId, type ReactNode } from "react";

import { EMPTY, TechName } from "./Value";
import { formatDuration, formatInstant } from "./text";
import type { ActivitySummary } from "@/types/coordination";

/** `u_state` 3 is "הסתיים": the only status whose activity can have overrun anything. */
export const FINISHED_U_STATE = 3;

/**
 * What a finished activity overran - the plan against what happened, on one card.
 *
 * Drawn only for an activity whose status is "הסתיים": an activity still going has nothing to have
 * overrun yet. It is three cards, in the order the work happened - one for each thing that can differ:
 * when it started, when it ended and how long it took. Each says what was planned, what happened and
 * how far apart they are. The delay is the end's and the overrun is the length's - ServiceNow's own
 * figures - and both are drawn in the red the Activities tables draw them in (`top-table__flag`); the
 * start's difference is plain arithmetic on the two dates above it, is not an exception, and is
 * marked as CloudVision's own.
 *
 * Over the cards stands one line, centred and red: "איחורים וחריגות" (the owner, 2026-11-03). It is the
 * region's name for a screen reader too. Nothing else is drawn, on purpose: the owner removed the
 * verdict chip that used to sit beside it and the picture of the two intervals on an axis. What says
 * it is the exceptions is that line and its rose ground (the stylesheet's `.coord-exceptions`).
 *
 * A value the instance holds none of says so ("לא הוזן"); nothing is filled in.
 */

const MINUTE_MS = 60_000;

function instant(value: string | null): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

function percentText(value: number): string {
  return `${Number(value.toFixed(1)).toLocaleString("en-US", { maximumFractionDigits: 1 })}%`;
}

/** "פי 224 מהמתוכנן" for a stay many times the plan: said only when it is at least double. */
function multipleText(percent: number): string | null {
  const times = 1 + percent / 100;
  if (!Number.isFinite(times) || times < 2) return null;
  return `פי ${times >= 10 ? Math.round(times).toLocaleString("en-US") : times.toFixed(1)} מהמתוכנן`;
}

interface Row {
  key: string;
  /** Which of the two the value is. */
  side: "planned" | "actual";
  /** The instance's label for the value: what a screen reader says, and what the owner knows it as. */
  label: string;
  tech: string;
  text: string | null;
}

/** One thing that can differ: its plan, what happened and, last, how far apart they are. */
function Card({
  kind,
  title,
  rows,
  footer,
  showNames,
}: {
  kind: "start" | "end" | "length";
  title: string;
  rows: readonly Row[];
  footer: ReactNode;
  showNames: boolean;
}) {
  return (
    <div className="coord-exceptions__card" data-kind={kind}>
      <h4 className="coord-exceptions__card-title">{title}</h4>
      <dl className="coord-exceptions__rows">
        {rows.map((row) => (
          <div
            key={row.key}
            className="coord-exceptions__row"
            data-field={row.key}
            data-side={row.side}
          >
            <dt>
              <span aria-hidden="true">{row.side === "planned" ? "מתוכנן" : "בפועל"}</span>
              <span className="visually-hidden">{row.label}</span>
              {showNames ? <TechName name={row.tech} /> : null}
            </dt>
            <dd>
              {row.text === null ? (
                <span className="coord-value coord-value--empty">{EMPTY}</span>
              ) : (
                <bdi>{row.text}</bdi>
              )}
            </dd>
          </div>
        ))}
      </dl>
      <div className="coord-exceptions__verdict">{footer}</div>
    </div>
  );
}

/** The figure that names a difference, under its label: the label first, the figure after it. */
function Difference({
  label,
  tech,
  own = false,
  field,
  showNames,
  children,
}: {
  label: string;
  tech: string;
  /** CloudVision's own figure, not a ServiceNow field. */
  own?: boolean;
  field: string;
  showNames: boolean;
  children: ReactNode;
}) {
  return (
    <div className="coord-exceptions__diff" data-field={field}>
      <span className="coord-exceptions__diff-label">
        {label}
        {showNames ? <TechName name={tech} own={own} /> : null}
      </span>
      {children}
    </div>
  );
}

/** A ServiceNow difference (the delay, the overrun): red when there is one, a word when there is none. */
function Figure({
  value,
  text,
  none,
  note,
}: {
  value: number | null;
  text: string | null;
  /** What is said where the figure is zero. */
  none: string;
  note?: string | null;
}) {
  if (value === null || text === null) {
    return <span className="coord-value coord-value--empty">{EMPTY}</span>;
  }
  if (value > 0) {
    return (
      <>
        <span className="top-table__flag top-table__flag-chip">
          <bdi>{text}</bdi>
        </span>
        {note ? <span className="coord-exceptions__note">{note}</span> : null}
      </>
    );
  }
  return <span className="coord-exceptions__none">{value === 0 ? none : <bdi>{text}</bdi>}</span>;
}

/** How far the real start is from the planned one: two dates the card already shows, subtracted. */
function startDifference(planned: number | null, actual: number | null): ReactNode {
  if (planned === null || actual === null) {
    return <span className="coord-exceptions__none">לא ניתן להשוות</span>;
  }
  const gap = actual - planned;
  // On time is good news, and is said in green - quietly: the same weight and size as the other words.
  if (Math.abs(gap) < MINUTE_MS) {
    return <span className="coord-exceptions__none coord-exceptions__on-time">בזמן</span>;
  }
  const how = formatDuration(Math.abs(gap) / 1000);
  return (
    <span className="coord-exceptions__none" data-direction={gap > 0 ? "later" : "earlier"}>
      {gap > 0 ? "באיחור של " : "מוקדמת ב-"}
      <bdi>{how}</bdi>
    </span>
  );
}

export function ExceptionsSection({
  summary,
  timeZone,
  showNames,
}: {
  summary: ActivitySummary;
  timeZone: string;
  /** Whether the reader asked for ServiceNow's field names beside the labels. */
  showNames: boolean;
}) {
  const titleId = useId();
  if (summary.u_state !== FINISHED_U_STATE) return null;

  const when = (value: string | null) => formatInstant(value, timeZone);
  const length = (seconds: number | null) => (seconds === null ? null : formatDuration(seconds));
  const delay = summary.delay_seconds;
  const overrun = summary.percents_exceeded;
  const plannedStart = instant(summary.planned_start);
  const actualStart = instant(summary.actual_start);

  return (
    <section className="coord-exceptions" aria-labelledby={titleId}>
      <h3 id={titleId} className="coord-exceptions__title">
        איחורים וחריגות לאחר סיום הפעילות
      </h3>
      <div className="coord-exceptions__cards">
        <Card
          kind="start"
          title="התחלה"
          showNames={showNames}
          rows={[
            {
              key: "planned_start",
              side: "planned",
              label: "התחלה מתוכננת",
              tech: "start_date",
              text: when(summary.planned_start),
            },
            {
              key: "actual_start",
              side: "actual",
              label: "התחלה בפועל",
              tech: "db_actual_start_date",
              text: when(summary.actual_start),
            },
          ]}
          footer={
            <Difference
              label="הפרש התחלה"
              tech="db_actual_start_date - start_date"
              own
              field="start_difference"
              showNames={showNames}
            >
              {startDifference(plannedStart, actualStart)}
            </Difference>
          }
        />
        <Card
          kind="end"
          title="סיום"
          showNames={showNames}
          rows={[
            {
              key: "planned_end",
              side: "planned",
              label: "סיום מתוכנן",
              tech: "end_date",
              text: when(summary.planned_end),
            },
            {
              key: "actual_end",
              side: "actual",
              label: "סיום בפועל",
              tech: "db_actual_end_date",
              text: when(summary.actual_end),
            },
          ]}
          footer={
            <Difference label="איחור" tech="db_delay_duration" field="delay" showNames={showNames}>
              <Figure value={delay} text={length(delay)} none="ללא איחור" />
            </Difference>
          }
        />
        <Card
          kind="length"
          title="משך"
          showNames={showNames}
          rows={[
            {
              key: "planned_duration",
              side: "planned",
              label: "משך מתוכנן",
              tech: "db_duration",
              text: length(summary.planned_duration_seconds),
            },
            {
              key: "actual_duration",
              side: "actual",
              label: "משך בפועל",
              tech: "db_actual_duration",
              text: length(summary.actual_duration_seconds),
            },
          ]}
          footer={
            <Difference
              label="חריגה"
              tech="db_actual_percents_exceeded"
              field="exceeded"
              showNames={showNames}
            >
              <Figure
                value={overrun}
                text={overrun === null ? null : percentText(overrun)}
                none="ללא חריגה"
                note={overrun !== null && overrun > 0 ? multipleText(overrun) : null}
              />
            </Difference>
          }
        />
      </div>
    </section>
  );
}
