import type { CSSProperties } from "react";

import type { StageKey } from "@/types/dashboards";
import type { TimePreset } from "@/types/timeRange";

import type { ImpactOption } from "./ImpactFilter";

/**
 * Tickets offer four levels. The instance's own `incident.impact` has three standard choices -
 * 1 High, 2 Medium, 3 Low - and the design's word for Medium is Normal. `Urgent` is offered too,
 * and is whatever value the instance defines for it (`INCIDENT_IMPACT_URGENT_VALUE`); an instance
 * that defines none has no Urgent tickets, so choosing only Urgent there shows an empty page.
 */
export const TICKET_IMPACT_OPTIONS: readonly ImpactOption[] = [
  { value: "low", label: "Low" },
  { value: "normal", label: "Normal" },
  { value: "high", label: "High" },
  { value: "urgent", label: "Urgent" },
];

/** The type-of-requester filter on Requests: every team, the customers' teams, the supporters'. */
export const REQUESTER_OPTIONS: readonly {
  value: "all" | "customers" | "supporters";
  label: string;
}[] = [
  { value: "all", label: "כולם" },
  { value: "customers", label: "רק הלקוחות" },
  { value: "supporters", label: "רק התומכים" },
];

/** Requests: the catalogue variable `is_an_urgent_production_issue` - true is Urgent, false Normal. */
export const REQUEST_IMPACT_OPTIONS: readonly ImpactOption[] = [
  { value: "normal", label: "Normal" },
  { value: "urgent", label: "Urgent" },
];

export const TICKET_IMPACT_LEVELS = TICKET_IMPACT_OPTIONS.map((option) => option.value);
export const REQUEST_IMPACT_LEVELS = REQUEST_IMPACT_OPTIONS.map((option) => option.value);

/**
 * The pages call the rolling window "חודש אחרון". What it resolves to is still the shared one - the
 * last 30 days - and only the words changed.
 */
export const PRESET_LABELS: Partial<Record<TimePreset, string>> = {
  last_month: "חודש אחרון",
};

/**
 * How long a ticket may wait for its first answer, per SLA: it turns yellow after the first time and
 * red after the second. The support team's own table; the colouring itself is computed by the server
 * (`first_response_sla.py`), and this is what the hint beside the SLA filter says. All of it is plain
 * elapsed time - the owner changed the table so that no working calendar has to be known. The two
 * files must agree.
 */
export const SLA_FIRST_RESPONSE: readonly {
  value: string;
  label: string;
  yellow: string;
  red: string;
}[] = [
  { value: "low", label: "Low", yellow: "24 שעות", red: "48 שעות" },
  { value: "normal", label: "Normal", yellow: "12 שעות", red: "24 שעות" },
  { value: "high", label: "High", yellow: "שעה", red: "3 שעות" },
  { value: "urgent", label: "Urgent", yellow: "15 דקות", red: "30 דקות" },
];

/**
 * The colour each status carries wherever it appears as a mark - a pill, a swatch, a border - as
 * the product owner defined them. The big shapes on the rail draw the same hues in the tint the
 * design shows (see `dashboards.css`).
 */
/**
 * The colour each rail shape is drawn in - the fill of the arrow, circle or segment - and the ink
 * its words are written in. The dialog a shape opens wears the same two, as a badge, so the list is
 * visibly the shape's own.
 */
export const SHAPE_COLOURS: Record<StageKey, { fill: string; ink: string }> = {
  new: { fill: "#fe898c", ink: "#10203f" },
  open: { fill: "#fe898c", ink: "#10203f" },
  awaiting_caller: { fill: "#fed150", ink: "#10203f" },
  in_progress: { fill: "#54b0fe", ink: "#10203f" },
  closed: { fill: "#5ccca7", ink: "#10203f" },
  investigating: { fill: "#f38562", ink: "#10203f" },
  resolved: { fill: "#66d19c", ink: "#10203f" },
};

/** The Activities strip's stages, by the `u_state` each stands for. */
export const ACTIVITY_SHAPE_COLOURS: Record<number, { fill: string; ink: string }> = {
  [-5]: { fill: "#3b4453", ink: "#ffffff" },
  [-2]: { fill: "#f9cf4b", ink: "#4a3a05" },
  [-3]: { fill: "#56cf97", ink: "#0c3d27" },
  [-1]: { fill: "#5aabf2", ink: "#0a3560" },
  [3]: { fill: "#b9c3d3", ink: "#2c3548" },
};

/**
 * The words' colour on a fill: dark ink on a light fill, white on a dark one - by the fill's own
 * brightness, so a list opened from a coloured segment wears that segment's colour with a title
 * that can be read on it.
 */
export function readableInk(fill: string): string {
  const hex = fill.replace("#", "");
  const full = hex.length === 3 ? hex.replace(/./g, (digit) => digit + digit) : hex;
  const red = parseInt(full.slice(0, 2), 16);
  const green = parseInt(full.slice(2, 4), 16);
  const blue = parseInt(full.slice(4, 6), 16);
  if ([red, green, blue].some(Number.isNaN)) return "#10203f";
  const brightness = (red * 299 + green * 587 + blue * 114) / 1000;
  return brightness > 150 ? "#10203f" : "#ffffff";
}

export const STATUS_COLOURS: Record<StageKey, string> = {
  new: "#DC2626",
  open: "#DC2626",
  awaiting_caller: "#FACC15",
  in_progress: "#2563EB",
  closed: "#22C55E",
  investigating: "#F97316",
  resolved: "#22C55E",
};

/**
 * "Urgent" is the red of "חדש": the same colour, drawn by the same formula (`--pill`, which the status
 * pill and the Urgent pill, chip and dot all derive their tint, border and word from). So a red
 * pill on a Tickets or Requests page is one red, whatever it says; the other levels keep their own.
 */
export function impactColourStyle(level: string | null): CSSProperties | undefined {
  return level === "urgent" ? ({ "--pill": STATUS_COLOURS.new } as CSSProperties) : undefined;
}

/**
 * One colour per nature of a problem, **keyed by the nature** and not by its place in the data:
 * a team that has no resource faults must not shift every colour after it, and a colour that
 * means "infrastructure" in one bar means it in all of them. They are the colours of the nature
 * of the activities (`features/changes/palette.ts`), the same seven shades, so the two charts
 * "by team" read as one family (2026-11-20).
 */
export const NATURE_COLOURS: Record<string, string> = {
  configuration: "#1052e2",
  software: "#8f4ffd",
  resources: "#ff9e2e",
  infrastructure: "#1dd5d2",
  security: "#e05353",
  external: "#11b44d",
  other: "#dfd400",
};
