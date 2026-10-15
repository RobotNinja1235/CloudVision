import type { StageKey } from "@/types/dashboards";

/**
 * What each page's rail dialog accepts in the address: `records=<stage>`.
 *
 * The stages are the page's own, known without asking the server, so a link opened before the
 * counts arrive still opens its list. Module-level so the functions are the same on every render.
 */
function stageDialog(stages: readonly StageKey[]) {
  return {
    name: "records",
    parse: (raw: string): StageKey | null => stages.find((stage) => stage === raw) ?? null,
    format: (stage: StageKey): string => stage,
  };
}

export const TICKET_STAGE_DIALOG = stageDialog(["new", "awaiting_caller", "in_progress", "closed"]);
export const REQUEST_STAGE_DIALOG = stageDialog([
  "open",
  "awaiting_caller",
  "in_progress",
  "closed",
]);
export const PROBLEM_STAGE_DIALOG = stageDialog(["investigating", "resolved"]);

/** The False Urgent bar's dialog: `urgent=<assignment group id, or none>`. */
export const FALSE_URGENT_DIALOG = {
  name: "urgent",
  parse: (raw: string): string | null => (raw.length > 0 && raw.length <= 64 ? raw : null),
  format: (group: string): string => group,
};
