/**
 * The colours of the teams on the board: all different, and never the same as the two
 * teams above or below.
 */
import { describe, expect, it } from "vitest";

import { PALETTES, assignPalettes, paletteFor } from "@/features/coordination/teamPalette";

const NAMES = [
  "Data",
  "Identity",
  "Network",
  "Observability",
  "Software",
  "Storage",
  "Security",
  "Cloud Platform",
  "Databases",
  "Infrastructure",
  "Applications",
  "Projects",
];

describe("assigning the board's team colours", () => {
  it("gives every team its own colour when the palette has enough", () => {
    const assigned = assignPalettes(NAMES);

    expect(new Set([...assigned.values()].map((palette) => palette.key)).size).toBe(NAMES.length);
  });

  it("never gives a team the colour of either of the two before it, even with more teams than colours", () => {
    const many = Array.from({ length: 30 }, (_, i) => `Team ${String(i).padStart(2, "0")}`);
    const assigned = assignPalettes(many);
    const ordered = [...assigned.keys()].sort((a, b) => a.localeCompare(b));
    const colours = ordered.map((key) => assigned.get(key)!.key);

    colours.forEach((colour, index) => {
      expect(colour).not.toBe(colours[index - 1]);
      expect(colour).not.toBe(colours[index - 2]);
    });
  });

  it("is the same for the same teams in any order, and ignores case and spacing", () => {
    const one = assignPalettes(["Network", "data", "  Software "]);
    const two = assignPalettes(["software", "Data", "network"]);

    expect([...one.entries()]).toEqual([...two.entries()]);
  });

  it("keeps a team's own colour when nothing clashes", () => {
    expect(assignPalettes(["Network"]).get("network")).toBe(paletteFor("Network"));
  });

  it("has nothing for a team that is not named", () => {
    expect(assignPalettes([null, " "]).size).toBe(0);
    expect(PALETTES.length).toBeGreaterThanOrEqual(12);
  });
});
