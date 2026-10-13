import type { StageKey } from "@/types/dashboards";
import type { TimePreset } from "@/types/timeRange";

import type { ImpactOption } from "./ImpactFilter";

/**
 * Tickets offer three levels, not four. The instance's own `incident.impact` has three choices -
 * 1 High, 2 Medium, 3 Low - and nothing in ServiceNow is `Urgent`, so the filter offers no such
 * level and nothing is mapped onto it. The design's word for Medium is Normal.
 */
export const TICKET_IMPACT_OPTIONS: readonly ImpactOption[] = [
  { value: "low", label: "Low" },
  { value: "normal", label: "Normal" },
  { value: "high", label: "High" },
];

/** Requests: the catalogue variable `is_an_urgent_production_issue` - true is Urgent, false Normal. */
export const REQUEST_IMPACT_OPTIONS: readonly ImpactOption[] = [
  { value: "normal", label: "Normal" },
  { value: "urgent", label: "Urgent" },
];

export const TICKET_IMPACT_LEVELS = TICKET_IMPACT_OPTIONS.map((option) => option.value);
export const REQUEST_IMPACT_LEVELS = REQUEST_IMPACT_OPTIONS.map((option) => option.value);

/** The three pages say the rolling month as the design does. The window it resolves to is the shared one. */
export const PRESET_LABELS: Partial<Record<TimePreset, string>> = {
  last_month: "30 הימים האחרונים",
};

/**
 * The colour each status carries wherever it appears as a mark - a pill, a swatch, a border - as
 * the product owner defined them. The big shapes on the rail draw the same hues in the tint the
 * design shows (see `dashboards.css`).
 */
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
 * One colour per nature of a problem, **keyed by the nature** and not by its place in the data:
 * a team that has no storage faults must not shift every colour after it, and a colour that
 * means "network" in one bar means it in all of them. The first ten are the design's.
 */
export const NATURE_COLOURS: Record<string, string> = {
  availability: "#2d84f7",
  performance: "#e8615a",
  network: "#f4d122",
  storage: "#47c182",
  database: "#9c2fe5",
  security: "#63728b",
  identity: "#76c2f6",
  configuration: "#f297b0",
  containers: "#7c6cf0",
  integration: "#23a9ae",
  monitoring: "#fca33c",
  application: "#b07a4f",
  other: "#aab4c5",
};
