import { useCallback, useMemo } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import {
  parseRecordParams,
  RECORD_KINDS,
  type OpenRecordRef,
  type RecordKind,
} from "./recordParams";
import { useUrlParams } from "./useUrlParams";

/**
 * The record that is open, and the one way to open and leave it: the address.
 *
 * What is open is read from the address (see `recordParams`), so a link, a reload and Back all put
 * the same record on screen. **Opening is an entry in the history**: Back is the way out, and the
 * way back to a list is the same Back. What the address cannot say - the number or title to show
 * while the record loads, and whether the reader came from another record (a problem's
 * precedent) - travels with the history entry.
 *
 * Leaving is Back when this record was opened from the page (its entry is the one that is on
 * screen), so the reader is where they were and Forward reopens it; and when the record was
 * reached by a link - there is no earlier entry that is ours - the record is taken out of the
 * address in place, so the page behind it is what the reader is left on.
 */

/** What travels with the entry that opened a record. */
interface RecordEntryState {
  cvRecord?: {
    sysId: string;
    number: string | null;
    title: string | null;
    /** `record` when it was opened from another record's dialog (so Back means "the one before"). */
    from: "record" | null;
  };
}

export interface OpenRecordOptions {
  /** The record's number, for a title while it loads. */
  number?: string | null;
  /** The record's title, for the same. */
  title?: string | null;
  /** Set when the record is opened from another record's dialog. */
  from?: "record";
}

export interface OpenRecord {
  /** The record the address names, or null. */
  record: OpenRecordRef | null;
  /** The number or title the entry carried, to show while the record loads. */
  number: string | null;
  title: string | null;
  /** The reader came from another record's dialog: "back" is that record. */
  fromRecord: boolean;
  /** Open a record: a new entry, so Back returns to what was there. */
  open: (kind: RecordKind, sysId: string, options?: OpenRecordOptions) => void;
  /**
   * Show another record in the place of this one: the same entry, so Back is still the way to what
   * was there before the first of them. What stepping through a list with the arrows does.
   */
  replace: (kind: RecordKind, sysId: string, options?: OpenRecordOptions) => void;
  /** Leave the record by the way it came: Back if the page opened it, else out of the address. */
  close: () => void;
  /** Take the record out of the address in place, adding nothing to the history. */
  clear: () => void;
}

export function useOpenRecord(): OpenRecord {
  const location = useLocation();
  const navigate = useNavigate();
  const { params, write } = useUrlParams();
  const record = useMemo(() => parseRecordParams(params), [params]);
  const held = (location.state as RecordEntryState | null)?.cvRecord ?? null;
  // The entry's own state counts only for the record the address names now.
  const entry = record !== null && held !== null && held.sysId === record.sysId ? held : null;

  const open = useCallback<OpenRecord["open"]>(
    (kind, sysId, options) =>
      write(
        (draft) => {
          for (const other of RECORD_KINDS) draft.delete(other);
          draft.set(kind, sysId);
        },
        {
          state: {
            cvRecord: {
              sysId,
              number: options?.number ?? null,
              title: options?.title ?? null,
              from: options?.from ?? null,
            },
          } satisfies RecordEntryState,
        },
      ),
    [write],
  );

  const replace = useCallback<OpenRecord["replace"]>(
    (kind, sysId, options) =>
      write(
        (draft) => {
          for (const other of RECORD_KINDS) draft.delete(other);
          draft.set(kind, sysId);
        },
        {
          replace: true,
          // The entry keeps being what it was: one that came from a list (or from a record) stays
          // so, and one that carried nothing carries nothing.
          state:
            entry === null
              ? undefined
              : ({
                  cvRecord: {
                    sysId,
                    number: options?.number ?? null,
                    title: options?.title ?? null,
                    from: entry.from,
                  },
                } satisfies RecordEntryState),
        },
      ),
    [write, entry],
  );

  const clear = useCallback(
    () =>
      write(
        (draft) => {
          for (const other of RECORD_KINDS) draft.delete(other);
        },
        { replace: true },
      ),
    [write],
  );

  const close = useCallback(() => {
    if (entry !== null) navigate(-1);
    else clear();
  }, [entry, navigate, clear]);

  return {
    record,
    number: entry?.number ?? null,
    title: entry?.title ?? null,
    fromRecord: entry?.from === "record",
    open,
    replace,
    close,
    clear,
  };
}
