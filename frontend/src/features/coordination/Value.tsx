/** What is shown for a field the source holds nothing in. */
export const EMPTY = "לא הוזן";

/**
 * One source value as text. Never inserted as HTML: the server has already reduced
 * any markup to plain text, and nothing here would give it back.
 */
export function Value({ text, ltr = false }: { text: string | null; ltr?: boolean }) {
  if (text === null || text === "")
    return <span className="coord-value coord-value--empty">{EMPTY}</span>;
  return (
    <span className="coord-value" dir={ltr ? "ltr" : "auto"}>
      {text}
    </span>
  );
}

/** A ServiceNow technical name, shown beside a label when the reader asked for it. */
export function TechName({ name }: { name: string }) {
  return (
    <code className="coord-tech" dir="ltr">
      {name}
    </code>
  );
}
