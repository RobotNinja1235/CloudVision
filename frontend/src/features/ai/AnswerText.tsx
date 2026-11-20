import type { StatusGroup } from "@/types/assistant";

import { answerBlocks, TALLY } from "./answerBlocks";
import { withFigures } from "./figures";
import { StatusChip } from "./StatusChip";

/**
 * The words of an answer, laid out as a reader expects: paragraphs, and "- " lines as a list.
 * How the text is split is in `answerBlocks`; what is set apart inside a sentence is in `figures`.
 */

/**
 * The statuses a breakdown under a table is drawn from. A "- חדש: 11" line whose label is one of
 * `groups` is a chip in the colour the dashboards give that status (and, with `onPick`, one that
 * opens the records that have it); any other count line - a team, a service - stays a plain tally.
 */
export interface Tally {
  table: string;
  groups: ReadonlyMap<string, StatusGroup>;
  onPick?: (group: StatusGroup) => void;
}

function ListItem({ text, figures, tally }: { text: string; figures: boolean; tally?: Tally }) {
  const counted = TALLY.exec(text);
  if (!counted) return <li>{figures ? withFigures(text) : text}</li>;
  const group = tally?.groups.get((counted[1] ?? "").trim());
  if (tally && group) {
    return (
      <li className="answer-text__tally answer-text__tally--chip">
        <StatusChip table={tally.table} group={group} onPick={tally.onPick} />
      </li>
    );
  }
  return (
    <li className="answer-text__tally">
      <span className="answer-text__label">{counted[1]}</span>
      <span className="answer-text__count">{counted[2]}</span>
    </li>
  );
}

/**
 * `lead` is the line that presents a table: the first thing read, so it is set as a heading.
 * `figures` marks the numbers in the text - for an answer the database computed, where a number is
 * the answer; not for prose about a technology, where a port or a version is only a detail.
 * `tally` turns the status counts under a table into chips.
 */
export function AnswerText({
  text,
  lead = false,
  figures = false,
  tally,
}: {
  text: string;
  lead?: boolean;
  figures?: boolean;
  tally?: Tally;
}) {
  const blocks = answerBlocks(text);
  if (blocks.length === 0) return null;
  return (
    <div className={lead ? "answer-text answer-text--lead" : "answer-text"}>
      {blocks.map((block, index) =>
        block.kind === "paragraph" ? (
          <p key={index}>{figures ? withFigures(block.text) : block.text}</p>
        ) : (
          <ul key={index}>
            {block.items.map((item, position) => (
              <ListItem key={position} text={item} figures={figures} tally={tally} />
            ))}
          </ul>
        ),
      )}
    </div>
  );
}
