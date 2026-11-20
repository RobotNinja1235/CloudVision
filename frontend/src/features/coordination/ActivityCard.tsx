import type { CSSProperties } from "react";

import { bidiDir } from "@/components/bidi";
import type { CoordinationActivity } from "@/types/coordination";

import { ApprovalMark } from "./ApprovalStamp";
import { intervalLabel } from "./calendar";
import { usePaletteFor } from "./teamPaletteContext";
import { accessibleName } from "./text";

/**
 * One activity, as every view draws it: a pale team-coloured card with a
 * stronger accent on its physical left edge, the title, and its interval.
 *
 * A real button, so a keyboard opens it exactly as a click does, and its
 * accessible name carries what the colour and the position say to a sighted
 * reader - the team, the full interval, and whether it runs past the edge of
 * what is shown.
 *
 * An activity the coordination meeting has approved carries a small round stamp
 * beside its title. A stamp, not a colour: the card's colour is its team, and an
 * approval is a fact about the meeting that must not repaint it.
 */

export interface ActivityCardProps {
  activity: CoordinationActivity;
  timeZone: string;
  onOpen: (sysId: string) => void;
  continuesBefore?: boolean;
  continuesAfter?: boolean;
  variant: "timeline" | "day" | "month";
  style?: CSSProperties;
  selected?: boolean;
  /**
   * Day view: the interval's true drawn height when the card is painted
   * taller than it so it stays readable. The accent edge is drawn at the true
   * height, so the card never claims a longer interval than the source has.
   */
  trueHeightPx?: number;
}

export function ActivityCard({
  activity,
  timeZone,
  onOpen,
  continuesBefore = false,
  continuesAfter = false,
  variant,
  style,
  selected = false,
  trueHeightPx,
}: ActivityCardProps) {
  const palette = usePaletteFor()(activity.team);
  const start = Date.parse(activity.planned_start);
  const end = Date.parse(activity.planned_end);
  const short = trueHeightPx !== undefined;
  // A Hebrew title reads from the right, so its interval lines up under it
  // rather than hugging the opposite edge.
  const rtlTitle = /[֐-׿]/.test(activity.title ?? "");
  const classes = [
    "coord-card",
    `coord-card--${variant}`,
    rtlTitle ? "coord-card--rtl" : "",
    continuesBefore ? "coord-card--continues-before" : "",
    continuesAfter ? "coord-card--continues-after" : "",
    selected ? "coord-card--selected" : "",
    short ? "coord-card--short" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <button
      type="button"
      className={classes}
      data-sys-id={activity.sys_id}
      data-palette={palette.key}
      aria-label={accessibleName(activity, timeZone, continuesBefore, continuesAfter)}
      title={activity.title ?? undefined}
      onClick={() => onOpen(activity.sys_id)}
      style={
        {
          ...style,
          "--card-fill": palette.fill,
          "--card-accent": palette.accent,
          ...(short ? { "--true-height": `${Math.max(2, trueHeightPx)}px` } : {}),
        } as CSSProperties
      }
    >
      <span
        className="coord-card__title"
        dir={bidiDir(activity.title ?? activity.number)}
        lang={rtlTitle ? "he" : "en"}
      >
        {activity.approval ? <ApprovalMark /> : null}
        {activity.title ?? activity.number ?? "פעילות"}
      </span>
      <span className="coord-card__time" dir="ltr">
        {intervalLabel(start, end, timeZone)}
      </span>
    </button>
  );
}

/** A preset's name with its `+N` kept left-to-right inside the Hebrew. */
export function PresetName({ label }: { label: string }) {
  const match = /^(.*?)(\+\d+)$/.exec(label);
  if (!match) return <>{label}</>;
  return (
    <>
      {match[1]}
      <bdi dir="ltr">{match[2]}</bdi>
    </>
  );
}
