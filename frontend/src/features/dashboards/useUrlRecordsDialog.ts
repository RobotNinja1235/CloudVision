import { useCallback, useEffect, useMemo } from "react";

import { RECORDS_PAGE } from "@/api/dashboards";

import type { RecordsDialogState } from "./useRecordsDialog";
import { setOrDelete } from "./filterParams";
import { useUrlParams } from "./useUrlParams";

/**
 * A records dialog whose state is the address: what is open and which page of it.
 *
 * The dialog lists the records behind a number that was clicked, counted with the page's filters,
 * so a link to the page *with* the list open is the same view as the number it came from. The
 * state is the same shape `useRecordsDialog` gives a page, so the page and the dialog do not know
 * where it lives.
 *
 * `<name>=<key>` is what is open and `<name>_page=<n>` (from 2; the first page is the absence of
 * it) is the page of it. Opening is a place to go back to, so it is an entry, and so is closing,
 * so Back puts a closed list back. Turning the page continues from the entry it is on. A key that
 * `parse` does not accept, and a page that is not a positive whole number, are dropped from the
 * address once - they never open a dialog nobody asked for - and the parameters that are not this
 * dialog's are left as they are.
 *
 * `parse` must accept exactly the keys that exist on the page, from what the page knows without
 * asking the server: a list that is still on its way must not make a good link look bad.
 */
export function useUrlRecordsDialog<K>(options: {
  name: string;
  parse: (raw: string) => K | null;
  format: (key: K) => string;
}): RecordsDialogState<K> {
  const { name, parse, format } = options;
  const pageKey = `${name}_page`;
  const { params, write } = useUrlParams();

  const raw = params.get(name);
  const rawPage = params.get(pageKey);

  const selected = useMemo(() => (raw === null ? null : parse(raw)), [raw, parse]);
  const page = useMemo(() => {
    if (selected === null || rawPage === null) return 1;
    return /^[1-9]\d{0,5}$/.test(rawPage) ? Number(rawPage) : 1;
  }, [selected, rawPage]);

  // The address says nothing the dialog does not: drop what it cannot read, once.
  const canonicalPage = page > 1 ? String(page) : null;
  const canonicalName = selected === null ? null : (raw as string);
  useEffect(() => {
    if (raw === canonicalName && rawPage === canonicalPage) return;
    write(
      (draft) => {
        setOrDelete(draft, name, canonicalName);
        setOrDelete(draft, pageKey, canonicalPage);
      },
      { replace: true },
    );
  }, [raw, rawPage, canonicalName, canonicalPage, name, pageKey, write]);

  const open = useCallback(
    (selection: K) =>
      write((draft) => {
        draft.set(name, format(selection));
        draft.delete(pageKey);
      }),
    [write, name, pageKey, format],
  );
  const close = useCallback(
    () =>
      write((draft) => {
        draft.delete(name);
        draft.delete(pageKey);
      }),
    [write, name, pageKey],
  );
  const setOffset = useCallback(
    (offset: number) =>
      write(
        (draft) =>
          setOrDelete(draft, pageKey, offset > 0 ? String(offset / RECORDS_PAGE + 1) : null),
        { replace: true },
      ),
    [write, pageKey],
  );

  return { selected, offset: (page - 1) * RECORDS_PAGE, setOffset, open, close };
}
