/** What is shown for a field the source holds nothing in. */
export const EMPTY = "לא הוזן";

/**
 * One source value as text. Never inserted as HTML: the server has already reduced
 * any markup to plain text, and nothing here would give it back.
 */
export function Value({
  text,
  ltr = false,
  tone,
}: {
  text: string | null;
  ltr?: boolean;
  /** `ok`: the value says all is well, and is drawn in the product's green. */
  tone?: "ok";
}) {
  if (text === null || text === "")
    return <span className="coord-value coord-value--empty">{EMPTY}</span>;
  return (
    <span
      className={tone ? `coord-value coord-value--${tone}` : "coord-value"}
      dir={ltr ? "ltr" : "auto"}
    >
      {text}
    </span>
  );
}

/**
 * A technical name, beside a label when the reader asked for it. A ServiceNow field
 * is shown in blue; a field CloudVision makes itself - the nature, the check for
 * similar activities - is shown in violet and says so, so it is never mistaken for
 * something a ServiceNow administrator could find on the form.
 */
export function TechName({ name, own = false }: { name: string; own?: boolean }) {
  return (
    <code
      className={`coord-tech${own ? " coord-tech--own" : ""}`}
      dir="ltr"
      title={own ? "שדה של CloudVision, לא של ServiceNow" : undefined}
    >
      {name}
    </code>
  );
}
