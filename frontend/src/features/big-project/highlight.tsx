import { Fragment } from "react";

import { segmentsOf } from "./segments";

/**
 * The project's own phrase, picked out of the text that carries it.
 *
 * Every message and every activity on this page is here *because* a configured
 * term appears in it, and the API says which (`matched_terms`). Marking that
 * phrase where it occurs is what makes the reason visible in place - a reader
 * scanning a column of messages sees at once what each one says about the
 * project, instead of reading each to find it.
 *
 * It is a `<mark>`, which is what the element is for: text highlighted for its
 * relevance to something else. Nothing about the text changes - the same
 * characters, in the same order, with the matches wrapped - so copying it,
 * searching the page for it or reading it aloud gives the source's own words.
 */
export function HighlightedText({ text, terms }: { text: string; terms: readonly string[] }) {
  const segments = segmentsOf(text, terms);
  if (segments.length === 1 && !segments[0]?.match) return <>{text}</>;
  return (
    <>
      {segments.map((segment, index) => (
        <Fragment key={index}>
          {segment.match ? <mark className="bp-mark">{segment.text}</mark> : segment.text}
        </Fragment>
      ))}
    </>
  );
}
