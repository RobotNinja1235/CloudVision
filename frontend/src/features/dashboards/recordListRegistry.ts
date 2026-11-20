import { useEffect, useSyncExternalStore } from "react";

/**
 * How many lists of records are open right now.
 *
 * A list (the records behind a number, a bar, a search) shows the record a row opens *in its own
 * place*, with a way back to the list; so while one is open it is the list that draws the record,
 * and the page and the shell must not draw it a second time. Each list says it is there, and
 * whoever would otherwise draw the open record asks first.
 *
 * A module-level count rather than a context: a list sits under a page, under the shell, under a
 * dialog of its own, and the question is the same wherever it is asked.
 */

let mounted = 0;
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function emit(): void {
  for (const listener of [...listeners]) listener();
}

/** Called by a list of records for as long as it is open. */
export function useRegisterRecordList(): void {
  useEffect(() => {
    mounted += 1;
    emit();
    return () => {
      mounted -= 1;
      emit();
    };
  }, []);
}

/** How many lists of records are open: zero means whoever asks may draw the open record itself. */
export function useOpenRecordLists(): number {
  return useSyncExternalStore(
    subscribe,
    () => mounted,
    () => 0,
  );
}
