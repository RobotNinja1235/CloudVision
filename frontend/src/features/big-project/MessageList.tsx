import { useId, useState } from "react";

import { formatDateTime } from "@/features/changes/formatting";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { ProjectMessage } from "@/types/bigProject";

import { HighlightedText } from "./highlight";

/**
 * The WhatsApp messages that name the project - `הודעות מ-WhatsApp על הפרויקט
 * הגדול`.
 *
 * An ordered list, semantically as well as visually: this is a chronology, and
 * a screen reader should hear it as one rather than as a pile of cards.
 *
 * **One message, its own words.** This replaced a timeline of synthesised
 * progress cards, each carrying a generated excerpt and a drawer holding its
 * whole Phase 09 conversation group. That put a summary of a mostly-unrelated
 * conversation where the thing somebody actually wrote should have been, and it
 * made the group - a burst of messages separated by silence - look like an
 * editorial unit. Nothing here is summarised, excerpted or model-generated.
 *
 * **Routine messages are shown and labelled, never hidden.** A start notice or
 * the daily roll-call is a real thing somebody said about the project. Marking
 * it as routine tells the reader how much weight to give it; removing it would
 * make this a curated selection rather than a source record, and the previous
 * behaviour could drop a day's only mention of the project entirely.
 *
 * **An ambiguous correlation is stated, not swallowed.** When Phase 09 holds
 * more than one positive Change reference for a message, no Change is named -
 * and the card says how many there were, because "we will not guess between
 * two" and "there is no correlation" look identical otherwise.
 *
 * **The message is the largest thing on its card.** It is what somebody wrote
 * and what the reader came for, so it carries the card's weight: set larger than
 * the sender and the time around it, which are labels for it. The phrase that put
 * it on this page - the `matched_terms` the API reports - is marked where it
 * occurs, so the reason for the message being here is visible in the message.
 *
 * Long messages collapse to a few lines with an accessible expander rather than
 * being truncated server-side: the full text is always present in the DOM for
 * search and for a screen reader, and expansion is a display concern.
 *
 * Every timestamp here is rendered in the **application** timezone
 * (`formatDateTime`, shared with the Change/incident/request dashboards), never
 * the browser's - a message timestamped near midnight Israel time must show the
 * same date to every reader, wherever their workstation clock is set.
 */

/** Above this many characters a message gets an expander rather than filling the column. */
const LONG_MESSAGE_CHARS = 320;

function MessageCard({
  message,
  serviceNowBaseUrl,
  timeZone,
}: {
  message: ProjectMessage;
  serviceNowBaseUrl: string | null;
  timeZone: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const bodyId = useId();
  const isLong = message.text.length > LONG_MESSAGE_CHARS;
  const changeUrl = message.related_change
    ? buildServiceNowRecordUrl(serviceNowBaseUrl, message.related_change.sys_id)
    : null;

  return (
    <li className="bp-message">
      <header className="bp-message__header">
        <time className="bp-message__time" dateTime={message.occurred_at ?? undefined}>
          {formatDateTime(message.occurred_at, timeZone)}
        </time>
        {message.sender ? <span className="bp-message__sender">{message.sender}</span> : null}
        {message.is_routine ? <span className="bp-message__tag">הודעת תפעול שגרתית</span> : null}
      </header>

      {/* `pre-wrap` in CSS, so the source's own line breaks survive: a NOC
          roll-call is a list, and reflowing it into a paragraph changes what it
          says. The full text is always here - `isLong` only clamps its height. */}
      <p
        id={bodyId}
        className={
          isLong && !expanded ? "bp-message__text bp-message__text--clamped" : "bp-message__text"
        }
      >
        <HighlightedText text={message.text} terms={message.matched_terms} />
      </p>

      {isLong ? (
        <button
          type="button"
          className="bp-message__expand"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => setExpanded((current) => !current)}
        >
          {expanded ? "הצג פחות" : "הצג את ההודעה המלאה"}
        </button>
      ) : null}

      {message.related_change ? (
        <p className="bp-message__related">
          {"פעילות קשורה: "}
          {changeUrl ? (
            <a href={changeUrl} target="_blank" rel="noopener noreferrer">
              {message.related_change.number ?? message.related_change.sys_id}
            </a>
          ) : (
            <span>{message.related_change.number ?? message.related_change.sys_id}</span>
          )}
          {message.related_change.short_description ? (
            <span className="bp-message__related-title">
              {` — ${message.related_change.short_description}`}
            </span>
          ) : null}
        </p>
      ) : message.correlation_count > 1 ? (
        // The ambiguity, reported. Phase 09 found several positive references
        // and declined to choose; saying so is more useful than the silence
        // that looks exactly like having found none.
        <p className="bp-message__related bp-message__related--ambiguous">
          {`שויכו ${message.correlation_count} פעילויות אפשריות — לא נבחרה אחת`}
        </p>
      ) : (
        <p className="bp-message__related bp-message__related--none">
          לא אותרה פעילות ServiceNow מקושרת
        </p>
      )}
    </li>
  );
}

export function MessageList({
  messages,
  serviceNowBaseUrl,
  timeZone,
}: {
  messages: ProjectMessage[];
  serviceNowBaseUrl: string | null;
  timeZone: string;
}) {
  return (
    <ol className="bp-messages">
      {messages.map((message) => (
        <MessageCard
          key={message.message_id}
          message={message}
          serviceNowBaseUrl={serviceNowBaseUrl}
          timeZone={timeZone}
        />
      ))}
    </ol>
  );
}
