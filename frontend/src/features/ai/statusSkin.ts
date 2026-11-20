import type { CSSProperties } from "react";

import { stateTone } from "@/features/coordination/fieldLayout";
import { STATUS_COLOURS } from "@/features/dashboards/constants";
import type { StageKey } from "@/types/dashboards";

/**
 * What a status wears, so it looks the same wherever the assistant draws it - in a row of a table,
 * in the chip under the table - and the same as on the Cloud Statistics page of its records.
 *
 * - **An activity** wears the Activities page's own chip (`coord-state`), coloured by its state
 *   number: waiting for approval is yellow, waiting to run is green, in execution blue, finished
 *   green, cancelled grey.
 * - **A ticket, a request and a problem** wear the dashboards' pill (`ops-pill--status`) in the colour
 *   of the *stage* the page draws the state at: חדש and נפתחה red, ממתין לפונה yellow, בטיפול blue,
 *   נסגר and נסגרה green, בתחקור orange, נפתר green. The colour is the page's (`STATUS_COLOURS`),
 *   never chosen here.
 * - **A state no page draws** (a ticket On Hold) is a plain pill: it has a word and no colour of its own.
 *
 * `states` is the stored state of a row, or the states a chip stands for: only an activity reads it.
 */
export interface StatusSkin {
  className: string;
  style?: CSSProperties;
  /** The stage, for the stylesheet and for a test: absent where there is none. */
  statusKey?: string;
}

export function statusSkin(
  table: string,
  status: { key: string | null; states: readonly (number | null)[] },
): StatusSkin {
  if (table === "change_request") {
    return { className: `coord-state coord-state--${stateTone(status.states[0] ?? null)}` };
  }
  if (status.key && status.key in STATUS_COLOURS) {
    return {
      className: "ops-pill ops-pill--status",
      style: { "--pill": STATUS_COLOURS[status.key as StageKey] } as CSSProperties,
      statusKey: status.key,
    };
  }
  return { className: "ops-pill ops-pill--unknown" };
}
