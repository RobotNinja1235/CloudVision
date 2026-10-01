import type { FieldValue } from "@/types/coordination";

import { splitFields, stateTone } from "./fieldLayout";
import { paletteFor } from "./teamPalette";
import { displayValue } from "./text";
import { EMPTY, TechName, Value } from "./Value";

/**
 * The form fields of a record: the facts in a grid, then the two long texts.
 *
 * Every field is labelled with the instance's own label. With "show field names"
 * on, the ServiceNow technical name stands beside it - the real `field.name` the
 * server read, never one written here.
 */

function FieldLabel({ field, showNames }: { field: FieldValue; showNames: boolean }) {
  return (
    <>
      <span dir="auto">{field.label}</span>
      {showNames ? <TechName name={field.name} /> : null}
    </>
  );
}

function FactValue({ field, timeZone }: { field: FieldValue; timeZone: string }) {
  const text = displayValue(field, timeZone);
  if (field.name === "u_state" && text) {
    const tone = stateTone(field.value === null ? null : Number(field.value));
    return <span className={`coord-state coord-state--${tone}`}>{text}</span>;
  }
  if (field.name === "assignment_group" && text) {
    // The team's colour is the board's: the same dot that tells its cards apart.
    return (
      <span className="coord-team">
        <span
          className="coord-team__dot"
          style={{ background: paletteFor(text).accent }}
          aria-hidden="true"
        />
        <Value text={text} />
      </span>
    );
  }
  const ltr = field.kind === "datetime" || field.name === "number";
  return <Value text={text} ltr={ltr} />;
}

export function RecordFields({
  fields,
  timeZone,
  showNames,
}: {
  fields: readonly FieldValue[];
  timeZone: string;
  showNames: boolean;
}) {
  const { facts, texts } = splitFields(fields);
  if (facts.length === 0 && texts.length === 0) return null;

  return (
    <section className="coord-fields" aria-label="פרטי הפעילות">
      {facts.length > 0 ? (
        <dl className="coord-facts">
          {facts.map((field) => (
            <div key={field.name} className="coord-fact" data-field={field.name}>
              <dt>
                <FieldLabel field={field} showNames={showNames} />
              </dt>
              <dd>
                <FactValue field={field} timeZone={timeZone} />
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {texts.map((field) => (
        <div key={field.name} className="coord-text-field" data-field={field.name}>
          <h3>
            <FieldLabel field={field} showNames={showNames} />
          </h3>
          <p dir="auto">{displayValue(field, timeZone) ?? EMPTY}</p>
        </div>
      ))}
    </section>
  );
}
