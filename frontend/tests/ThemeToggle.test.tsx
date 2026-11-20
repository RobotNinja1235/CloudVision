/**
 * The header's switch between the bright and the dark look, and what it leaves behind.
 *
 * The look lives in one attribute on `<html>` (`data-theme="dark"`; bright is no attribute at all), is
 * remembered in the browser, and followed by a second open tab. jsdom paints nothing, so what is pinned
 * here is the state and the markup: the switch says what it is to a screen reader, the attribute and the
 * storage change together, a blocked storage does not break it, and the colours of the two themes -
 * which are CSS - are held by `darkTheme.test.ts`.
 */

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { THEME_FADE_MS, THEME_STORAGE_KEY, currentTheme } from "@/features/theme/theme";
import { THEME_SWITCH_LABEL, ThemeToggle } from "@/features/theme/ThemeToggle";

import { renderWithProviders } from "./testUtils";

const root = document.documentElement;

function switchControl() {
  return screen.getByRole("switch", { name: THEME_SWITCH_LABEL });
}

beforeEach(() => {
  root.removeAttribute("data-theme");
  root.classList.remove("theme-switching");
  window.localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(document, "startViewTransition");
  Reflect.deleteProperty(root, "animate");
  root.removeAttribute("data-theme");
  root.classList.remove("theme-switching");
  window.localStorage.clear();
});

describe("the switch", () => {
  it("starts bright, and says so to a screen reader", () => {
    render(<ThemeToggle />);

    expect(switchControl()).toHaveAttribute("aria-checked", "false");
    expect(switchControl()).toHaveAttribute("title", "מעבר למצב כהה");
    expect(root).not.toHaveAttribute("data-theme");
    expect(currentTheme()).toBe("light");
  });

  it("has a mark for each mode: a sun for bright, a crescent for dark", () => {
    const { container } = render(<ThemeToggle />);

    // The knob carries the mark of the current mode, and the other waits at the far end of the track.
    expect(container.querySelector(".theme-toggle__icon--sun")).not.toBeNull();
    expect(container.querySelector(".theme-toggle__icon--moon")).not.toBeNull();
    expect(container.querySelectorAll(".theme-toggle__glyph")).toHaveLength(2);
    // Decoration: a screen reader reads the switch, not its pictures.
    for (const svg of container.querySelectorAll("svg")) {
      expect(svg).toHaveAttribute("aria-hidden", "true");
    }
  });

  it("goes dark and back, and the attribute, the storage and the switch agree each time", async () => {
    const user = userEvent.setup();
    render(<ThemeToggle />);

    await user.click(switchControl());
    expect(root).toHaveAttribute("data-theme", "dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(switchControl()).toHaveAttribute("aria-checked", "true");
    expect(switchControl()).toHaveAttribute("title", "מעבר למצב בהיר");

    await user.click(switchControl());
    // Bright is the absence of the attribute: nothing is left on the page.
    expect(root).not.toHaveAttribute("data-theme");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(switchControl()).toHaveAttribute("aria-checked", "false");
  });

  it("works from the keyboard, as every switch does", async () => {
    const user = userEvent.setup();
    render(<ThemeToggle />);

    await user.tab();
    expect(switchControl()).toHaveFocus();
    await user.keyboard(" ");
    expect(root).toHaveAttribute("data-theme", "dark");
    await user.keyboard("{Enter}");
    expect(root).not.toHaveAttribute("data-theme");
  });
});

describe("what the browser remembers", () => {
  it("opens dark when dark was chosen last time", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");

    render(<ThemeToggle />);

    expect(root).toHaveAttribute("data-theme", "dark");
    expect(switchControl()).toHaveAttribute("aria-checked", "true");
  });

  it("opens bright for anything else it finds there", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "sepia");

    render(<ThemeToggle />);

    expect(root).not.toHaveAttribute("data-theme");
    expect(switchControl()).toHaveAttribute("aria-checked", "false");
  });

  it("does not ask the operating system: a machine that prefers dark still opens bright", () => {
    const matchMedia = vi.fn().mockReturnValue({ matches: true, addEventListener: vi.fn() });
    vi.stubGlobal("matchMedia", matchMedia);

    render(<ThemeToggle />);

    expect(matchMedia).not.toHaveBeenCalled();
    expect(root).not.toHaveAttribute("data-theme");
  });

  it("follows another tab that switched", () => {
    render(<ThemeToggle />);
    expect(switchControl()).toHaveAttribute("aria-checked", "false");

    act(() => {
      window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
      window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY }));
    });
    expect(root).toHaveAttribute("data-theme", "dark");
    expect(switchControl()).toHaveAttribute("aria-checked", "true");

    act(() => {
      window.localStorage.setItem(THEME_STORAGE_KEY, "light");
      window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY }));
    });
    expect(root).not.toHaveAttribute("data-theme");
    expect(switchControl()).toHaveAttribute("aria-checked", "false");
  });

  it("ignores what another tab did to some other key", () => {
    render(<ThemeToggle />);

    act(() => {
      window.localStorage.setItem("cloudvision.something-else", "dark");
      window.dispatchEvent(new StorageEvent("storage", { key: "cloudvision.something-else" }));
    });

    expect(root).not.toHaveAttribute("data-theme");
  });

  it("still switches when the browser will not let the page store anything", async () => {
    const user = userEvent.setup();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });

    render(<ThemeToggle />);
    expect(switchControl()).toHaveAttribute("aria-checked", "false");

    await user.click(switchControl());
    // It lasts for as long as the page is open, which is all it can.
    expect(root).toHaveAttribute("data-theme", "dark");
    expect(switchControl()).toHaveAttribute("aria-checked", "true");
  });
});

describe("how the page changes look", () => {
  it("eases every colour while it changes, and only while it changes", () => {
    vi.useFakeTimers();
    render(<ThemeToggle />);

    fireEvent.click(switchControl());
    expect(root).toHaveClass("theme-switching");
    expect(root).toHaveAttribute("data-theme", "dark");

    act(() => {
      vi.advanceTimersByTime(THEME_FADE_MS + 100);
    });
    // A hover or a focus ring must never be slowed down by the fade afterwards.
    expect(root).not.toHaveClass("theme-switching");
  });

  it("spreads from the switch as a circle where the browser can draw one", async () => {
    const animate = vi.fn();
    const startViewTransition = vi.fn((update: () => void) => {
      update();
      return { ready: Promise.resolve(), finished: Promise.resolve() };
    });
    Object.defineProperty(document, "startViewTransition", {
      configurable: true,
      value: startViewTransition,
    });
    Object.defineProperty(root, "animate", { configurable: true, value: animate });
    render(<ThemeToggle />);

    fireEvent.click(switchControl());
    await act(async () => {
      await Promise.resolve();
    });

    expect(startViewTransition).toHaveBeenCalledTimes(1);
    expect(root).toHaveAttribute("data-theme", "dark");
    // The circle grows over the new page: it is the new snapshot that is clipped.
    expect(animate).toHaveBeenCalledTimes(1);
    const [keyframes, options] = animate.mock.calls[0] as [
      { clipPath: string[] },
      { pseudoElement: string },
    ];
    expect(keyframes.clipPath[0]).toMatch(/^circle\(0px at /);
    expect(keyframes.clipPath[1]).toMatch(/^circle\([1-9]/);
    expect(options.pseudoElement).toBe("::view-transition-new(root)");
    // The eased fade is the fallback: it is not also on the page.
    expect(root).not.toHaveClass("theme-switching");
  });

  it("does not leave a stale class or attribute behind after a round trip", async () => {
    const user = userEvent.setup();
    render(<ThemeToggle />);

    await user.click(switchControl());
    await user.click(switchControl());

    expect(root.getAttribute("data-theme")).toBeNull();
    expect(root.getAttribute("style")).toBeNull();
  });
});

describe("in the header", () => {
  it("is the last control of the banner, after the knowledge sources", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response("{}", { status: 200 }))),
    );
    renderWithProviders(<App />, { route: "/ai" });

    const banner = await screen.findByRole("banner", { name: "כותרת CloudVision" });
    const control = within(banner).getByRole("switch", { name: THEME_SWITCH_LABEL });

    expect(banner.lastElementChild).toBe(control);
    expect(within(banner).getByRole("button", { name: /מקורות/ })).toBeInTheDocument();
  }, 60_000);
});
