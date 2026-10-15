import { useId } from "react";

import { colourForType } from "@/features/changes/palette";
import type { RecordNature } from "@/types/coordination";

import { SparkleIcon } from "./recordIcons";
import { formatInstant } from "./text";

/**
 * An activity's nature, and the mark that says a model decided it.
 *
 * The nature (מהות הפעילות) is not a ServiceNow field: CloudVision's classifier
 * reads the activity and chooses one of seven categories. So the value never stands
 * alone - beside it is a small sparkle badge, "AI", that shimmers gently and opens a
 * card on hover or focus saying what it is: made by a model, how sure it was, when,
 * and that ServiceNow does not hold it.
 *
 * The badge is always there, whatever the source: the owner asked for the mark to stand beside the
 * nature every time, and never for the words "ברירת מחדל". What the card says on hover still
 * depends on what is known - how sure the model was and when, if it has decided; that the record
 * has not been read yet, if it has not.
 */

const DEFAULT_NOTE =
  "טרם סווגה על ידי המודל, ולכן מוצגת ברירת המחדל של כל פעילות חדשה. המהות אינה שדה ב-ServiceNow.";
const UNKNOWN_NOTE = "המהות שמורה ב-CloudVision, אך אין סיווג עדכני של המודל שמאשר אותה.";

function AiBadge({ nature, timeZone }: { nature: RecordNature; timeZone: string }) {
  const tipId = useId();
  const decided = formatInstant(nature.classified_at, timeZone);
  const settled = nature.source === "ai";
  const sure = nature.confidence === null ? null : `${Math.round(nature.confidence * 100)}%`;
  return (
    <span className="coord-ai" tabIndex={0} aria-describedby={tipId} data-source="ai">
      <SparkleIcon className="coord-ai__spark" />
      <span className="coord-ai__text">AI</span>
      <span id={tipId} role="tooltip" className="coord-ai__tip">
        <strong>נקבעה אוטומטית באמצעות מודל AI</strong>
        <span>המהות אינה שדה ב-ServiceNow ואינה מוזנת ידנית.</span>
        {settled ? null : <span>{nature.source === "default" ? DEFAULT_NOTE : UNKNOWN_NOTE}</span>}
        {sure ? <span>{`רמת ביטחון: ${sure}`}</span> : null}
        {decided ? (
          <span>
            {"סווגה ב-"}
            <bdi dir="ltr">{decided}</bdi>
          </span>
        ) : null}
        {nature.model ? (
          <span>
            {"מודל: "}
            <bdi dir="ltr">{nature.model}</bdi>
          </span>
        ) : null}
      </span>
    </span>
  );
}

export function NatureValue({ nature, timeZone }: { nature: RecordNature; timeZone: string }) {
  return (
    <span className="coord-nature" data-source={nature.source}>
      <span
        className="coord-nature__swatch"
        style={{ backgroundColor: colourForType(nature.value) }}
        aria-hidden="true"
      />
      <span className="coord-nature__value">{nature.value}</span>
      <AiBadge nature={nature} timeZone={timeZone} />
    </span>
  );
}

/** The same mark for a heading whose figures are the model's, with no single activity. */
export function AiMark() {
  const tipId = useId();
  return (
    <span className="coord-ai" tabIndex={0} aria-describedby={tipId} data-source="ai">
      <SparkleIcon className="coord-ai__spark" />
      <span className="coord-ai__text">AI</span>
      <span id={tipId} role="tooltip" className="coord-ai__tip">
        <strong>נקבעה אוטומטית באמצעות מודל AI</strong>
        <span>המהות אינה שדה ב-ServiceNow ואינה מוזנת ידנית.</span>
      </span>
    </span>
  );
}
