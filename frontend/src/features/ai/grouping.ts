import type { SessionSummary } from "@/types/sessions";

/**
 * Chat history, grouped the way a person remembers it.
 *
 * The boundaries are *calendar days in the reader's own timezone*, not elapsed
 * hours. A conversation at 23:50 last night is "אתמול" at 00:10 this morning,
 * twenty minutes later - and a rolling twenty-four-hour window would file it
 * under "היום", which is the one thing the label promises it is not.
 *
 * The reader's timezone is the browser's, deliberately. CloudVision's per-turn
 * timezone contract is about how the *assistant* resolves "last week" when it
 * queries; this is about which heading a row sits under on screen, and the
 * answer to that is wherever the person reading it happens to be. No zone name
 * is ever displayed.
 */

export const GROUP_TODAY = "היום";
export const GROUP_YESTERDAY = "אתמול";
export const GROUP_LAST_SEVEN_DAYS = "7 הימים האחרונים";
export const GROUP_OLDER = "מוקדם יותר";

/** The headings, in the order the sidebar shows them. */
export const GROUP_ORDER = [
  GROUP_TODAY,
  GROUP_YESTERDAY,
  GROUP_LAST_SEVEN_DAYS,
  GROUP_OLDER,
] as const;

export type GroupName = (typeof GROUP_ORDER)[number];

export interface SessionGroup {
  name: GroupName;
  sessions: SessionSummary[];
}

/** Midnight local time on the day this instant falls in. */
function startOfDay(value: Date): Date {
  return new Date(value.getFullYear(), value.getMonth(), value.getDate());
}

const DAY_MS = 24 * 60 * 60 * 1000;

/**
 * How many calendar days ago this happened, from the reader's midnight.
 *
 * Negative for a future timestamp, which a clock skew between browser and
 * server can genuinely produce. Such a row is grouped under "היום" rather than
 * given a heading of its own: it is a few seconds of skew, not a conversation
 * from tomorrow.
 */
export function daysAgo(timestamp: string, now: Date): number | null {
  const when = new Date(timestamp);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  const difference = startOfDay(now).getTime() - startOfDay(when).getTime();
  return Math.round(difference / DAY_MS);
}

export function groupNameFor(timestamp: string, now: Date): GroupName {
  const days = daysAgo(timestamp, now);
  if (days === null) {
    // An unparseable timestamp is not a reason to drop a conversation from the
    // history. It goes to the bottom, where it is still reachable.
    return GROUP_OLDER;
  }
  if (days <= 0) {
    return GROUP_TODAY;
  }
  if (days === 1) {
    return GROUP_YESTERDAY;
  }
  // Two to seven days back. "7 הימים האחרונים" reads as the last week, and the
  // two days already named above are part of it - so this is what is left of
  // that week once they have their own headings.
  if (days <= 7) {
    return GROUP_LAST_SEVEN_DAYS;
  }
  return GROUP_OLDER;
}

/** When a conversation last counted as active. */
export function activityOf(session: SessionSummary): string {
  return session.last_message_at ?? session.updated_at ?? session.created_at;
}

/**
 * Group a page of history, preserving the server's ordering within each group.
 *
 * Empty groups are omitted rather than rendered as a heading over nothing.
 */
export function groupSessions(sessions: SessionSummary[], now: Date): SessionGroup[] {
  const buckets = new Map<GroupName, SessionSummary[]>();
  for (const session of sessions) {
    const name = groupNameFor(activityOf(session), now);
    const bucket = buckets.get(name);
    if (bucket) {
      bucket.push(session);
    } else {
      buckets.set(name, [session]);
    }
  }
  return GROUP_ORDER.filter((name) => (buckets.get(name)?.length ?? 0) > 0).map((name) => ({
    name,
    sessions: buckets.get(name) as SessionSummary[],
  }));
}

/**
 * When a message was written, as it is said aloud: "היום, 10:24", "אתמול, 16:32", and a full date
 * for anything older. The day is spelled out because a message is read on its own, away from the
 * heading a sidebar row sits under.
 */
export function messageTimeLabel(timestamp: string, now: Date): string {
  const when = new Date(timestamp);
  if (Number.isNaN(when.getTime())) {
    return "";
  }
  const clock = when.toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit" });
  const days = daysAgo(timestamp, now);
  if (days !== null && days <= 0) {
    return `${GROUP_TODAY}, ${clock}`;
  }
  if (days === 1) {
    return `${GROUP_YESTERDAY}, ${clock}`;
  }
  const date = when.toLocaleDateString("he-IL", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
  return `${date}, ${clock}`;
}

/**
 * The time shown beside a conversation.
 *
 * Today's rows show a clock; older rows show a date, because "14:28" on a row
 * filed under last week tells the reader nothing they can use.
 */
export function sessionTimeLabel(timestamp: string, now: Date): string {
  const when = new Date(timestamp);
  if (Number.isNaN(when.getTime())) {
    return "";
  }
  const days = daysAgo(timestamp, now);
  if (days !== null && days <= 0) {
    return when.toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit" });
  }
  return when.toLocaleDateString("he-IL", { day: "2-digit", month: "2-digit" });
}
