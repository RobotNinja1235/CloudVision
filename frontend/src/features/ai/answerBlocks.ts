/**
 * How the text of an answer is split into the pieces it is laid out in.
 *
 * An answer arrives as plain text. A blank line separates paragraphs, and a run of "- " lines is a
 * list - a status breakdown, the parts of a component - which reads better with a marker and a
 * hanging indent than as lines that begin with a hyphen. Nothing is added and nothing is reworded:
 * what is shown is the text that was sent, split where the text had already split itself.
 */

export type AnswerBlock = { kind: "paragraph"; text: string } | { kind: "list"; items: string[] };

const BULLET = /^\s*[-•]\s+(.*)$/;

/** A list line that is a count - "חדש: 2" - which is shown as a label and a number. */
export const TALLY = /^(.+?):\s*(\d[\d,.]*)\s*$/;

export function answerBlocks(text: string): AnswerBlock[] {
  const blocks: AnswerBlock[] = [];
  let paragraph: string[] = [];
  let items: string[] = [];

  const closeParagraph = () => {
    if (paragraph.length > 0) blocks.push({ kind: "paragraph", text: paragraph.join("\n") });
    paragraph = [];
  };
  const closeList = () => {
    if (items.length > 0) blocks.push({ kind: "list", items });
    items = [];
  };

  for (const line of text.split("\n")) {
    const bullet = BULLET.exec(line);
    if (bullet) {
      closeParagraph();
      items.push(bullet[1] ?? "");
    } else if (line.trim() === "") {
      closeParagraph();
      closeList();
    } else {
      closeList();
      paragraph.push(line);
    }
  }
  closeParagraph();
  closeList();
  return blocks;
}
