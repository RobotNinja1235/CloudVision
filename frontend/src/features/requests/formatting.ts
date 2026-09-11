import type { TeamBucketLike } from "@/features/teams/identity";
import { resolveTeamLabel } from "@/features/teams/identity";
/**
 * Turning Request API numbers into Hebrew text.
 *
 * The API sends ages as seconds on purpose: charts need numeric axes, and
 * rounding is a presentation decision the backend should not pre-empt. This
 * module is where that decision is made, once.
 */

/**
 * Seconds as something a person reads. Rounded to the minute.
 *
 * **Deliberately does not take an absolute value.** Wrapping the input in
 * `Math.abs` would mean a negative duration — an impossible age that the server
 * should never have sent — arrives on screen as a perfectly ordinary positive
 * one. That is repair, and repair is exactly what the runtime validator exists
 * to prevent: an invalid value must fail its query and show an error, not be
 * quietly made presentable.
 *
 * Values reaching here have already been validated as non-negative. A negative
 * one is therefore a bug upstream, and rendering it with a minus sign makes
 * that visible instead of hiding it.
 */
export function formatDuration(seconds: number): string {
  const negative = seconds < 0;
  const total = Math.round(Math.abs(seconds));
  const days = Math.floor(total / 86_400);
  const hours = Math.floor((total % 86_400) / 3_600);
  const minutes = Math.floor((total % 3_600) / 60);

  const parts: string[] = [];
  if (days) parts.push(`${days} ימים`);
  if (hours) parts.push(`${hours} שעות`);
  if (minutes || parts.length === 0) parts.push(`${minutes} דקות`);
  const text = parts.join(" ו-");
  return negative ? `−${text}` : text;
}

/**
 * An age, from the seconds the database computed.
 *
 * Deliberately takes seconds rather than a timestamp: the age authority is the
 * database's own capture clock, and recomputing it here from `Date.now()` would
 * substitute the browser's clock for it.
 */
export function formatAge(seconds: number): string {
  return formatDuration(seconds);
}

/** A bucket start as a short Hebrew date label. */
export function formatBucket(iso: string, timeZone: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleDateString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
  });
}

/** A capture instant, so the reader knows how current a snapshot is. */
export function formatCapturedAt(iso: string, timeZone: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * How a team bucket should be named.
 *
 * Only a `mapped` group has a name CloudVision stands behind. An ambiguous
 * mapping says so rather than picking a claimant, because a confident wrong
 * team name is invisible to a reader in a way an admitted ambiguity is not.
 *
 * Delegates to the one shared rule in `features/teams/identity`. It used to
 * carry its own copy, and the copies drifted - this one dropped the identity
 * that tells two unresolved groups apart, so every group on the page rendered
 * as the same sentence.
 */
export function requestTeamLabel(bucket: {
  team_id: string | null;
  team_name: string | null;
  mapping_status?: string;
}): string {
  return resolveTeamLabel(bucket as TeamBucketLike);
}
