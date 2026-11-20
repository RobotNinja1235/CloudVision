// How far behind the system is, said the way a person says it (see SyncBanner).

/** How far behind, said the way a person says it. */
export function behindText(minutes: number): string {
  if (minutes < 60) {
    return minutes <= 1 ? "דקה" : `${minutes} דקות`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 48) {
    return hours === 1 ? "שעה" : hours === 2 ? "שעתיים" : `${hours} שעות`;
  }
  const days = Math.floor(hours / 24);
  return `${days} ימים`;
}
