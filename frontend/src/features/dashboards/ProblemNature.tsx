import { useId } from "react";

import { bidiDir } from "@/components/bidi";
import { HistoryIcon } from "@/features/coordination/recordIcons";
import type { SimilarProblem, SimilarProblems, StageKey } from "@/types/dashboards";

import { formatStamp } from "./format";
import { StatusPill } from "./Pills";

/**
 * What a problem's nature says about it: the precedents, in the record itself.
 *
 * The question the coordination meeting asks of an activity, asked of a fault: has this kind of
 * thing happened to this service before - the **same service** and the **same nature** (the
 * model's reading of the title and description, never a ServiceNow field), in the two months before
 * this one began. The record says *yes, and how many*, *no*, or *cannot be told* and why; and, when
 * there were some, lists them - the newest first - so the reader can step from one to the other.
 *
 * "None" and "nothing to compare by" are different statements and are worded differently: a problem
 * with no service, or that no model has read yet, is not a problem with no precedent.
 */

const NOT_COMPARABLE: Record<NonNullable<SimilarProblems["reason"]>, string> = {
  no_service: "לתקלה אין שירות להשוואה",
  no_nature: "למהות התקלה טרם נקבע סיווג להשוואה",
  no_start: "לתקלה אין מועד התחלה להשוואה",
};

/** "כן · 3", "לא", or "לא ניתן לבדוק" with the reason: the answer to the question above. */
export function SimilarAnswer({ similar }: { similar: SimilarProblems }) {
  if (similar.state === "unknown") {
    return (
      <span className="coord-similar-value coord-similar-value--unknown">
        {"לא ניתן לבדוק"}
        <span className="coord-fact__note">
          {similar.reason ? NOT_COMPARABLE[similar.reason] : ""}
        </span>
      </span>
    );
  }
  const found = similar.state === "found";
  return (
    <span className={`coord-similar-value coord-similar-value--${found ? "yes" : "no"}`}>
      <span className="coord-similar-value__answer">
        {found ? "כן" : "לא"}
        {found ? <span className="coord-similar-value__count">{similar.total}</span> : null}
      </span>
    </span>
  );
}

/**
 * The precedents themselves. Drawn only when there were some, in the activity record's own look:
 * the number (a link into ServiceNow), the name, when it began and where it stands. A row opens that
 * problem's record - the whole row is the target, and it lights up under the pointer so it is clear
 * it can be pressed.
 */
export function SimilarProblemsList({
  similar,
  timezone,
  recordUrl,
  onOpen,
}: {
  similar: SimilarProblems;
  timezone: string;
  /** A problem's page in ServiceNow, or null when no instance is configured. */
  recordUrl: (sysId: string) => string | null;
  /** Opens a precedent's record. Absent: the names are plain text. */
  onOpen?: (item: SimilarProblem) => void;
}) {
  const titleId = useId();
  if (similar.state !== "found") return null;
  const more = similar.total - similar.items.length;
  return (
    <section className="coord-similar record-detail__similar" aria-labelledby={titleId}>
      <h4 className="coord-similar__head" id={titleId}>
        <HistoryIcon className="coord-similar__icon" />
        <span className="coord-related__label">תקלות דומות בחודשיים האחרונים</span>
        <span className="coord-related__count">
          {similar.total === 1
            ? "תקלה 1 נמצאה באותו שירות ובאותה מהות"
            : `${similar.total} תקלות באותו שירות ובאותה מהות`}
        </span>
      </h4>
      <ul className="coord-similar__list">
        {similar.items.map((item) => {
          const link = recordUrl(item.sys_id);
          const name = item.short_description ?? item.number ?? "תקלה";
          return (
            <li
              key={item.sys_id}
              className={`coord-similar__row${onOpen ? " coord-similar__row--open" : ""}`}
              onClick={
                onOpen
                  ? (event) => {
                      // The number is a link into ServiceNow and the name is its own button.
                      if (!(event.target as HTMLElement).closest("a, button")) onOpen(item);
                    }
                  : undefined
              }
            >
              <span className="coord-similar__number" dir="ltr">
                {link ? (
                  <a href={link} target="_blank" rel="noopener noreferrer">
                    {item.number ?? item.sys_id}
                  </a>
                ) : (
                  (item.number ?? item.sys_id)
                )}
              </span>
              {onOpen ? (
                <button
                  type="button"
                  className="coord-similar__title"
                  dir={bidiDir(name)}
                  onClick={() => onOpen(item)}
                >
                  {name}
                </button>
              ) : (
                <span className="coord-similar__title" dir={bidiDir(name)}>
                  {name}
                </span>
              )}
              <span className="coord-similar__when" dir="ltr">
                {formatStamp(item.started_at, timezone)}
              </span>
              {item.status_label ? (
                <StatusPill
                  statusKey={item.status_key as StageKey | null}
                  label={item.status_label}
                  value={item.status_label}
                />
              ) : (
                <span />
              )}
            </li>
          );
        })}
      </ul>
      {more > 0 ? (
        <p className="coord-similar__more">{`מוצגות ${similar.items.length} האחרונות מתוך ${similar.total}`}</p>
      ) : null}
    </section>
  );
}
