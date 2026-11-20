import type { CSSProperties } from "react";

import type { StageKey } from "@/types/dashboards";

import { STATUS_COLOURS, impactColourStyle } from "./constants";

/**
 * The small marks inside the ranking tables.
 *
 * Colour is never the only signal: every pill says its word. The status pill takes the colour the
 * product owner defined for that status as a CSS custom property and derives its tint, text and
 * border from it in the stylesheet, so a status carries one colour in every place it is drawn.
 */

export function ImpactPill({ impact, label }: { impact: string | null; label: string | null }) {
  if (!impact || !label) return <span className="ops-muted">—</span>;
  return (
    <span
      className="ops-pill ops-pill--impact"
      data-impact={impact}
      style={impactColourStyle(impact)}
    >
      {label}
    </span>
  );
}

export function StatusPill({
  statusKey,
  label,
  value,
}: {
  statusKey: StageKey | null;
  label: string | null;
  /** The stored value, for a status the page does not know. */
  value: string | null;
}) {
  if (!statusKey || !label) {
    // A status this page does not know is shown as stored, never as a stage it is not in.
    return value ? (
      <span className="ops-pill ops-pill--unknown" title="סטטוס שאינו נתמך בלוח זה">
        {value}
      </span>
    ) : (
      <span className="ops-pill ops-pill--unknown">ללא סטטוס</span>
    );
  }
  return (
    <span
      className="ops-pill ops-pill--status"
      data-status={statusKey}
      style={{ "--pill": STATUS_COLOURS[statusKey] } as CSSProperties}
    >
      {label}
    </span>
  );
}

/** The ranked figure, in the alert chip the Top tables use. */
export function DurationChip({
  children,
  tone,
}: {
  children: string;
  /** `orange`: the investigation's own colour, on the Problems tables. */
  tone?: "orange";
}) {
  return (
    <span className={`top-table__flag-chip ops-chip${tone ? ` ops-chip--${tone}` : ""}`}>
      {children}
    </span>
  );
}
