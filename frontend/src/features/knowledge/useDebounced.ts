/**
 * Settle a value after typing stops.
 *
 * Typing "postgres" is eight keystrokes. A request per keystroke is seven
 * answers nobody reads, against catalogues that are only small in development.
 */

import { useEffect, useState } from "react";

/** Long enough that a fast typist makes one request, short enough to feel live. */
export const SEARCH_DEBOUNCE_MS = 250;

export function useDebounced<T>(value: T, delay = SEARCH_DEBOUNCE_MS): T {
  const [settled, setSettled] = useState(value);

  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);

  return settled;
}
