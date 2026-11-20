import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from "react";

import type { RecordKind } from "./recordParams";
import { useOpenRecord } from "./useOpenRecord";

/**
 * Stepping from one record of a list to the next with the arrows, without going back to the list.
 *
 * A list of records (the records behind a number, a table of an answer, the top of a dashboard)
 * says it is there, and which records it holds in which order. When one of them is open, its dialog
 * asks whether it is in a list: if it is, the dialog gets two arrows - the one on the right goes to
 * the previous record, the one on the left to the next, as a reader of Hebrew turns pages - and
 * "3 / 17". Stepping *replaces* the open record in the address, so "back to the list" is still one
 * press and the history is not padded with every record looked at.
 *
 * A list that shows only a page of what it holds (ten of seventeen) says how many there are in all
 * and how to reach the page beyond: at the last record of the page the right arrow asks the list to
 * load the next page and the list opens its first record when it is there. The reader never sees a
 * page boundary.
 *
 * Several lists may be open at once (a dashboard's table and, over it, the list of a bar). The one
 * registered last is asked first, and a record is stepped through the list it is actually in.
 */

/** One record of a list: its identity, and what a dialog may show of it while it loads. */
export interface SequenceItem {
  sysId: string;
  number: string | null;
  title: string | null;
}

export interface RecordSequence {
  kind: RecordKind;
  /** The records the list holds now, in its order: the page on screen. */
  items: readonly SequenceItem[];
  /** Where `items[0]` stands among all the list's records (0 for a list that is not paged). */
  first: number;
  /** How many records the whole list holds. */
  total: number;
  /**
   * Asks the list for the page beyond its records, in a direction; the list opens that page's
   * first (or last) record itself once it has loaded. Absent for a list that is not paged.
   */
  reach?: (direction: -1 | 1) => void;
}

interface Entry {
  id: symbol;
  sequence: RecordSequence;
}

let entries: readonly Entry[] = [];
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of [...listeners]) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function put(id: symbol, sequence: RecordSequence): void {
  const at = entries.findIndex((entry) => entry.id === id);
  entries =
    at < 0
      ? [...entries, { id, sequence }]
      : entries.map((entry, index) => (index === at ? { id, sequence } : entry));
  emit();
}

function remove(id: symbol): void {
  if (!entries.some((entry) => entry.id === id)) return;
  entries = entries.filter((entry) => entry.id !== id);
  emit();
}

/** Makes this list the first one asked: the one the reader just pressed a row of. */
function raise(id: symbol): void {
  const mine = entries.find((entry) => entry.id === id);
  if (mine === undefined || entries[entries.length - 1] === mine) return;
  entries = [...entries.filter((entry) => entry.id !== id), mine];
  emit();
}

/**
 * Called by a list of records for as long as it is open, with the records it holds now. A list that
 * has none to offer (still loading, or not of a kind that opens) passes null. The sequence should
 * be memoised: a new object is a new registration. Returns the function to call when one of its
 * rows is pressed.
 */
export function useRegisterRecordSequence(sequence: RecordSequence | null): () => void {
  const id = useRef<symbol>(Symbol("record-sequence"));
  // Its place in the order is kept while its records change, and given up only when it goes.
  useEffect(() => {
    const own = id.current;
    return () => remove(own);
  }, []);
  useEffect(() => {
    if (sequence === null) remove(id.current);
    else put(id.current, sequence);
  }, [sequence]);
  // Called when a row of this list is pressed, so that if the same record is in two lists on the
  // page (the same ticket in two top tables) the arrows follow the list it was opened from.
  return useCallback(() => raise(id.current), []);
}

/** How a table of records says what its rows are, so that they can be stepped through. */
export interface RowStepping<T> {
  kind: RecordKind;
  describe: (row: T) => { number: string | null; title: string | null };
}

/**
 * A table that shows every row it has, all at once (the top of a dashboard): its rows are the
 * list. Returns the function to call when one of them is pressed (see
 * :func:`useRegisterRecordSequence`). A table with no `stepping` offers nothing.
 */
export function useRowSequence<T extends { sys_id: string }>(
  rows: readonly T[],
  stepping: RowStepping<T> | undefined,
): () => void {
  // The description is written inline by the page and is a new function on every render; it is
  // read when the rows change, which is when the list changes.
  const describe = useRef(stepping?.describe);
  describe.current = stepping?.describe;
  const kind = stepping?.kind;
  const sequence = useMemo<RecordSequence | null>(
    () =>
      kind === undefined || rows.length === 0
        ? null
        : {
            kind,
            items: rows.map((row) => ({
              sysId: row.sys_id,
              ...(describe.current?.(row) ?? { number: null, title: null }),
            })),
            first: 0,
            total: rows.length,
          },
    [rows, kind],
  );
  return useRegisterRecordSequence(sequence);
}

/** What a dialog needs to show the arrows of the list its record is in. */
export interface RecordStepper {
  /** "3 / 17": where the record stands among all the list's records. */
  position: string;
  hasPrevious: boolean;
  hasNext: boolean;
  /** One record on, or back: -1 is the previous one, 1 the next. */
  go: (direction: -1 | 1) => void;
}

/** Whether the dialogs are being stepped through now, so they do not play their entrance again. */
const PAGING_ATTRIBUTE = "data-record-paging";

/** Set when the reader steps, cleared when the last record is closed (see `OpenRecordDialog`). */
export function setRecordPaging(on: boolean): void {
  if (typeof document === "undefined") return;
  document.documentElement.toggleAttribute(PAGING_ATTRIBUTE, on);
}

/** The arrows for the open record, or null when it is in no list, or its list holds only it. */
export function useRecordStepper(
  kind: RecordKind | null,
  sysId: string | null,
): RecordStepper | null {
  const stack = useSyncExternalStore(
    subscribe,
    () => entries,
    () => entries,
  );
  const { replace } = useOpenRecord();

  const found = useMemo(() => {
    if (kind === null || sysId === null) return null;
    for (let index = stack.length - 1; index >= 0; index -= 1) {
      const sequence = stack[index]!.sequence;
      if (sequence.kind !== kind || sequence.total < 2) continue;
      const at = sequence.items.findIndex((item) => item.sysId === sysId);
      if (at >= 0) return { sequence, at };
    }
    return null;
  }, [stack, kind, sysId]);

  const go = useCallback(
    (direction: -1 | 1) => {
      if (found === null || kind === null) return;
      const { sequence, at } = found;
      setRecordPaging(true);
      const neighbour = sequence.items[at + direction];
      if (neighbour) {
        replace(kind, neighbour.sysId, { number: neighbour.number, title: neighbour.title });
      } else {
        sequence.reach?.(direction);
      }
    },
    [found, kind, replace],
  );

  return useMemo(() => {
    if (found === null) return null;
    const { sequence, at } = found;
    const beyondBefore = sequence.first > 0 && sequence.reach !== undefined;
    const beyondAfter =
      sequence.first + sequence.items.length < sequence.total && sequence.reach !== undefined;
    return {
      position: `${sequence.first + at + 1} / ${sequence.total}`,
      hasPrevious: at > 0 || beyondBefore,
      hasNext: at < sequence.items.length - 1 || beyondAfter,
      go,
    };
  }, [found, go]);
}

/**
 * The page a list loads to carry a step across its boundary: when `wanted` is set and the list's
 * new page has arrived, opens its first (or last) record in the place of the open one.
 */
export function useOpenWhenLoaded(
  kind: RecordKind | null,
  items: readonly SequenceItem[],
  settled: boolean,
): { want: (end: "first" | "last") => void } {
  const wanted = useRef<"first" | "last" | null>(null);
  const { replace, record } = useOpenRecord();
  useEffect(() => {
    // A record that is no longer open cannot be stepped from: a request left over is dropped.
    if (record === null) wanted.current = null;
    if (wanted.current === null || !settled || kind === null || items.length === 0) return;
    const target = wanted.current === "first" ? items[0]! : items[items.length - 1]!;
    wanted.current = null;
    replace(kind, target.sysId, { number: target.number, title: target.title });
  }, [items, settled, kind, replace, record]);
  return {
    want: useCallback((end) => {
      wanted.current = end;
    }, []),
  };
}
