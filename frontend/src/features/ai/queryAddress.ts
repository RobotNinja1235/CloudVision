/**
 * How the address of a request is laid out when it is opened.
 *
 * Kept out of the component so that it is a plain function with a plain test: the one rule that
 * matters is that nothing is added or removed.
 */

import { zoneOffsetMs } from "@/features/time-range/zonedTime";

type Clock = [number, number, number, number, number, number];

/** The instant at which a wall-clock reading occurs in `timeZone` (the first, in a repeated hour). */
function instantOfClock([year, month, day, hour, minute, second]: Clock, timeZone: string): number {
  const naive = Date.UTC(year, month - 1, day, hour, minute, second);
  const first = zoneOffsetMs(naive, timeZone);
  const candidate = naive - first;
  const settled = zoneOffsetMs(candidate, timeZone);
  return settled === first ? candidate : naive - settled;
}

const DATE_TIME = "(\\d{4})-(\\d{2})-(\\d{2}) (\\d{2}):(\\d{2}):(\\d{2})";
const ZONED =
  "javascript:gs\\.dateGenerate\\('(\\d{4})-(\\d{2})-(\\d{2})','(\\d{2}):(\\d{2}):(\\d{2})'\\)";

/** The window a request asks for: the moments, and whether any bound is plain (UTC) text. */
export interface AddressWindow {
  from: Date;
  to: Date;
  /** Some bound is written as plain text, which the instance reads as UTC (not in the literal zone). */
  utc: boolean;
}

/**
 * The moments a request's window names, as they stand in the address: the earliest lower bound and
 * the latest upper bound written on a `sys_updated_on` (of the table or of a dot-walked one).
 *
 * A bound is written in one of two forms and the form says which clock it is on. Plain text
 * (`2026-11-06 15:03:42`) is read by ServiceNow as UTC whatever zone the account shows (measured: a
 * row stored at 15:34:28 UTC is found by that text and not by 17:34:28). A `gs.dateGenerate`
 * expression (`javascript:gs.dateGenerate('2026-11-06','17:03:42')`) is read in the account's zone,
 * `literalZone`, so the address can carry the hour on the wall. Either way these are instants, and
 * the window shows them in the application's zone beside the address. Null when the address names no
 * window.
 */
export function windowOfAddress(url: string, literalZone = "UTC"): AddressWindow | null {
  let plain = false;
  const instants = (operator: ">=" | "<="): number[] =>
    [...url.matchAll(new RegExp(`sys_updated_on${operator}(?:${ZONED}|${DATE_TIME})`, "g"))].map(
      (found) => {
        const zoned = found[1] !== undefined;
        const clock = found.slice(zoned ? 1 : 7, zoned ? 7 : 13).map(Number) as Clock;
        if (zoned) {
          return instantOfClock(clock, literalZone);
        }
        plain = true;
        const [year, month, day, hour, minute, second] = clock;
        return Date.UTC(year, month - 1, day, hour, minute, second);
      },
    );
  const lowers = instants(">=");
  const uppers = instants("<=");
  if (lowers.length === 0 || uppers.length === 0) {
    return null;
  }
  return { from: new Date(Math.min(...lowers)), to: new Date(Math.max(...uppers)), utc: plain };
}

/** One line of an address when it is opened: the separator, the parameter's name, the rest. */
export interface AddressLine {
  lead: string;
  name: string | null;
  rest: string;
}

/**
 * The address cut where a person would cut it: the path, then one line per parameter.
 *
 * Nothing is added or removed - the lines, put end to end, are the address - so what is on the screen
 * is what was sent, and a line break is only a place to rest the eye. (`?` and `&` stay at the start of
 * the line they open, which is how an address is read aloud.)
 */
export function splitAddress(url: string): AddressLine[] {
  const cut = url.indexOf("?");
  if (cut < 0) {
    return [{ lead: "", name: null, rest: url }];
  }
  const lines: AddressLine[] = [{ lead: "", name: null, rest: url.slice(0, cut) }];
  url
    .slice(cut + 1)
    .split("&")
    .forEach((piece, index) => {
      const equals = piece.indexOf("=");
      lines.push({
        lead: index === 0 ? "?" : "&",
        name: equals < 0 ? piece : piece.slice(0, equals),
        rest: equals < 0 ? "" : piece.slice(equals),
      });
    });
  return lines;
}
