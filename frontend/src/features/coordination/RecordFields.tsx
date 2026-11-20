import type { ReactNode } from "react";

import { bidiDir } from "@/components/bidi";
import type { FieldValue } from "@/types/coordination";

import { fieldMap, stateTone } from "./fieldLayout";
import { ImpactIcon, ServiceIcon, SitesIcon, StatusIcon, TeamIcon, TypeIcon } from "./recordIcons";
import { RecordNumber } from "@/features/statistics/panels";
import { ScheduleRibbon } from "./ScheduleRibbon";
import { usePaletteFor } from "./teamPaletteContext";
import { displayValue } from "./text";
import { EMPTY, TechName, Value } from "./Value";

/** The instance's label for the impact value that means there is none (999): drawn green. */
const NO_IMPACT = "אין השפעה";

/**
 * The record's own fields, arranged by what each one is.
 *
 * - **The hero**: the number, the short description (large) and the description
 *   (large, and comfortable to read - it is the thing the meeting reads). The note that
 *   there are no files is a small chip in the hero's left corner.
 * - **The schedule**: the start, the planned duration and the end drawn as one
 *   interval (`ScheduleRibbon`).
 * - **The facts**: who (team), what service, where it stands (status), what kind of
 *   activity (type), what is unique about its impact (`u_operational_impact_selectbox`) and
 *   which sites it affects (`u_affected_sites`) - the last two lists, each member after a
 *   comma and a space.
 *
 * The nature and "were there similar activities lately?" are not here: they are the section
 * "מהות הפעילות" (`EssenceSection`), above the rule of "נוהל מתח".
 *
 * Every field keeps the instance's own label; with "show field names" on, the real
 * ServiceNow technical name stands beside it.
 */

function Caption({
  field,
  fallback,
  fixed,
  showNames,
}: {
  field: FieldValue | undefined;
  fallback: string;
  /** The label the product gives the field, whatever the instance calls it. */
  fixed?: string;
  showNames: boolean;
}) {
  const text = fixed ?? field?.label ?? fallback;
  return (
    <>
      <span dir={bidiDir(text)}>{text}</span>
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

export function RecordFields({
  fields,
  stateSince,
  timeZone,
  showNames,
  recordUrl = null,
  filesNote = null,
}: {
  fields: readonly FieldValue[];
  /** When the activity entered its status, ISO; null when it was never observed. */
  stateSince: string | null;
  timeZone: string;
  showNames: boolean;
  /** The record in ServiceNow: the number links to it when there is one. */
  recordUrl?: string | null;
  /** The chip that says there are no files (or why they cannot be shown): the hero's left corner. */
  filesNote?: ReactNode;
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
  const impact = by.get("u_operational_impact_selectbox");
  const sites = by.get("u_affected_sites");
  const teamText = team ? displayValue(team, timeZone) : null;
  const stateText = state ? displayValue(state, timeZone) : null;

  return (
    <>
      <section className="coord-hero" aria-label="פרטי הפעילות">
        {filesNote}
        {number || title ? (
          <div className="coord-hero__head">
            {number ? (
              <div className="coord-hero__number" data-field="number">
                <span className="coord-hero__caption">
                  <Caption field={number} fallback="Number" fixed="מספר" showNames={showNames} />
                </span>
                <span className="coord-number" dir="ltr">
                  <RecordNumber number={displayValue(number, timeZone) ?? EMPTY} href={recordUrl} />
                </span>
              </div>
            ) : null}
            {title ? (
              <div className="coord-hero__title-block" data-field="short_description">
                <span className="coord-hero__caption">
                  <Caption
                    field={title}
                    fallback="Short description"
                    fixed="שם פעילות"
                    showNames={showNames}
                  />
                </span>
                <p
                  className="coord-hero__title"
                  dir={bidiDir(displayValue(title, timeZone) ?? EMPTY)}
                >
                  {displayValue(title, timeZone) ?? EMPTY}
                </p>
              </div>
            ) : null}
          </div>
        ) : null}
        {description ? (
          <div className="coord-hero__body" data-field="description">
            <span className="coord-hero__caption">
              <Caption
                field={description}
                fallback="Description"
                fixed="תיאור"
                showNames={showNames}
              />
            </span>
            <p
              className="coord-hero__text"
              dir={bidiDir(displayValue(description, timeZone) ?? EMPTY)}
            >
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
            label={
              <Caption
                field={team}
                fallback="Assignment group"
                fixed="צוות"
                showNames={showNames}
              />
            }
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
            label={
              <Caption field={service} fallback="Service" fixed="שירות" showNames={showNames} />
            }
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
        {impact ? (
          <Fact
            name="u_operational_impact_selectbox"
            icon={<ImpactIcon />}
            label={
              <Caption
                field={impact}
                fallback="u_operational_impact_selectbox"
                fixed="השפעה ייחודית"
                showNames={showNames}
              />
            }
          >
            <Value
              text={displayValue(impact, timeZone)}
              tone={displayValue(impact, timeZone) === NO_IMPACT ? "ok" : undefined}
            />
          </Fact>
        ) : null}
        {sites ? (
          <Fact
            name="u_affected_sites"
            icon={<SitesIcon />}
            label={
              <Caption
                field={sites}
                fallback="u_affected_sites"
                fixed="אתרים מושפעים"
                showNames={showNames}
              />
            }
          >
            <Value text={displayValue(sites, timeZone)} />
          </Fact>
        ) : null}
      </dl>
    </>
  );
}
