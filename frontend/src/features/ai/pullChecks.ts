import { useCallback, useState } from "react";

/**
 * The owner's own tick on a table of the queries window: "everything is fine in this table's pull".
 *
 * A temporary aid for going through the tables one by one, so it is kept apart from the rest of the
 * window: one browser key per table holding the moment it was ticked, nothing on the backend, and
 * removing the aid means deleting this file and the lines in `ServiceNowQueries.tsx` that use it.
 * The tick lives in this browser and survives a reload; it is not shared with other browsers.
 */

const KEY_PREFIX = "cloudvision.servicenow.pullOk.";

function read(table: string): string | null {
  try {
    return window.localStorage.getItem(KEY_PREFIX + table);
  } catch {
    // Storage can be blocked or throw; the table is then simply not ticked.
    return null;
  }
}

function write(table: string, checkedAt: string | null): void {
  try {
    if (checkedAt) window.localStorage.setItem(KEY_PREFIX + table, checkedAt);
    else window.localStorage.removeItem(KEY_PREFIX + table);
  } catch {
    // The tick then lasts while the window is open, which is all it can.
  }
}

/** When the table was ticked (an ISO time), or null while it is not; and the way to tick or untick. */
export function usePullCheck(table: string): [string | null, (on: boolean) => void] {
  const [checkedAt, setCheckedAt] = useState(() => read(table));
  const change = useCallback(
    (on: boolean) => {
      const next = on ? new Date().toISOString() : null;
      setCheckedAt(next);
      write(table, next);
    },
    [table],
  );
  return [checkedAt, change];
}
