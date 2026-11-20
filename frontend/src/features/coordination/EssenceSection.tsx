import { useId } from "react";

import type { RecordNature, RecordSimilar } from "@/types/coordination";

import { NatureValue } from "./AiMark";
import { LayersIcon } from "./recordIcons";
import { SimilarActivities } from "./SimilarActivities";
import { TechName } from "./Value";

/**
 * "מהות הפעילות": what the activity is in essence, as a section of its own.
 *
 * The same shape as the problem dialog's "מהות התקלה": a heading, the nature (a model's reading,
 * marked as such) and "were there similar activities in the last two months?" side by side, and
 * under them the similar activities themselves when there were some. It stands above the rule of
 * "נוהל מתח", where the similar activities used to stand alone. Both fields are CloudVision's own,
 * so with "show field names" on they carry the violet name that says they are not on the
 * ServiceNow form.
 */

const NOT_COMPARABLE: Record<NonNullable<RecordSimilar["reason"]>, string> = {
  no_service: "לפעילות אין שירות להשוואה",
  no_planned_start: "לפעילות אין מועד התחלה מתוכנן",
};

function SimilarValue({ similar }: { similar: RecordSimilar }) {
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
  return (
    <span
      className={`coord-similar-value coord-similar-value--${similar.state === "found" ? "yes" : "no"}`}
    >
      <span className="coord-similar-value__answer">
        {similar.state === "found" ? "כן" : "לא"}
        {similar.state === "found" ? (
          <span className="coord-similar-value__count">{similar.total}</span>
        ) : null}
      </span>
    </span>
  );
}

export function EssenceSection({
  nature,
  similar,
  timeZone,
  showNames,
  serviceNowBaseUrl,
  onOpen,
}: {
  nature: RecordNature;
  similar: RecordSimilar;
  timeZone: string;
  showNames: boolean;
  serviceNowBaseUrl: string | null;
  /** Open a similar activity's own record. */
  onOpen: (sysId: string) => void;
}) {
  const headingId = useId();
  return (
    <section className="coord-essence" aria-labelledby={headingId}>
      <h3 className="coord-essence__heading" id={headingId}>
        <span className="coord-essence__icon">
          <LayersIcon />
        </span>
        מהות הפעילות
      </h3>
      <dl className="coord-essence__fields">
        <div className="coord-essence__field" data-field="nature">
          <dt>
            <span>מהות הפעילות</span>
            {showNames ? <TechName name="change_type" own /> : null}
          </dt>
          <dd>
            <NatureValue nature={nature} timeZone={timeZone} />
          </dd>
        </div>
        <div className="coord-essence__field" data-field="similar">
          <dt>
            <span>האם היו פעילויות דומות בחודשיים האחרונים?</span>
            {showNames ? <TechName name="similar_activities" own /> : null}
          </dt>
          <dd>
            <SimilarValue similar={similar} />
          </dd>
        </div>
      </dl>
      <SimilarActivities
        similar={similar}
        timeZone={timeZone}
        serviceNowBaseUrl={serviceNowBaseUrl}
        onOpen={onOpen}
        className="coord-essence__similar"
      />
    </section>
  );
}
