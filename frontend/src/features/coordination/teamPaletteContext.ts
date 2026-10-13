import { createContext, useContext } from "react";

import { NEUTRAL_PALETTE, paletteFor, teamKey, type TeamPalette } from "./teamPalette";

/**
 * The colours of the teams on the board, decided together so that no two teams share
 * one (see `assignPalettes`). Everything that paints a team - a card, the legend dot,
 * the record's team - asks here, so a team is one colour wherever it appears.
 */
export const TeamPaletteContext = createContext<ReadonlyMap<string, TeamPalette> | null>(null);

/** A lookup for a team's colour: the board's assignment, else the team's own colour. */
export function usePaletteFor(): (team: string | null) => TeamPalette {
  const assigned = useContext(TeamPaletteContext);
  return (team) => {
    const key = teamKey(team);
    if (key === null) return NEUTRAL_PALETTE;
    return assigned?.get(key) ?? paletteFor(team);
  };
}
