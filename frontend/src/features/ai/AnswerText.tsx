import { answerBlocks, TALLY } from "./answerBlocks";
import { withFigures } from "./figures";

/**
 * The words of an answer, laid out as a reader expects: paragraphs, and "- " lines as a list.
 * How the text is split is in `answerBlocks`; what is set apart inside a sentence is in `figures`.
 */

function ListItem({ text, figures }: { text: string; figures: boolean }) {
  const tally = TALLY.exec(text);
  if (!tally) return <li>{figures ? withFigures(text) : text}</li>;
  return (
    <li className="answer-text__tally">
      <span className="answer-text__label">{tally[1]}</span>
      <span className="answer-text__count">{tally[2]}</span>
    </li>
  );
}

/**
 * `lead` is the line that presents a table: the first thing read, so it is set as a heading.
 * `figures` marks the numbers in the text - for an answer the database computed, where a number is
 * the answer; not for prose about a technology, where a port or a version is only a detail.
 */
export function AnswerText({
  text,
  lead = false,
  figures = false,
}: {
  text: string;
  lead?: boolean;
  figures?: boolean;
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
              <ListItem key={position} text={item} figures={figures} />
            ))}
          </ul>
        ),
      )}
    </div>
  );
}
