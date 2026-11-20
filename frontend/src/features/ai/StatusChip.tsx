import type { StatusGroup } from "@/types/assistant";

import { statusSkin } from "./statusSkin";

/**
 * One status of the breakdown under a table: its word, how many records have it, in the colour the
 * dashboards give it (`statusSkin`). Pressing it asks for the answer's records that have this
 * status (`onPick`); a status with no stored state to ask for - records with none - is a chip that
 * is only read.
 */
export function StatusChip({
  table,
  group,
  onPick,
}: {
  table: string;
  group: StatusGroup;
  onPick?: (group: StatusGroup) => void;
}) {
  const skin = statusSkin(table, group);
  const inside = (
    <>
      <span className="status-chip__label">{group.label}</span>
      <span className="status-chip__count">{group.count}</span>
    </>
  );
  const shared = {
    className: `status-chip ${skin.className}`,
    style: skin.style,
    "data-status": skin.statusKey,
  };
  if (onPick === undefined || group.states.length === 0) {
    return <span {...shared}>{inside}</span>;
  }
  return (
    <button
      type="button"
      {...shared}
      title="הצגת הרשומות שיש להן את הסטטוס הזה"
      onClick={() => onPick(group)}
    >
      {inside}
    </button>
  );
}
