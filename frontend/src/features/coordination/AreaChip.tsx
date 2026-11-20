import { bidiDir } from "@/components/bidi";

/**
 * The activity's area (`u_merhav`), a chip in the record's header, beside the position ("3 / 12").
 *
 * One value is the expected one and is quiet: "נוק האוט הממשלתי" is a grey chip in a grey frame. Any
 * other value is the thing to notice, and is written in red in a red frame. An activity with no area
 * in ServiceNow (empty) is in the expected one, so it shows the same grey chip.
 */

/** The area that is the expected one. */
const GOVERNMENT_NOC_OUT = "נוק האוט הממשלתי";

const squash = (text: string): string => text.replace(/\s+/g, " ").trim();

function isGovernmentNocOut(text: string): boolean {
  return squash(text) === GOVERNMENT_NOC_OUT;
}

export function AreaChip({
  text,
  formLoaded = true,
}: {
  text: string | null;
  /** The area is read from the form: an empty one is the default area only once the form is there. */
  formLoaded?: boolean;
}) {
  const written = text === null ? "" : squash(text);
  const shown = written === "" && formLoaded ? GOVERNMENT_NOC_OUT : written;
  if (shown === "") return null;
  const tone = isGovernmentNocOut(shown) ? "government" : "other";
  return (
    <span
      className={`coord-area coord-area--${tone}`}
      data-area={tone}
      title="מרחב"
      dir={bidiDir(shown)}
    >
      {/* What the chip is, for a screen reader: sighted readers have its place beside the position. */}
      <span className="visually-hidden">{"מרחב: "}</span>
      {shown}
    </span>
  );
}
