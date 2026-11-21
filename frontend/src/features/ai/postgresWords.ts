import { formatBytes } from "./jsonText";

/** How the Postgres DB category says a size and a version. */

/** A size the way a person says it: the shared formatter, and gigabytes above it. */
export function sizeText(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }
  return formatBytes(bytes);
}

/** "16.15 (Debian 16.15-1.pgdg12+2)" is said "16.15": the build is for whoever asks (the full text is the tooltip). */
export function shortVersion(version: string): string {
  return version.trim().split(/\s+/)[0] ?? "";
}
