import { useCallback, useEffect, useMemo } from "react";
import { useLocation, useNavigate } from "react-router-dom";

/**
 * The address, and the one way a dashboard filter writes to it.
 *
 * React Router's `setSearchParams(updater)` hands the updater the parameters of the *last render*,
 * and does not queue: two filters changed in the same tick each start from the same address and
 * the second writes over the first. Here a write that has not rendered yet is the base of the
 * next one, so any number of changes in one tick all land. A write that changes nothing is not
 * made, so it adds no history entry.
 *
 * `useUrlParams` is the query string alone, for a page whose filters are all parameters. A page
 * that keeps one of its filters in the path - the Change dashboard's range - uses `useUrlLocation`,
 * which edits the path and the query string as one address. Both share the same pending write.
 *
 * The hash is kept as it is.
 */

/** The part of the address a filter may change. */
export interface UrlTarget {
  pathname: string;
  params: URLSearchParams;
}

export interface UrlLocation {
  /** The path and parameters of the address as rendered. */
  pathname: string;
  params: URLSearchParams;
  /**
   * Edit the address and navigate to the result. `edit` receives a copy of the address as it will
   * be once every earlier write has landed. `replace` swaps the current entry instead of adding
   * one: for a continuation or a correction, not for a choice. `state` is kept with the history
   * entry (it survives a reload and comes back with Back and Forward): what the address cannot say
   * - which record's title to show while it loads, where the reader came from.
   */
  write: (
    edit: (target: UrlTarget) => void,
    options?: { replace?: boolean; state?: unknown },
  ) => void;
}

export interface UrlParams {
  /** The parameters of the address as rendered. */
  params: URLSearchParams;
  /** As `UrlLocation.write`, for the parameters alone. */
  write: (
    edit: (params: URLSearchParams) => void,
    options?: { replace?: boolean; state?: unknown },
  ) => void;
}

/**
 * The last address written from the rendered one, until a render catches up with it. One for the
 * whole application, not one per hook: the filters are separate hooks of one page, and a write by
 * one has to be the base of the next write by another.
 */
let pending: { from: string; to: { pathname: string; search: string } } | null = null;

const searchOf = (params: URLSearchParams) => {
  const text = params.toString();
  return text ? `?${text}` : "";
};

export function useUrlLocation(): UrlLocation {
  const location = useLocation();
  const navigate = useNavigate();
  const params = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const key = location.pathname + location.search;

  // Once the address has rendered, it is the base again: a later Back to the address the pending
  // write started from must not be mistaken for a write still in flight.
  useEffect(() => {
    pending = null;
  }, [key]);

  const write = useCallback<UrlLocation["write"]>(
    (edit, options) => {
      const base =
        pending && pending.from === key
          ? pending.to
          : { pathname: location.pathname, search: location.search };
      const target: UrlTarget = {
        pathname: base.pathname,
        params: new URLSearchParams(base.search),
      };
      edit(target);
      const next = { pathname: target.pathname, search: searchOf(target.params) };
      if (
        next.pathname === base.pathname &&
        next.search === searchOf(new URLSearchParams(base.search))
      ) {
        return;
      }
      pending = { from: key, to: next };
      navigate(
        { ...next, hash: location.hash },
        {
          replace: options?.replace ?? false,
          ...(options?.state !== undefined ? { state: options.state } : {}),
        },
      );
    },
    [navigate, key, location.pathname, location.search, location.hash],
  );

  return { pathname: location.pathname, params, write };
}

export function useUrlParams(): UrlParams {
  const { params, write } = useUrlLocation();
  const writeParams = useCallback<UrlParams["write"]>(
    (edit, options) => write((target) => edit(target.params), options),
    [write],
  );
  return { params, write: writeParams };
}
