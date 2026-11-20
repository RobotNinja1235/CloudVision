import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { markReturnToDialog } from "@/components/dialogReturn";
import { ModalDialog } from "@/components/ModalDialog";

/**
 * The modal dialog's rules about what is outside it (the owner, 2026-11-03).
 *
 * - **The page behind does not scroll.** With the mouse over the dim area the wheel moved the page
 *   under the dialog. The page is held for as long as any dialog is open (a class on `<html>` that
 *   global.css turns into `overflow: hidden`), counted, because a list and the record opened from it
 *   are mounted one after the other.
 * - **A press beside a dialog that has a way back is that way back.** A record opened from a list has
 *   no close button - its way out is "back to the list" - and a click on the dim area beside it does
 *   the same, instead of throwing the reader out of everything. A dialog with no way back is still
 *   closed by that press, as it always was.
 * - **The dialog that is returned to makes no entrance.** It is the one the reader had a moment ago:
 *   it is put back where it was, with no veil and no rise (`modal-overlay--silent`), and keeps that for
 *   as long as it is open.
 */

const LOCK = "modal-open";

afterEach(() => {
  cleanup();
  document.documentElement.classList.remove(LOCK);
});

function overlay(): HTMLElement {
  return document.querySelector(".modal-overlay") as HTMLElement;
}

/** A press and its release on the dim area: how a person clicks beside the dialog. */
function pressOnOverlay() {
  fireEvent.mouseDown(overlay());
  fireEvent.mouseUp(overlay());
}

describe("the page behind a dialog", () => {

  it("is held while the dialog is open and let go when it closes", () => {
    const { unmount } = render(
      <ModalDialog titleId="t" onClose={() => undefined}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

    expect(document.documentElement).toHaveClass(LOCK);

    unmount();

    expect(document.documentElement).not.toHaveClass(LOCK);
  });

  it("is held until the last of two dialogs closes: a list gives way to its record and back", () => {
    const first = render(
      <ModalDialog titleId="a" onClose={() => undefined}>
        <h2 id="a">a</h2>
      </ModalDialog>,
    );
    const second = render(
      <ModalDialog titleId="b" onClose={() => undefined}>
        <h2 id="b">b</h2>
      </ModalDialog>,
    );

    first.unmount();
    expect(document.documentElement).toHaveClass(LOCK);

    second.unmount();
    expect(document.documentElement).not.toHaveClass(LOCK);
  });
});

describe("a press on the dim area", () => {
  it("closes a dialog that has no way back", () => {
    const onClose = vi.fn();
    render(
      <ModalDialog titleId="t" onClose={onClose}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

    pressOnOverlay();

    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("goes back, and does not close, a dialog that has a way back: the way back is its only way out", () => {
    const onClose = vi.fn();
    const onBack = vi.fn();
    render(
      <ModalDialog titleId="t" onClose={onClose} onOutsidePress={onBack}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

    pressOnOverlay();

    expect(onBack).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("is a dismissal only for a press that began on the dim area, back or not", () => {
    const onBack = vi.fn();
    render(
      <ModalDialog titleId="t" onClose={vi.fn()} onOutsidePress={onBack}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

    fireEvent.mouseDown(screen.getByRole("dialog"));
    fireEvent.mouseUp(overlay());
    // A press inside the dialog is not a press beside it.
    fireEvent.mouseDown(screen.getByRole("dialog"));
    fireEvent.mouseUp(screen.getByRole("dialog"));

    expect(onBack).not.toHaveBeenCalled();
  });

  it("is still not a dismissal when the press began inside and ended on the dim area (a selection)", () => {
    const onClose = vi.fn();
    render(
      <ModalDialog titleId="t" onClose={onClose}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

    fireEvent.mouseDown(screen.getByRole("dialog"));
    fireEvent.mouseUp(overlay());

    expect(onClose).not.toHaveBeenCalled();
  });

  it("leaves the keyboard alone: Escape closes a dialog whether or not it has a way back", () => {
    const onClose = vi.fn();
    const onBack = vi.fn();
    render(
      <ModalDialog titleId="t" onClose={onClose} onOutsidePress={onBack}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

    fireEvent.keyDown(document, { key: "Escape" });

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onBack).not.toHaveBeenCalled();
  });
});

describe("a dialog that is returned to", () => {
  afterEach(() => vi.restoreAllMocks());

  const open = () =>
    render(
      <ModalDialog titleId="t" onClose={() => undefined}>
        <h2 id="t">x</h2>
      </ModalDialog>,
    );

  it("is born without an entrance when the way back was just taken", () => {
    markReturnToDialog();

    open();

    expect(overlay()).toHaveClass("modal-overlay--silent");
  });

  it("is a dialog like any other when nothing was returned from", () => {
    // Long after the last way back.
    vi.spyOn(performance, "now").mockReturnValue(10_000_000);

    open();

    expect(overlay()).not.toHaveClass("modal-overlay--silent");
  });

  it("keeps its silence while it is open, and the next dialog opened after it has an entrance", () => {
    let clock = 1_000_000;
    vi.spyOn(performance, "now").mockImplementation(() => clock);
    markReturnToDialog();
    const first = open();
    expect(overlay()).toHaveClass("modal-overlay--silent");

    clock += 5_000;
    first.rerender(
      <ModalDialog titleId="t" onClose={() => undefined}>
        <h2 id="t">changed</h2>
      </ModalDialog>,
    );
    expect(overlay()).toHaveClass("modal-overlay--silent");
    first.unmount();

    open();
    expect(overlay()).not.toHaveClass("modal-overlay--silent");
  });

  it("is the one that mounts within a moment of the way back, and not one that mounts much later", () => {
    let clock = 2_000_000;
    vi.spyOn(performance, "now").mockImplementation(() => clock);
    markReturnToDialog();
    clock += 300;
    const soon = open();
    expect(overlay()).toHaveClass("modal-overlay--silent");
    soon.unmount();

    markReturnToDialog();
    clock += 700;
    open();
    expect(overlay()).not.toHaveClass("modal-overlay--silent");
  });
});
