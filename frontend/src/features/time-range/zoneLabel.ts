/**
 * The applied zone, named rather than identified.
 *
 * `Asia/Jerusalem` is a database key. It is precise, and it is not what a
 * reader of a dashboard needs: they need to know which clock the dates are on,
 * and `שעון ישראל` says that where the identifier only implies it.
 *
 * Derived through `Intl` rather than a hand-written map, so an operator in a
 * differently configured deployment gets their own zone named properly instead
 * of a fallback. If the runtime cannot name it the identifier is still better
 * than nothing - an unnamed window is the one thing worse than a technical one.
 */
export function zoneLabel(timezone: string): string {
  try {
    const parts = new Intl.DateTimeFormat("he-IL", {
      timeZone: timezone,
      timeZoneName: "long",
    }).formatToParts(new Date());
    return parts.find((part) => part.type === "timeZoneName")?.value ?? timezone;
  } catch {
    return timezone;
  }
}
