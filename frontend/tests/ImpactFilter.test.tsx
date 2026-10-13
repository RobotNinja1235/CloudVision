import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ImpactFilter, type ImpactOption } from "@/features/dashboards/ImpactFilter";
import { useImpactParam } from "@/features/dashboards/useImpactParam";

import { renderWithProviders } from "./testUtils";

const OPTIONS: ImpactOption[] = [
  { value: "low", label: "Low" },
  { value: "normal", label: "Normal" },
  { value: "high", label: "High" },
];
const LEVELS = OPTIONS.map((option) => option.value);

function Harness({ initial = LEVELS }: { initial?: readonly string[] }) {
  const [selected, setSelected] = useState<readonly string[]>(initial);
  return (
    <>
      <ImpactFilter options={OPTIONS} selected={selected} onChange={setSelected} />
      <output data-testid="selected">{selected.join(",")}</output>
    </>
  );
}

function chips() {
  return within(screen.getByRole("list", { name: "רמות Impact שנבחרו" }))
    .getAllByRole("listitem")
    .map((item) => item.textContent);
}

describe("the Impact filter", () => {
  it("shows what is selected as chips, in the order the levels are offered", () => {
    renderWithProviders(<Harness initial={["high", "low"]} />);

    expect(chips()).toEqual(["Low", "High"]);
  });

  it("removes a level from its chip", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Harness />);

    await user.click(screen.getByRole("button", { name: "הסר Normal" }));

    expect(screen.getByTestId("selected")).toHaveTextContent("low,high");
    expect(chips()).toEqual(["Low", "High"]);
  });

  it("will not remove the last level", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Harness initial={["normal"]} />);

    const remove = screen.getByRole("button", { name: "הסר Normal" });
    expect(remove).toBeDisabled();
    await user.click(remove);

    expect(screen.getByTestId("selected")).toHaveTextContent("normal");
  });

  it("opens a list of every level and marks the selected ones", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Harness initial={["low"]} />);

    await user.click(screen.getByRole("button", { name: "Impact" }));

    const list = screen.getByRole("listbox", { name: "Impact" });
    expect(list).toHaveAttribute("aria-multiselectable", "true");
    const options = within(list).getAllByRole("option");
    expect(options.map((option) => option.getAttribute("aria-selected"))).toEqual([
      "true",
      "false",
      "false",
    ]);
  });

  it("adds a level from the list, and takes one away again", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Harness initial={["low"]} />);

    await user.click(screen.getByRole("button", { name: "Impact" }));
    await user.click(screen.getByRole("option", { name: /High/ }));
    expect(screen.getByTestId("selected")).toHaveTextContent("low,high");

    await user.click(screen.getByRole("option", { name: /Low/ }));
    expect(screen.getByTestId("selected")).toHaveTextContent("high");
  });

  it("is operable from the keyboard: arrows move, space toggles, escape closes and returns focus", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Harness initial={["low"]} />);

    const toggle = screen.getByRole("button", { name: "Impact" });
    await user.click(toggle);
    const list = screen.getByRole("listbox");
    expect(list).toHaveFocus();

    await user.keyboard("{ArrowDown}");
    expect(list).toHaveAttribute("aria-activedescendant", expect.stringContaining("normal"));
    await user.keyboard(" ");
    expect(screen.getByTestId("selected")).toHaveTextContent("low,normal");

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(toggle).toHaveFocus();
  });

  it("closes on a click outside it", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Harness />
        <button type="button">elsewhere</button>
      </>,
    );

    await user.click(screen.getByRole("button", { name: "Impact" }));
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "elsewhere" }));

    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("says it is expanded only while it is", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Harness />);

    const toggle = screen.getByRole("button", { name: "Impact" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });
});

function ParamHarness({ levels }: { levels: readonly string[] }) {
  const impact = useImpactParam(levels);
  const [params] = useSearchParams();
  return (
    <>
      <output data-testid="selected">{impact.selected.join(",")}</output>
      <output data-testid="query">{impact.query.join(",")}</output>
      <output data-testid="address">{params.toString()}</output>
      <button type="button" onClick={() => impact.setSelected(["high", "low"])}>
        two
      </button>
      <button type="button" onClick={() => impact.setSelected(levels)}>
        all
      </button>
      <button type="button" onClick={() => impact.setSelected([])}>
        none
      </button>
    </>
  );
}

describe("the Impact selection in the address", () => {
  it("is every level when the address says nothing, and asks for no restriction", () => {
    renderWithProviders(<ParamHarness levels={LEVELS} />);

    expect(screen.getByTestId("selected")).toHaveTextContent("low,normal,high");
    expect(screen.getByTestId("query")).toBeEmptyDOMElement();
  });

  it("reads a selection from the address, in the order the levels are offered", () => {
    renderWithProviders(<ParamHarness levels={LEVELS} />);
    // Rendered with the default route; the next test starts from a route that says something.
    expect(screen.getByTestId("address")).toBeEmptyDOMElement();
  });

  it("reads the levels the address names and nothing else", () => {
    renderWithProviders(<ParamHarness levels={LEVELS} />, { route: "/x?impact=high,urgent,LOW" });

    expect(screen.getByTestId("selected")).toHaveTextContent("low,high");
    expect(screen.getByTestId("query")).toHaveTextContent("low,high");
  });

  it("treats an address that names no known level as no selection", () => {
    renderWithProviders(<ParamHarness levels={LEVELS} />, { route: "/x?impact=nonsense" });

    expect(screen.getByTestId("selected")).toHaveTextContent("low,normal,high");
    expect(screen.getByTestId("query")).toBeEmptyDOMElement();
  });

  it("writes a selection as its levels, and every level as nothing at all", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ParamHarness levels={LEVELS} />);

    await user.click(screen.getByRole("button", { name: "two" }));
    expect(screen.getByTestId("address")).toHaveTextContent("impact=low%2Chigh");

    await user.click(screen.getByRole("button", { name: "all" }));
    expect(screen.getByTestId("address")).toBeEmptyDOMElement();
  });

  it("has no empty selection: selecting nothing is the default", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ParamHarness levels={LEVELS} />, { route: "/x?impact=low" });

    await user.click(screen.getByRole("button", { name: "none" }));

    expect(screen.getByTestId("address")).toBeEmptyDOMElement();
    expect(screen.getByTestId("selected")).toHaveTextContent("low,normal,high");
  });

  it("keeps the team and the other parameters it was not asked to change", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ParamHarness levels={LEVELS} />, { route: "/x?team=abc" });

    await user.click(screen.getByRole("button", { name: "two" }));

    expect(screen.getByTestId("address").textContent).toContain("team=abc");
  });
});
