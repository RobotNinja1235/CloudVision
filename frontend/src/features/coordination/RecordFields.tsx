import type { ReactNode } from "react";

import type { FieldValue, RecordNature, RecordSimilar } from "@/types/coordination";

import { NatureValue } from "./AiMark";
import { fieldMap, stateTone } from "./fieldLayout";
import {
  HistoryIcon,
  ServiceIcon,
  SparkleIcon,
  StatusIcon,
  TeamIcon,
  TypeIcon,
} from "./recordIcons";
import { ScheduleRibbon } from "./ScheduleRibbon";
import { usePaletteFor } from "./teamPaletteContext";
import { displayValue } from "./text";
import { EMPTY, TechName, Value } from "./Value";

/**
 * The record's own fields, arranged by what each one is.
 *
 * - **The hero**: the number, the short description (large) and the description
 *   (large, and comfortable to read - it is the thing the meeting reads).
 * - **The schedule**: the start, the planned duration and the end drawn as one
 *   interval (`ScheduleRibbon`).
 * - **The facts**: who (team), what service, where it stands (status), what kind of
 *   activity (type), what it is in essence (the nature - with the mark that a model
 *   decided it) and whether there were similar activities lately.
 *
 * Every field keeps the instance's own label; with "show field names" on, the real
 * ServiceNow technical name stands beside it. The two fields CloudVision makes itself
 * are marked as its own so they are never taken for something on the ServiceNow form.
 */

function Caption({
  field,
  fallback,
  showNames,
}: {
  field: FieldValue | undefined;
  fallback: string;
  showNames: boolean;
}) {
  return (
    <>
      <span dir="auto">{field?.label ?? fallback}</span>
      {showNames ? <TechName name={field?.name ?? fallback} /> : null}
    </>
  );
}

function Fact({
  name,
  icon,
  label,
  children,
}: {
  name: string;
  icon: ReactNode;
  label: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="coord-fact" data-field={name}>
      <span className="coord-fact__icon">{icon}</span>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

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

export function RecordFields({
  fields,
  nature,
  similar,
  stateSince,
  timeZone,
  showNames,
}: {
  fields: readonly FieldValue[];
  nature: RecordNature;
  similar: RecordSimilar;
  /** When the activity entered its status, ISO; null when it was never observed. */
  stateSince: string | null;
  timeZone: string;
  showNames: boolean;
}) {
  const paletteFor = usePaletteFor();
  const by = fieldMap(fields);
  const number = by.get("number");
  const title = by.get("short_description");
  const description = by.get("description");
  const team = by.get("assignment_group");
  const service = by.get("business_service");
  const state = by.get("u_state");
  const type = by.get("u_type");
  const teamText = team ? displayValue(team, timeZone) : null;
  const stateText = state ? displayValue(state, timeZone) : null;

  return (
    <>
      <section className="coord-hero" aria-label="פרטי הפעילות">
        {number || title ? (
          <div className="coord-hero__head">
            {number ? (
              <div className="coord-hero__number" data-field="number">
                <span className="coord-hero__caption">
                  <Caption field={number} fallback="Number" showNames={showNames} />
                </span>
                <span className="coord-number" dir="ltr">
                  {displayValue(number, timeZone) ?? EMPTY}
                </span>
              </div>
            ) : null}
            {title ? (
              <div className="coord-hero__title-block" data-field="short_description">
                <span className="coord-hero__caption">
                  <Caption field={title} fallback="Short description" showNames={showNames} />
                </span>
                <p className="coord-hero__title" dir="auto">
                  {displayValue(title, timeZone) ?? EMPTY}
                </p>
              </div>
            ) : null}
          </div>
        ) : null}
        {description ? (
          <div className="coord-hero__body" data-field="description">
            <span className="coord-hero__caption">
              <Caption field={description} fallback="Description" showNames={showNames} />
            </span>
            <p className="coord-hero__text" dir="auto">
              {displayValue(description, timeZone) ?? EMPTY}
            </p>
          </div>
        ) : null}
      </section>

      <ScheduleRibbon
        start={by.get("start_date") ?? null}
        duration={by.get("u_duration") ?? null}
        end={by.get("end_date") ?? null}
        timeZone={timeZone}
        showNames={showNames}
        state={state?.value == null || state.value === "" ? null : Number(state.value)}
        stateSince={stateSince}
      />

      <dl className="coord-facts">
        {team ? (
          <Fact
            name="assignment_group"
            icon={<TeamIcon />}
            label={<Caption field={team} fallback="Assignment group" showNames={showNames} />}
          >
            {teamText ? (
              <span className="coord-team">
                <span
                  className="coord-team__dot"
                  style={{ background: paletteFor(teamText).accent }}
                  aria-hidden="true"
                />
                <Value text={teamText} />
              </span>
            ) : (
              <Value text={null} />
            )}
          </Fact>
        ) : null}
        {service ? (
          <Fact
            name="business_service"
            icon={<ServiceIcon />}
            label={<Caption field={service} fallback="Service" showNames={showNames} />}
          >
            <Value text={displayValue(service, timeZone)} />
          </Fact>
        ) : null}
        {state ? (
          <Fact
            name="u_state"
            icon={<StatusIcon />}
            label={<Caption field={state} fallback="u_state" showNames={showNames} />}
          >
            {stateText ? (
              <span
                className={`coord-state coord-state--${stateTone(state.value === null ? null : Number(state.value))} coord-state--large`}
              >
                {stateText}
              </span>
            ) : (
              <Value text={null} />
            )}
          </Fact>
        ) : null}
        {type ? (
          <Fact
            name="u_type"
            icon={<TypeIcon />}
            label={<Caption field={type} fallback="u_type" showNames={showNames} />}
          >
            <Value text={displayValue(type, timeZone)} />
          </Fact>
        ) : null}
        <Fact
          name="nature"
          icon={<SparkleIcon />}
          label={
            <>
              <span>מהות הפעילות</span>
              {showNames ? <TechName name="change_type" own /> : null}
            </>
          }
        >
          <NatureValue nature={nature} timeZone={timeZone} />
        </Fact>
        <Fact
          name="similar"
          icon={<HistoryIcon />}
          label={
            <>
              <span>האם היו פעילויות דומות לאחרונה?</span>
              {showNames ? <TechName name="similar_activities" own /> : null}
            </>
          }
        >
          <SimilarValue similar={similar} />
        </Fact>
      </dl>
    </>
  );
}
