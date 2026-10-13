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
 * hashed onto the same palette. The twelve colours are far apart in hue, and the board assigns them
 * together (`assignPalettes`) so that no two teams share one.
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
  { key: "blue", fill: "#c9e0fc", accent: "#2f7cf0" },
  { key: "green", fill: "#bfeacf", accent: "#1fa56a" },
  { key: "pink", fill: "#fbcad6", accent: "#ec4d6f" },
  { key: "amber", fill: "#f9e0a0", accent: "#eba91b" },
  { key: "purple", fill: "#d8cbf8", accent: "#8a5cf0" },
  { key: "cyan", fill: "#bde6f6", accent: "#1aa2d6" },
  { key: "orange", fill: "#fad0b2", accent: "#e4782d" },
  { key: "lime", fill: "#d3e8ad", accent: "#6f9e24" },
  { key: "magenta", fill: "#f1c4e9", accent: "#c13fb3" },
  { key: "brown", fill: "#e6cfb3", accent: "#9b6a33" },
  { key: "navy", fill: "#c3c8ea", accent: "#343b96" },
  { key: "slate", fill: "#cfd6e3", accent: "#5d6d8a" },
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
  "dr & backup": "slate",
  maintenance: "brown",
  projects: "magenta",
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

/**
 * The colours of the teams that are on the board together, with no two the same where
 * the palette allows it - and never the same as either of the two teams before.
 *
 * Each team starts from its own colour (the reference family, else the hash). Teams are
 * then taken in name order, the order the timeline lists them: a team whose colour is
 * already used by an earlier one moves to the next colour no earlier team has; with more
 * teams than colours it moves to the next one that is not either of the two before it,
 * so a team never shares a colour with the two above or the two below it.
 */
export function assignPalettes(teams: readonly (string | null)[]): Map<string, TeamPalette> {
  const keys = [
    ...new Set(teams.map((team) => teamKey(team)).filter((key): key is string => key !== null)),
  ].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" }));
  const assigned = new Map<string, TeamPalette>();
  const order: TeamPalette[] = [];
  for (const key of keys) {
    const start = PALETTES.indexOf(paletteFor(key));
    const taken = new Set(order.map((palette) => palette.key));
    const recent = new Set(order.slice(-2).map((palette) => palette.key));
    let chosen = PALETTES[start]!;
    for (let step = 0; step < PALETTES.length; step += 1) {
      const candidate = PALETTES[(start + step) % PALETTES.length]!;
      if (!taken.has(candidate.key)) {
        chosen = candidate;
        break;
      }
    }
    if (taken.has(chosen.key)) {
      for (let step = 0; step < PALETTES.length; step += 1) {
        const candidate = PALETTES[(start + step) % PALETTES.length]!;
        if (!recent.has(candidate.key)) {
          chosen = candidate;
          break;
        }
      }
    }
    assigned.set(key, chosen);
    order.push(chosen);
  }
  return assigned;
}

export function paletteFor(team: string | null): TeamPalette {
  const key = teamKey(team);
  if (key === null) return NEUTRAL_PALETTE;
  const named = REFERENCE_FAMILIES[key];
  if (named) return PALETTES.find((palette) => palette.key === named)!;
  return PALETTES[hash(key) % PALETTES.length]!;
}
