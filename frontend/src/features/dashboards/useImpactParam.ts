import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";

/**
 * The page's Impact selection, and the address is where it lives.
 *
 * Like the team, it is derived from the address on every render rather than copied into state, so
 * Back, Forward, refresh and a pasted link all put the page back where it was.
 *
 * **Every level selected is the absence of the parameter**, which is also what the API takes for
 * "no restriction". A sentinel such as `impact=all` would be a second spelling of the default, and
 * the two would eventually disagree about what a bare address means. A selection is written as the
 * levels, comma-separated, in the order the filter offers them - `impact=low,high` - and a value
 * that is not one of the page's levels is ignored rather than sent: a mangled link lands on the
 * page, not on a wall of validation errors.
 *
 * **At least one level is always selected.** Removing the last one is refused by the filter, so
 * there is no empty selection to give a meaning to: it would have to mean either "nothing", which
 * is an empty page that looks like a quiet period, or "everything", which is the opposite of what
 * the control shows.
 */

export interface ImpactParam {
  /** The levels selected, in the order the filter offers them. Every level when none is written. */
  selected: readonly string[];
  /** What the API is asked for: empty when the selection is every level. */
  query: readonly string[];
  setSelected: (levels: readonly string[]) => void;
}

export function useImpactParam(levels: readonly string[]): ImpactParam {
  const [params, setParams] = useSearchParams();
  const raw = params.get("impact");

  const selected = useMemo(() => {
    if (!raw) return levels;
    const wanted = new Set(raw.split(",").map((value) => value.trim().toLowerCase()));
    const kept = levels.filter((level) => wanted.has(level));
    return kept.length > 0 ? kept : levels;
  }, [raw, levels]);

  const query = useMemo(
    () => (selected.length === levels.length ? [] : selected),
    [selected, levels],
  );

  const setSelected = useCallback(
    (next: readonly string[]) =>
      setParams((current) => {
        const copy = new URLSearchParams(current);
        const ordered = levels.filter((level) => next.includes(level));
        if (ordered.length === 0 || ordered.length === levels.length) copy.delete("impact");
        else copy.set("impact", ordered.join(","));
        return copy;
      }),
    [setParams, levels],
  );

  return { selected, query, setSelected };
}
