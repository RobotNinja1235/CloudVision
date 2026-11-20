import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AnswerText } from "@/features/ai/AnswerText";
import { answerBlocks } from "@/features/ai/answerBlocks";
import { withFigures } from "@/features/ai/figures";

/** The text of the figures `withFigures` set apart, in order. */
function figuresIn(text: string): string[] {
  const { container } = render(<p>{withFigures(text)}</p>);
  const found = [...container.querySelectorAll(".answer-text__figure")].map(
    (element) => element.textContent ?? "",
  );
  container.remove();
  return found;
}

describe("the shape of an answer", () => {
  it("is one paragraph when it is one line", () => {
    expect(answerBlocks("היו ארבע פעילויות החודש.")).toEqual([
      { kind: "paragraph", text: "היו ארבע פעילויות החודש." },
    ]);
  });

  it("splits paragraphs at a blank line and keeps a single line break inside one", () => {
    expect(answerBlocks("שורה א\nשורה ב\n\nפסקה שנייה")).toEqual([
      { kind: "paragraph", text: "שורה א\nשורה ב" },
      { kind: "paragraph", text: "פסקה שנייה" },
    ]);
  });

  it("makes a run of hyphen lines a list, without the hyphens", () => {
    expect(answerBlocks("נציג לפי סטטוס:\n- חדש: 2\n- נפתר: 1\n\nסוף.")).toEqual([
      { kind: "paragraph", text: "נציג לפי סטטוס:" },
      { kind: "list", items: ["חדש: 2", "נפתר: 1"] },
      { kind: "paragraph", text: "סוף." },
    ]);
  });

  it("returns nothing for nothing", () => {
    expect(answerBlocks("")).toEqual([]);
    expect(answerBlocks("\n\n")).toEqual([]);
  });

  it("renders nothing at all for an empty answer", () => {
    const { container } = render(<AnswerText text="" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows a paragraph as the text it was sent", () => {
    render(<AnswerText text="Redis הוא מאגר בזיכרון." />);
    expect(screen.getByText("Redis הוא מאגר בזיכרון.").tagName).toBe("P");
  });

  it("sets the line that presents a table as a lead", () => {
    const { container } = render(<AnswerText text="נמצאו 3 טיקטים:" lead />);
    expect(container.firstElementChild).toHaveClass("answer-text--lead");
  });

  it("shows a count in a list as a label and a number", () => {
    const { container } = render(<AnswerText text={"- חדש: 2\n- נפתר: 1"} />);
    const tallies = container.querySelectorAll("li.answer-text__tally");
    expect(tallies).toHaveLength(2);
    expect(tallies[0]?.querySelector(".answer-text__label")).toHaveTextContent("חדש");
    expect(tallies[0]?.querySelector(".answer-text__count")).toHaveTextContent("2");
  });

  it("shows any other list line as it is", () => {
    render(<AnswerText text={"- Pod: היחידה הקטנה ביותר"} />);
    expect(screen.getByText("Pod: היחידה הקטנה ביותר").tagName).toBe("LI");
  });
});

describe("the figures of a computed answer", () => {
  it("sets apart a count, a percentage and a number in brackets", () => {
    expect(figuresIn("נמצאו 23 פעילויות")).toEqual(["23"]);
    expect(figuresIn("ירידה של 30% בזמן")).toEqual(["30%"]);
    expect(figuresIn("חדש (21), נפתר (1).")).toEqual(["21", "1"]);
    expect(figuresIn("ממוצע של 3.5 ימים")).toEqual(["3.5"]);
    expect(figuresIn("סך הכול 1,234")).toEqual(["1,234"]);
  });

  it("reaches a number written against a Hebrew prefix", () => {
    expect(figuresIn("14 שעות ו-30 דקות")).toEqual(["14", "30"]);
  });

  it("keeps the minus of a negative figure with it, and writes the figure left to right", () => {
    // A state the profile has no word for is shown as its number: "מצב -5". In a right-to-left
    // sentence a bare minus is a neutral and lands after the digits ("5-").
    expect(figuresIn("ומצב -5 (4).")).toEqual(["-5", "4"]);
    const { container } = render(<p>{withFigures("ומצב -5 (4).")}</p>);
    const [first, second] = [...container.querySelectorAll(".answer-text__figure")];
    expect(first).toHaveAttribute("dir", "ltr");
    expect(second).not.toHaveAttribute("dir");
  });

  it("does not take a hyphen for a minus", () => {
    expect(figuresIn("ב-5 בדצמבר")).toEqual(["5"]);
    expect(figuresIn("10-12 ימים")).toEqual([]);
    expect(figuresIn("תקלות - 5")).toEqual(["5"]);
  });

  it("leaves a record number alone, whatever digits it holds", () => {
    expect(figuresIn("הפעילות CHG0030129 הושלמה")).toEqual([]);
    expect(figuresIn("RITM0010080 ו-INC0010135")).toEqual([]);
  });

  it("leaves a date and a time alone", () => {
    expect(figuresIn("בין 1.11.2026 ל-28.10.2026")).toEqual([]);
    expect(figuresIn("בשעה 11:00")).toEqual([]);
    expect(figuresIn("מ-2026-10-12")).toEqual([]);
  });

  it("changes nothing about the words", () => {
    const text = "נמצאו 23 פעילויות של צוות Software בשבוע האחרון.";
    const { container } = render(<p>{withFigures(text)}</p>);
    expect(container.textContent).toBe(text);
  });

  it("marks figures only when asked to", () => {
    const { container, rerender } = render(<AnswerText text="נמצאו 2 טיקטים." />);
    expect(container.querySelector(".answer-text__figure")).toBeNull();

    rerender(<AnswerText text="נמצאו 2 טיקטים." figures />);
    expect(container.querySelector(".answer-text__figure")).toHaveTextContent("2");
  });
});
