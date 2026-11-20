import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { cloneElement, type ReactElement } from "react";
import type * as Recharts from "recharts";
import { describe, expect, it, vi } from "vitest";

import { HorizontalBars } from "@/features/dashboards/charts";

/**
 * A bar that is also a button.
 *
 * The False Urgent card lets a bar open the tickets behind it. jsdom lays nothing out, so the
 * charting library's container is given a size here and the bars are drawn for real; what is pinned
 * is the contract the card relies on: one button per bar, named for what it opens, that a pointer,
 * Enter and Space all press - and that a chart given no handler has none.
 */
vi.mock("recharts", async (original) => {
  const library = await original<typeof Recharts>();
  return {
    ...library,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children, { width: 640, height: 320 } as object),
  };
});

const BARS = [
  { label: "Help Desk", value: 5, text: "5" },
  { label: "Network", value: 2, text: "2" },
];

function chart(onSelect?: (index: number) => void) {
  return render(
    <HorizontalBars bars={BARS} name="False Urgent" caption="מספר טיקטים" onSelect={onSelect} />,
  );
}

describe("a chart's bars", () => {
  it("are one button each when the chart has somewhere to go, named for what they open", () => {
    chart(() => undefined);

    const buttons = screen.getAllByRole("button");
    const bars = buttons.filter((button) => button.classList.contains("ops-bar-button"));
    const names = buttons.filter((button) => button.classList.contains("ops-axis-button"));

    // A bar and its name on the axis are two targets for one list.
    expect(buttons).toHaveLength(4);
    expect(bars.map((button) => button.getAttribute("aria-label"))).toEqual([
      "Help Desk: 5. פתיחת הרשומות",
      "Network: 2. פתיחת הרשומות",
    ]);
    expect(names.map((button) => button.getAttribute("aria-label"))).toEqual([
      "Help Desk. פתיחת הרשומות",
      "Network. פתיחת הרשומות",
    ]);
  });

  it("make the name on the axis open the same list as its bar", async () => {
    const user = userEvent.setup();
    const pressed: number[] = [];
    chart((index) => pressed.push(index));

    await user.click(screen.getByRole("button", { name: "Network. פתיחת הרשומות" }));

    expect(pressed).toEqual([1]);
  });

  it("are plain bars, and not tab stops, when the chart has no handler", () => {
    chart();

    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("tell the chart which bar was pressed", async () => {
    const user = userEvent.setup();
    const pressed: number[] = [];
    chart((index) => pressed.push(index));

    await user.click(screen.getByRole("button", { name: /Network:/ }));

    expect(pressed).toEqual([1]);
  });

  it("answer the keyboard: Enter and Space press the focused bar", async () => {
    const user = userEvent.setup();
    const pressed: number[] = [];
    chart((index) => pressed.push(index));

    screen.getByRole("button", { name: /Help Desk:/ }).focus();
    await user.keyboard("{Enter}");
    await user.keyboard(" ");

    expect(pressed).toEqual([0, 0]);
  });

  it("are reachable by Tab, in the order they are drawn", async () => {
    const user = userEvent.setup();
    chart(() => undefined);

    // The charting library puts its own surface in the tab order first; the bars follow it.
    const reached: string[] = [];
    for (let press = 0; press < 5; press += 1) {
      await user.tab();
      const label = document.activeElement?.getAttribute("aria-label");
      if (label?.includes(": ") && label.includes("פתיחת הרשומות")) {
        reached.push(label.split(":")[0] as string);
      }
    }

    expect(reached).toEqual(["Help Desk", "Network"]);
  });

  it("keep a long team name whole by giving the labels the room they need", () => {
    const { container } = render(
      <HorizontalBars
        bars={[{ label: "Compute-Switch-CTS", value: 3, text: "3" }]}
        name="x"
        caption="y"
      />,
    );

    const label = Array.from(container.querySelectorAll("text")).find((node) =>
      node.textContent?.includes("Compute-Switch-CTS"),
    );
    expect(label?.textContent).toBe("Compute-Switch-CTS");
  });
});

describe("a chart with more than five bars", () => {
  const MANY = [
    { label: "Network", value: 7, text: "7" },
    { label: "Core", value: 1, text: "1" },
    { label: "NocNoc", value: 6, text: "6" },
    { label: "Storage", value: 5, text: "5" },
    { label: "NocBen", value: 4, text: "4" },
    { label: "Noc", value: 3, text: "3" },
    { label: "Data", value: 2, text: "2" },
  ];

  it("draws the five largest, in the order the page gave them", () => {
    render(<HorizontalBars bars={MANY} name="x" caption="ימים" onSelect={() => undefined} />);

    const bars = screen
      .getAllByRole("button")
      .filter((button) => button.classList.contains("ops-bar-button"));

    expect(bars.map((button) => button.getAttribute("aria-label")?.split(":")[0])).toEqual([
      "Network",
      "NocNoc",
      "Storage",
      "NocBen",
      "Noc",
    ]);
  });

  it("still opens the list of the bar that was pressed, by its place in the page's own list", async () => {
    const user = userEvent.setup();
    const pressed: number[] = [];
    render(
      <HorizontalBars
        bars={MANY}
        name="x"
        caption="ימים"
        onSelect={(index) => pressed.push(index)}
      />,
    );

    await user.click(screen.getByRole("button", { name: /^NocBen:/ }));

    expect(pressed).toEqual([4]);
  });

  it("says nothing about a limit when five or fewer are drawn", () => {
    render(<HorizontalBars bars={MANY.slice(0, 5)} name="x" caption="ימים" />);

    expect(screen.queryByText(/מוצגים/)).toBeNull();
  });
});
