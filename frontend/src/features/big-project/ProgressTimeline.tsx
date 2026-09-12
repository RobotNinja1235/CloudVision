import { useState } from "react";

import { formatDateTime } from "@/features/changes/formatting";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { EvidenceMessage, TimelineEvent } from "@/types/bigProject";

/**
 * The WhatsApp progress timeline - `ציר התקדמות`.
 *
 * An ordered list, semantically as well as visually: this is a chronology, and
 * a screen reader should hear it as one rather than as a pile of cards.
 *
 * Every card says where it came from. A `change_backed` card names the
 * ServiceNow Change it is evidence *for* and links to it; a `whatsapp_only`
 * card says plainly that no Change is correlated. That distinction is the
 * no-double-count contract made visible: two sources describing one migration
 * is one migration, and the card has to show which one it is.
 *
 * The digest is labelled as an excerpt rather than a summary, because that is
 * what it is - every character was written by somebody in the conversation.
 * Nothing on this page is model-generated.
 *
 * Every timestamp here is rendered in the **application** timezone
 * (`formatDateTime`, shared with the Change/incident/request dashboards),
 * never the browser's - a discussion timestamped near midnight Israel time
 * must show the same date to every reader, wherever their workstation clock
 * is set.
 */

function EvidenceRow({ message, timeZone }: { message: EvidenceMessage; timeZone: string }) {
  return (
    <li className="bp-evidence__item">
      <span className="bp-evidence__time">{formatDateTime(message.timestamp, timeZone)}</span>
      <span className="bp-evidence__text">{message.text}</span>
      {message.is_low_value ? (
        // Said rather than hidden. It is real evidence and it is not a
        // milestone; a reader comparing the card to the export should be able
        // to see why it did not become one.
        <span className="bp-evidence__tag">הודעת תפעול שגרתית</span>
      ) : null}
    </li>
  );
}

function TimelineCard({
  event,
  serviceNowBaseUrl,
  timeZone,
}: {
  event: TimelineEvent;
  serviceNowBaseUrl: string | null;
  timeZone: string;
}) {
  const [open, setOpen] = useState(false);
  const changeUrl = event.related_change
    ? buildServiceNowRecordUrl(serviceNowBaseUrl, event.related_change.sys_id)
    : null;

  return (
    <li className="bp-event">
      <header className="bp-event__header">
        <time className="bp-event__time" dateTime={event.occurred_at ?? undefined}>
          {formatDateTime(event.occurred_at, timeZone)}
        </time>
        <span className="bp-event__badge">WhatsApp</span>
        {event.related_change ? (
          <span className="bp-event__badge bp-event__badge--change">ServiceNow</span>
        ) : null}
      </header>

      <h3 className="bp-event__title">{event.title}</h3>
      <p className="bp-event__digest">{event.digest}</p>

      <p className="bp-event__meta">
        <span>{`${event.message_count} הודעות מקור`}</span>
        {/* Never "summary". The distinction is the whole point: this text was
            written by people in the conversation, not generated. */}
        <span className="bp-event__kindnote">ציטוט מהמקור</span>
      </p>

      {event.related_change ? (
        <p className="bp-event__related">
          {"פעילות קשורה: "}
          {changeUrl ? (
            <a href={changeUrl} target="_blank" rel="noopener noreferrer">
              {event.related_change.number ?? event.related_change.sys_id}
            </a>
          ) : (
            <span>{event.related_change.number ?? event.related_change.sys_id}</span>
          )}
          {event.related_change.short_description ? (
            <span className="bp-event__related-title">
              {` — ${event.related_change.short_description}`}
            </span>
          ) : null}
        </p>
      ) : (
        <p className="bp-event__related bp-event__related--none">
          לא אותרה פעילות ServiceNow מקושרת
        </p>
      )}

      <button
        type="button"
        className="bp-event__toggle"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        {open ? "הסתר את הודעות המקור" : `הצג את הודעות המקור (${event.evidence.length})`}
      </button>

      {open ? (
        <ul className="bp-evidence">
          {event.evidence.map((message) => (
            <EvidenceRow key={message.message_id} message={message} timeZone={timeZone} />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

export function ProgressTimeline({
  events,
  serviceNowBaseUrl,
  timeZone,
}: {
  events: TimelineEvent[];
  serviceNowBaseUrl: string | null;
  timeZone: string;
}) {
  return (
    <ol className="bp-timeline">
      {events.map((event) => (
        <TimelineCard
          key={event.event_id}
          event={event}
          serviceNowBaseUrl={serviceNowBaseUrl}
          timeZone={timeZone}
        />
      ))}
    </ol>
  );
}
