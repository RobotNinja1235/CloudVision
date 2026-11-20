import { useId } from "react";

import { bidiDir } from "@/components/bidi";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { RecordSimilar } from "@/types/coordination";

import { stateTone } from "./fieldLayout";
import { fullDateTime } from "./calendar";
import { HistoryIcon } from "./recordIcons";

/**
 * The similar activities the check found, in the record itself.
 *
 * Shown only when there were some. Each row says what a meeting needs to recognise a
 * precedent at a glance - its number (a link to ServiceNow), its name, the team, when
 * it was planned and where it ended up - and the row opens that activity's own record in
 * this window, so the meeting can step from one to the other. The whole row is the target
 * and lights up under the pointer, so it is clear that it can be pressed; the number keeps
 * its own link, and the name stays the one thing the keyboard stops on.
 */

const when = (iso: string | null, timeZone: string) =>
  iso ? fullDateTime(Date.parse(iso), timeZone) : "—";

export function SimilarActivities({
  similar,
  timeZone,
  serviceNowBaseUrl,
  onOpen,
  className = "",
}: {
  similar: RecordSimilar;
  timeZone: string;
  serviceNowBaseUrl: string | null;
  onOpen: (sysId: string) => void;
  /** Added to the section's own classes: where it stands inside another section. */
  className?: string;
}) {
  const titleId = useId();
  if (similar.state !== "found") return null;
  const more = similar.total - similar.items.length;

  return (
    <section
      className={`coord-related coord-related--full coord-similar${className ? ` ${className}` : ""}`}
      aria-labelledby={titleId}
    >
      <h3 className="coord-similar__head" id={titleId}>
        <HistoryIcon className="coord-similar__icon" />
        <span className="coord-related__label">פעילויות דומות בחודשיים האחרונים</span>
        <span className="coord-related__count">
          {similar.total === 1
            ? "פעילות 1 נמצאה באותו שירות ובאותה מהות"
            : `${similar.total} פעילויות באותו שירות ובאותה מהות`}
        </span>
      </h3>
      <ul className="coord-similar__list">
        {similar.items.map((item) => {
          const link = buildServiceNowRecordUrl(serviceNowBaseUrl, item.sys_id);
          return (
            <li
              key={item.sys_id}
              className="coord-similar__row coord-similar__row--open"
              onClick={(event) => {
                // The number is a link into ServiceNow and the name is its own button.
                if (!(event.target as HTMLElement).closest("a, button")) onOpen(item.sys_id);
              }}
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
              <button
                type="button"
                className="coord-similar__title"
                dir={bidiDir(item.title ?? item.number)}
                onClick={() => onOpen(item.sys_id)}
              >
                {item.title ?? item.number ?? "פעילות"}
              </button>
              <span className="coord-similar__when" dir="ltr">
                {when(item.planned_start, timeZone)}
              </span>
              {item.state_label ? (
                <span className={`coord-state coord-state--${stateTone(item.u_state)}`}>
                  {item.state_label}
                </span>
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
