import { useCallback, useState } from "react";

/**
 * What a records dialog is showing and which page of it: the one piece of state a page keeps for
 * it. Opening always starts from the first page, so a second list never opens on the page the
 * first one was left at.
 */
export interface RecordsDialogState<K> {
  selected: K | null;
  offset: number;
  setOffset: (offset: number) => void;
  open: (selection: K) => void;
  close: () => void;
}

/** What is open, and which page of it. Opening always starts from the first page. */
export function useRecordsDialog<K>(): RecordsDialogState<K> {
  const [selected, setSelected] = useState<K | null>(null);
  const [offset, setOffset] = useState(0);
  const open = useCallback((selection: K) => {
    setOffset(0);
    setSelected(selection);
  }, []);
  const close = useCallback(() => setSelected(null), []);
  return { selected, offset, setOffset, open, close };
}
