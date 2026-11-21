/**
 * How a time and a count are written in the sources window: the product's own way, in the zone the
 * application is set to. Shared by its three categories (ServiceNow, Grafana, Postgres DB).
 */

/** Day-month-year and a clock, the way the rest of the product writes a time, in `timeZone`. */
export function formatWhen(
  value: string | null,
  timeZone: string,
): { short: string; long: string } | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  const date = when.toLocaleDateString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
  const time = when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
  return {
    short: `${date} ${time}`,
    long: when.toLocaleString("he-IL", { timeZone, dateStyle: "medium", timeStyle: "medium" }),
  };
}

/** The name of a zone for a reader: Israel's own is said as the clock they know. */
export function zoneName(timeZone: string): string {
  return timeZone === "Asia/Jerusalem" ? "שעון ישראל" : timeZone;
}

/** The clock alone: "16:06", in `timeZone`. */
export function formatClock(value: string | null, timeZone: string): string | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  return when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
}

export function rowsLabel(count: number): string {
  return count === 1 ? "רשומה אחת" : `${count} רשומות`;
}
