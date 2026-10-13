import { useMemo, type ReactNode } from "react";

import { assignPalettes, teamKey } from "./teamPalette";
import { TeamPaletteContext } from "./teamPaletteContext";

/** Gives the teams on the board their colours, all different (see `assignPalettes`). */
export function TeamPaletteProvider({
  teams,
  children,
}: {
  teams: readonly (string | null)[];
  children: ReactNode;
}) {
  const joined = [...new Set(teams.map((team) => teamKey(team) ?? ""))].sort().join("\u0000");
  // The names are the dependency: a refetch with the same teams keeps the same colours.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const assigned = useMemo(() => assignPalettes(teams), [joined]);
  return <TeamPaletteContext.Provider value={assigned}>{children}</TeamPaletteContext.Provider>;
}
