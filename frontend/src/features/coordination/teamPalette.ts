/**
 * Team colours for the coordination board.
 *
 * **Colour identifies the team - never status, risk or overlap.** Two Database
 * activities running at once are the same green, and neither turns red because
 * they overlap: overlap is an ordinary schedule condition, not an alert.
 *
 * **Derived from team identity, never from position.** A colour picked by the
 * team's index in today's list would change the day a new team appeared, and
 * the meeting would stop recognising its own board. So the palette key is a
 * function of the team's name alone: the families the reference design shows
 * are kept for the team names it shows them for, and every other name is
 * hashed onto the same palette. Two teams can share a family - a hash cannot
 * promise otherwise - and the label beside every card is what disambiguates.
 *
 * The Change mirror stores the owning team as its display name, which is the
 * only identity this page has for it. A card with no team gets the neutral
 * family and says so; it is never filed under somebody else's colour.
 */

export interface TeamPalette {
  key: string;
  /** Pale card fill. */
  fill: string;
  /** Accent edge and legend dot. */
  accent: string;
}

export const PALETTES: readonly TeamPalette[] = [
  { key: "blue", fill: "#dcebfd", accent: "#2f7cf0" },
  { key: "green", fill: "#d5f2e4", accent: "#1fa56a" },
  { key: "pink", fill: "#fde0e7", accent: "#ec4d6f" },
  { key: "amber", fill: "#fcefcc", accent: "#eba91b" },
  { key: "purple", fill: "#e8e0fb", accent: "#8a5cf0" },
  { key: "cyan", fill: "#d6f0fa", accent: "#1aa2d6" },
  { key: "teal", fill: "#d2efe8", accent: "#12a086" },
  { key: "rose", fill: "#fbdde2", accent: "#dc536b" },
  { key: "violet", fill: "#ebdefa", accent: "#9d58e4" },
  { key: "indigo", fill: "#e0e4fb", accent: "#4f5fd9" },
  { key: "lime", fill: "#e7f3d3", accent: "#6f9e24" },
  { key: "orange", fill: "#fde6d6", accent: "#e4782d" },
];

export const NEUTRAL_PALETTE: TeamPalette = { key: "neutral", fill: "#e8edf4", accent: "#7b8aa3" };

/** The families the reference design assigns, by team name. */
const REFERENCE_FAMILIES: Record<string, string> = {
  "cloud platform": "blue",
  databases: "green",
  network: "pink",
  security: "amber",
  infrastructure: "purple",
  applications: "cyan",
  "dr & backup": "teal",
  maintenance: "rose",
  projects: "violet",
  other: "blue",
};

/** The label a card shows for an activity with no owning team. */
export const NO_TEAM_LABEL = "ללא צוות";

export function teamKey(team: string | null): string | null {
  const normalised = team?.trim().replace(/\s+/g, " ").toLowerCase() ?? "";
  return normalised === "" ? null : normalised;
}

/** FNV-1a, 32-bit. Stable across sessions and browsers, which is all it needs to be. */
function hash(text: string): number {
  let value = 0x811c9dc5;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 0x01000193) >>> 0;
  }
  return value >>> 0;
}

export function paletteFor(team: string | null): TeamPalette {
  const key = teamKey(team);
  if (key === null) return NEUTRAL_PALETTE;
  const named = REFERENCE_FAMILIES[key];
  if (named) return PALETTES.find((palette) => palette.key === named)!;
  return PALETTES[hash(key) % PALETTES.length]!;
}
