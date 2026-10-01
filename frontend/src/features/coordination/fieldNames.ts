import { useCallback, useState } from "react";

/**
 * "Show field names": the real ServiceNow technical names - `assignment_group`,
 * `u_state` - beside the labels a person reads.
 *
 * The labels are the instance's own and can be renamed on a form; the technical
 * names are what an administrator, a report or a support ticket has to be told. A
 * person who needs them needs them on every record they open, so the choice is
 * remembered in the browser and every record starts as the last one was left.
 */

const STORAGE_KEY = "cloudvision.coordination.showFieldNames";

function read(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    // Storage can be blocked or throw; the names are then off, as by default.
    return false;
  }
}

function write(on: boolean): void {
  try {
    if (on) window.localStorage.setItem(STORAGE_KEY, "1");
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // The choice then lasts for the record that is open, which is all it can.
  }
}

export function useShowFieldNames(): [boolean, (next: boolean) => void] {
  const [on, setOn] = useState(read);
  const change = useCallback((next: boolean) => {
    setOn(next);
    write(next);
  }, []);
  return [on, change];
}
