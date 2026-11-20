import { createContext, useContext, useId, useState, type ReactNode } from "react";

import { bidiDir } from "@/components/bidi";
import { useRecordDetail, type DashboardPage } from "@/api/dashboards";
import { ModalDialog } from "@/components/ModalDialog";
import { AiMark } from "@/features/coordination/AiMark";
import { ExternalIcon, TeamIcon } from "@/features/coordination/recordIcons";
import { NamesToggle } from "@/features/coordination/NamesToggle";
import { TechName } from "@/features/coordination/Value";
import { RecordNumber } from "@/features/statistics/panels";
import { resolveTeamLabel } from "@/features/teams/identity";
import type {
  ContactState,
  DetailContact,
  DetailField,
  DetailValue,
  DetailVariable,
  RecordDetail as RecordDetailData,
  ResourceValue,
  SimilarProblem,
  StageKey,
  VariablesCoverage,
  VariablesCoverageState,
} from "@/types/dashboards";

import { formatDate, formatQuantity, formatStamp, formatTableDuration } from "./format";
import { ImpactPill, StatusPill } from "./Pills";
import { RecordStepArrows } from "./RecordStepArrows";
import type { RecordStepper } from "./recordSequence";
import { SimilarAnswer, SimilarProblemsList } from "./ProblemNature";

/**
 * One ticket, request or problem in full: the dialog a table row opens.
 *
 * The tables say who and when; this says everything the mirror holds about the one record, read by
 * its identity from the same columns the charts read. Nothing is filled in: a time the instance
 * did not record reads "לא נרשם", a resource the request did not ask for reads "לא התבקש" (and one
 * it asked for with zero reads 0), and an urgent-production-issue answer that is missing reads
 * "לא ידוע" - it is never shown as "לא".
 *
 * Times are the stored instants, moved to the application's timezone here and nowhere else.
 *
 * **The rest comes from the registry** (`config/servicenow_schema.toml`), through the API: the
 * `fields` of this record that apply to it and have content, grouped and ordered, and - for a
 * request - its own `variables`. Nothing here knows a field by name: a field added to the registry
 * appears when the record has a value for it, and one with nothing in it is not drawn at all (no
 * label over an empty box). `0` and "לא" are values and are drawn. A reference that arrived without
 * a name is said to be a reference; its identity is never printed as if it were the name.
 */

/**
 * The fields the core above already says, so the registry's copy is not drawn twice. What the
 * core does not say - the native state, the category, the environment, the requester - is drawn.
 */
function coreKeys(kind: RecordDetailData["kind"]): ReadonlySet<string> {
  // `state` is the status pill above; the times are the timeline.
  const keys = [
    "number",
    "short_description",
    "description",
    "opened_at",
    "assignment_group",
    "state",
    "resolved_at",
  ];
  if (kind !== "problem") keys.push("impact", "u_project");
  keys.push("closed_at");
  // An incident's business-impact text is joined to its description, which is drawn once.
  if (kind === "incident") keys.push("business_impact", "shared_group");
  // A request's service and cluster are in the strip, and its closing time is the timeline's.
  if (kind === "request") keys.push("business_service", "cluster");
  // A problem's description is the hero's text; "show in the outages report" is not drawn.
  // A problem is opened at its `work_start` and closed at its `work_end`: they are the timeline's.
  // Its service is in the strip, and the three texts of its form - the operational significance,
  // the details of the reason and the company's internal info - are joined to the description
  // (2026-10-27), which is drawn once: none of them is a card of its own.
  if (kind === "problem") {
    keys.push(
      "problem_description",
      "allow_show_report",
      "work_start",
      "work_end",
      "service",
      "operational_significance",
      "reason_details",
      "internal_info",
    );
  }
  // The request's title is the catalog item's name, already displayed in the hero.
  if (kind === "request") keys.push("catalog_item_name");
  return new Set(keys);
}

const NOT_RECORDED = "לא נרשם";

/**
 * What to say where a ticket has no first answer to show. "Nobody has answered" is a statement only
 * a whole-journal read can make; an answer seen without that is not the first; and a journal that
 * was never read says nothing - these three are never worded alike.
 */
const NO_FIRST_RESPONSE: Record<string, string> = {
  no_response_with_complete_coverage: "אין תגובה עדיין (היומן נקרא במלואו)",
  earliest_observed_only: "נצפתה תגובה, אך ייתכן שקדמה לה אחרת - לא נחשבת תגובה ראשונה",
  unknown_history: "לא ידוע - היסטוריית התגובות לא נקראה במלואה",
};

/** The snapshot name and phone the registry carries; the contacts block says them better. */
const PERSON_KEYS = ["caller_name", "caller_phone", "requester_name", "requester_phone"];

const RESOURCE_NAMES: Record<ResourceValue["key"], string> = {
  object_storage: "Object Storage",
  block_storage: "Block Storage",
  memory: "Memory",
  cpu: "CPU",
};

const KIND_NOUN: Record<RecordDetailData["kind"], string> = {
  incident: "טיקט",
  request: "בקשה",
  problem: "תקלה",
};

const PAGE_KIND: Record<DashboardPage, RecordDetailData["kind"]> = {
  incidents: "incident",
  requests: "request",
  problems: "problem",
};

const DESCRIPTION_TITLE: Record<RecordDetailData["kind"], string> = {
  incident: "תיאור הטיקט",
  request: "פרטי הבקשה",
  problem: "תיאור התקלה",
};

type DetailIconName = "record" | "clock" | "person" | "resources" | "context" | "nature";

function DetailIcon({ name }: { name: DetailIconName }) {
  const paths: Record<DetailIconName, ReactNode> = {
    record: <path d="M8 3h8l4 4v14H4V3h4Zm7 0v5h5M8 12h8M8 16h5" />,
    // Layers: what a fault is made of, and the ones stacked under it.
    nature: <path d="M12 3 3 8l9 5 9-5-9-5Zm-9 9.5 9 5 9-5M3 17l9 5 9-5" />,
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    person: (
      <>
        <circle cx="12" cy="8" r="4" />
        <path d="M5 21v-2a7 7 0 0 1 14 0v2" />
      </>
    ),
    resources: (
      <>
        <rect x="4" y="4" width="16" height="6" rx="2" />
        <rect x="4" y="14" width="16" height="6" rx="2" />
        <path d="M8 7h.01M8 17h.01M12 7h5m-5 10h5" />
      </>
    ),
    context: (
      <>
        <rect x="3" y="8" width="18" height="13" rx="2" />
        <path d="M8 8V4h8v4M3 13h18m-11-2v4h4v-4" />
      </>
    ),
  };
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {paths[name]}
    </svg>
  );
}

function DetailSection({
  title,
  icon = "record",
  className = "",
  children,
}: {
  title: string;
  icon?: DetailIconName;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section
      className={`ops-detail__section record-detail__section ${className}`}
      aria-label={title}
    >
      <h3 className="ops-detail__heading">
        <span className="record-detail__section-icon">
          <DetailIcon name={icon} />
        </span>
        {title}
      </h3>
      {children}
    </section>
  );
}

function minutesText(minutes: number): string {
  if (minutes < 60) return `${Number(minutes.toFixed(1))} דק'`;
  // Every duration of the product is written the same way: a day or more is days and hours.
  return formatTableDuration(minutes * 60);
}

/** Whether the reader asked for ServiceNow's field names beside the labels. */
const ShowNames = createContext(false);

/**
 * The choice itself, when the dialog around the fields holds it (its footer draws the checkbox).
 * Fields drawn on their own - without a dialog - keep it in their own toolbar.
 */
const ShowNamesState = createContext<{ show: boolean; set: (show: boolean) => void } | null>(null);

/**
 * The label of a field and, when the reader asked for it, the field's name in ServiceNow. A field
 * with no name to show (the registry has none for it) draws its label alone; a field CloudVision
 * makes itself (`own`) carries a violet name that says it is not a ServiceNow field.
 */
function Field({
  label,
  children,
  wide = false,
  tech,
  own = false,
  className = "",
  icon,
  fieldKey,
}: {
  label: string;
  children: ReactNode;
  wide?: boolean;
  tech?: string | null;
  own?: boolean;
  className?: string;
  icon?: ReactNode;
  /** The registry's key of the field, for a style that belongs to one field and not to its type. */
  fieldKey?: string;
}) {
  const showNames = useContext(ShowNames);
  return (
    <div
      data-field={fieldKey}
      className={`ops-detail__field${icon ? " coord-fact" : ""}${wide ? " ops-detail__field--wide" : ""}${className ? ` ${className}` : ""}`}
    >
      <dt>
        {label}
        {showNames && tech ? <TechName name={tech} own={own} /> : null}
      </dt>
      <dd dir={typeof children === "string" ? bidiDir(children) : undefined}>{children}</dd>
    </div>
  );
}

/** Whether a text needs a line of its own: it has line breaks or is long. */
function isBlock(text: string): boolean {
  return text.includes("\n") || text.length > 60;
}

/** One value, drawn by its kind. A reference without a name says so and nothing more. */
function ValueView({ value, timezone }: { value: DetailValue; timezone: string }) {
  switch (value.kind) {
    case "datetime":
      return <bdi>{formatStamp(value.text, timezone)}</bdi>;
    case "date":
      return <bdi>{formatDate(value.text, timezone)}</bdi>;
    case "list":
      return (
        <ul className="ops-detail__list">
          {value.items.map((item, index) => (
            <li key={`${item}-${index}`}>{item}</li>
          ))}
        </ul>
      );
    case "reference":
      return value.text ? (
        <span dir={bidiDir(value.text)}>{value.text}</span>
      ) : (
        <span className="ops-detail__note">הפניה ללא שם</span>
      );
    case "number":
      return <bdi>{value.text}</bdi>;
    default:
      return value.text && isBlock(value.text) ? (
        <span className="ops-detail__text" dir={bidiDir(value.text)}>
          {value.text}
        </span>
      ) : (
        <span dir={bidiDir(value.text)}>{value.text}</span>
      );
  }
}

function isWide(value: DetailValue): boolean {
  return value.kind === "text" && value.text !== null && isBlock(value.text);
}

const CONTACT_ROLES: Record<string, string> = {
  caller: "פונה",
  requester: "פונה",
  contact: "איש קשר",
};

/**
 * What to say beside a person whose own details have not (yet) been read. A name and phone that
 * travelled with the record are shown, and said to be that: they were true when the record was
 * read, not necessarily now.
 */
const CONTACT_NOTES: Partial<Record<ContactState, string>> = {
  pending: "פרטי האיש טרם נקלטו מהמקור; מוצגים הפרטים שנשמרו עם הרשומה.",
  not_found: "האיש לא נמצא במקור; מוצגים הפרטים שנשמרו עם הרשומה.",
};

/**
 * The person the record names, as cards of the details section: a name and a phone, and - in
 * words under them - how far to believe them. A record that names nobody says so; nobody is picked
 * to fill the place, and a phone the source cleared is "לא זמין", never an older number. When the
 * person was last confirmed is the phone's tooltip.
 */
function contactParts(
  contacts: readonly DetailContact[],
  timezone: string,
  names: Record<string, string>,
) {
  const cards: ReactNode[] = [];
  const notes: ReactNode[] = [];
  contacts.forEach((contact, index) => {
    if (contact.state === "no_contact") {
      notes.push(
        <p key={`none-${index}`} className="ops-detail__note" role="note">
          לא הוגדר איש קשר
        </p>,
      );
      return;
    }
    const confirmed = contact.as_of
      ? `${contact.name_source === "user" ? "אומת" : "נכון ל"} ${formatStamp(contact.as_of, timezone)}`
      : undefined;
    // The person is read from the user the record points to (a dot-walked path): the name of the
    // caller's name and the caller's phone say so when the field names are asked for.
    cards.push(
      <Field
        key={`${contact.role}-${index}-name`}
        label={CONTACT_ROLES[contact.role] ?? "איש קשר"}
        tech={names.contact_name}
      >
        {contact.name ? <span dir={bidiDir(contact.name)}>{contact.name}</span> : "שם לא זמין"}
      </Field>,
      <Field key={`${contact.role}-${index}-phone`} label="טלפון" tech={names.contact_phone}>
        <span title={confirmed}>
          {contact.phone ? <bdi dir="ltr">{contact.phone}</bdi> : "טלפון לא זמין"}
          {contact.phone && contact.phone_source === "snapshot" && contact.state === "resolved"
            ? " (נשמר עם הרשומה)"
            : null}
        </span>
      </Field>,
    );
    if (CONTACT_NOTES[contact.state]) {
      notes.push(
        <p
          key={`${contact.role}-${index}-note`}
          className="ops-detail__note"
          role="note"
          data-state={contact.state}
        >
          {CONTACT_NOTES[contact.state]}
        </p>,
      );
    }
  });
  return { cards, notes };
}

/**
 * The registry has a dozen small groups; a dialog with a section for each would be a column of
 * sections with one box in each. They are drawn in two: what the record is about (with its report
 * and working times), and who it concerns. A group the registry adds later that is not named
 * here keeps its own section - nothing is dropped.
 */
const SECTION_OF_GROUP: Record<string, { key: string; label: string }> = {
  identity: { key: "details", label: "פרטים" },
  content: { key: "details", label: "פרטים" },
  status: { key: "details", label: "פרטים" },
  other: { key: "details", label: "פרטים" },
  people: { key: "people", label: "גורמים" },
  report: { key: "details", label: "פרטים" },
  time: { key: "details", label: "פרטים" },
};

/**
 * A problem has no section of its own for who it concerns: the one field the group held beside the
 * team - its service - is the strip's, and anything the registry adds to the group later is a
 * detail like the rest (the owner, 2026-10-27).
 */
const PROBLEM_SECTION_OF_GROUP: Record<string, { key: string; label: string }> = {
  ...SECTION_OF_GROUP,
  people: { key: "details", label: "פרטים" },
};

/** The registry's fields of this record, in the few sections above. Never an empty one. */
function RegistryFields({
  kind,
  fields,
  timezone,
  leading = [],
  trailing = [],
  notes = [],
}: {
  kind: RecordDetailData["kind"];
  fields: readonly DetailField[];
  timezone: string;
  /** Cards that open the details section (the contact, the urgency), drawn before the registry's. */
  leading?: readonly ReactNode[];
  /** Cards that close the details section (a request's form answers), drawn after the registry's. */
  trailing?: readonly ReactNode[];
  /** Said under the details section's cards. */
  notes?: readonly ReactNode[];
}) {
  const sections = kind === "problem" ? PROBLEM_SECTION_OF_GROUP : SECTION_OF_GROUP;
  const groups: { key: string; label: string; items: DetailField[] }[] = [];
  if (leading.length > 0 || trailing.length > 0 || notes.length > 0)
    groups.push({ key: "details", label: "פרטים", items: [] });
  for (const field of fields) {
    const section = sections[field.group] ?? { key: field.group, label: field.group_label };
    const home = groups.find((group) => group.key === section.key);
    if (home) home.items.push(field);
    else groups.push({ ...section, items: [field] });
  }
  return (
    <>
      {groups.map((group) => (
        <DetailSection key={group.key} title={group.label}>
          <dl className="ops-detail__fields ops-detail__fields--section">
            {group.key === "details" ? leading : null}
            {group.items.map((field) => (
              <Field
                key={field.key}
                fieldKey={field.key}
                label={field.label}
                wide={isWide(field.value)}
                tech={field.source}
              >
                <ValueView value={field.value} timezone={timezone} />
              </Field>
            ))}
            {group.key === "details" ? trailing : null}
          </dl>
          {group.key === "details" ? notes : null}
        </DetailSection>
      ))}
    </>
  );
}

/**
 * What to say when the form was not (fully) read. An empty form section looks the same for "the
 * request has no answers" and "nobody read the form", so the second is said in words. Nothing is
 * said for a form that was read, empty or not.
 */
const VARIABLES_COVERAGE_NOTES: Record<Exclude<VariablesCoverageState, "covered">, string> = {
  off: "קליטת משתני הקטלוג כבויה, ולכן הפרטים מהטופס אינם מוצגים.",
  no_baseline: "הקליטה של משתני הקטלוג טרם הופעלה, ולכן הפרטים מהטופס אינם מוצגים.",
  before_baseline: "הבקשה נפתחה לפני תחילת הקליטה של משתני הקטלוג; ייתכן שפרטים מהטופס חסרים.",
  not_read_yet: "משתני הקטלוג של הבקשה טרם נקלטו; הם יופיעו בסבב הבא.",
  blocked: "הקליטה האחרונה של משתני הקטלוג לא הושלמה; הפרטים מהטופס עשויים להיות לא מעודכנים.",
};

/** What a form that was read only in part says beneath the details; nothing for a form read whole. */
function coverageNote(coverage: VariablesCoverage | null): ReactNode | null {
  if (coverage === null || coverage.state === "covered") return null;
  return (
    <p
      key="coverage"
      className="ops-detail__note ops-detail__coverage"
      role="note"
      data-state={coverage.state}
    >
      {VARIABLES_COVERAGE_NOTES[coverage.state]}
    </p>
  );
}

/**
 * A request's own form answers, in the form's order, as cards of the details section (the section of
 * their own, "שדות הטופס", is gone - the owner, 2026-11-03). Only the ones that have content, and not
 * the ones the dialog already draws elsewhere: the urgency (the SLA card) and the four budget
 * questions ("Additional Amount of ...", the "משאבים מבוקשים" cards), which the form does not repeat.
 */
function formAnswerCards(
  variables: readonly DetailVariable[],
  names: Record<string, string>,
  timezone: string,
): ReactNode[] {
  const drawnElsewhere = new Set(
    ["urgent", ...Object.keys(RESOURCE_NAMES)].flatMap((key) =>
      names[key] ? [names[key].toLowerCase()] : [],
    ),
  );
  return variables
    .filter((variable) => !drawnElsewhere.has(`variables.${variable.name}`.toLowerCase()))
    .map((variable, index) => (
      <Field
        key={`${variable.name}-${index}`}
        label={variable.label}
        wide={isWide(variable.value)}
        tech={variable.name}
      >
        <ValueView value={variable.value} timezone={timezone} />
      </Field>
    ));
}

/** How long between two instants, in the words a person says it ("3 ימים 5 ש׳", "5 ש׳ 20 דק׳"). */
function elapsedText(from: string, to: string): string | null {
  const minutes = (Date.parse(to) - Date.parse(from)) / 60000;
  if (!Number.isFinite(minutes) || minutes < 0) return null;
  if (minutes < 1) return "פחות מדקה";
  return minutesText(minutes);
}

interface TimelineStep {
  key: string;
  label: string;
  tech?: string | null;
  at: string | null;
  /** Said where there is no time: "no response yet", "not recorded". */
  missing: string;
  extra?: ReactNode;
  /** The line leading to this step is solid even when it has no time: the first response, which is
   * often not known, does not make the line dashed. */
  solidLine?: boolean;
}

/**
 * The record's moments, in the order they happen, as a vertical line: a dot for each moment that
 * was recorded, an empty ring for one that was not, and between two recorded moments how long
 * passed. Nothing is filled in - a moment the instance did not record says so.
 */
function Timeline({ steps, timezone }: { steps: readonly TimelineStep[]; timezone: string }) {
  const showNames = useContext(ShowNames);
  const last = steps.length - 1;
  let previous: string | null = null;
  return (
    <div className="record-timeline">
      {/* One line, from the middle of the first dot to the middle of the last; the first dot is at
          the section's right edge, the last at its left edge, and a dot between is at the exact
          middle of the line. A stretch of the line that leads to a moment not yet recorded is
          dashed. */}
      <div className="record-timeline__track" aria-hidden="true">
        {steps.slice(1).map((step, index) => (
          <span
            key={step.key}
            className="record-timeline__segment"
            data-done={step.at || step.solidLine ? "true" : "false"}
            style={{ insetInlineStart: `${(index / last) * 100}%`, width: `${100 / last}%` }}
          />
        ))}
      </div>
      <ol
        className="record-timeline__list"
        style={{ gridTemplateColumns: `repeat(${steps.length}, minmax(0, 1fr))` }}
      >
        {steps.map((step, index) => {
          // A step that carries its own measure (the response time) does not say it twice.
          const gap = previous && step.at && !step.extra ? elapsedText(previous, step.at) : null;
          if (step.at) previous = step.at;
          const position = index === 0 ? "first" : index === last ? "last" : "middle";
          return (
            <li
              key={step.key}
              className="record-timeline__step"
              data-done={step.at ? "true" : "false"}
              data-position={position}
            >
              <span className="record-timeline__dot" aria-hidden="true" />
              <div className="record-timeline__body">
                <span className="record-timeline__label">
                  {step.label}
                  {showNames && step.tech ? <TechName name={step.tech} /> : null}
                </span>
                <span className="record-timeline__time">
                  {step.at ? <bdi>{formatStamp(step.at, timezone)}</bdi> : step.missing}
                </span>
                {step.extra}
                {/* The time since the step before: under the date, in the size of the SLA chip. */}
                {gap ? <span className="record-timeline__gap">{`לאחר ${gap}`}</span> : null}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

/**
 * What a problem's nature says about it, as a section of its own: the nature - a model's reading of
 * the title and description, never a ServiceNow field, so never without the mark that says so - and
 * whether the same kind of fault happened to the same service in the two months before it began,
 * with the problems themselves when it did. Where the activity's record has its nature and its
 * "similar activities" beside the facts, a problem has them here.
 */
function NatureSection({
  detail,
  timezone,
  recordUrlOf,
  onOpenRecord,
}: {
  detail: RecordDetailData;
  timezone: string;
  recordUrlOf: (sysId: string) => string | null;
  onOpenRecord?: (item: SimilarProblem) => void;
}) {
  const { similar } = detail;
  return (
    <DetailSection title="מהות התקלה" icon="nature" className="record-detail__nature-section">
      <dl className="ops-detail__fields ops-detail__fields--section record-detail__nature-facts">
        <Field
          label="מהות התקלה"
          tech="problem_nature"
          own
          className="record-detail__classification"
          fieldKey="problem_nature"
        >
          {detail.nature_label ? (
            <span className="ops-detail__nature">
              <span>{detail.nature_label}</span>
              <AiMark />
            </span>
          ) : (
            "טרם סווגה"
          )}
        </Field>
        {similar ? (
          <Field
            label="האם היו תקלות דומות בחודשיים האחרונים?"
            tech="similar_problems"
            own
            fieldKey="similar_problems"
          >
            <SimilarAnswer similar={similar} />
          </Field>
        ) : null}
      </dl>
      {similar ? (
        <SimilarProblemsList
          similar={similar}
          timezone={timezone}
          recordUrl={recordUrlOf}
          onOpen={onOpenRecord}
        />
      ) : null}
    </DetailSection>
  );
}

/** The fields of one record, as a definition list. */
export function RecordDetailFields({
  detail,
  timezone,
  recordUrl,
  recordUrlOf = () => null,
  onOpenRecord,
}: {
  detail: RecordDetailData;
  timezone: string;
  recordUrl: string | null;
  /** Any record's page in ServiceNow, for the precedents a problem lists. */
  recordUrlOf?: (sysId: string) => string | null;
  /** Opens another record in the dialog: a problem's precedent. Absent: their names are text. */
  onOpenRecord?: (sysId: string, number: string | null) => void;
}) {
  const { kind, names } = detail;
  const outer = useContext(ShowNamesState);
  const [local, setLocal] = useState(false);
  const showNames = outer ? outer.show : local;
  const setShowNames = outer ? outer.set : setLocal;
  const skip = new Set([...coreKeys(kind), ...(detail.contacts.length > 0 ? PERSON_KEYS : [])]);
  const registryFields = detail.fields.filter((field) => !skip.has(field.key));
  const requestName = detail.fields.find((field) => field.key === "catalog_item_name");
  const contact = contactParts(kind === "problem" ? [] : detail.contacts, timezone, names);
  // A request's form answers are details like the rest, and so is what is said when the form was not
  // read whole.
  const formAnswers = kind === "request" ? formAnswerCards(detail.variables, names, timezone) : [];
  const coverage = kind === "request" ? coverageNote(detail.variables_coverage) : null;
  const statusFact = (
    <Field key="status" label="סטטוס" tech={names.status}>
      <StatusPill
        statusKey={detail.status_key as StageKey | null}
        label={detail.status_label}
        value={detail.status_value}
      />
    </Field>
  );
  const slaFact = (
    <Field key="sla" label="SLA" tech={names.impact}>
      {detail.impact ? (
        <ImpactPill impact={detail.impact} label={detail.impact_label} />
      ) : (
        "לא ידוע"
      )}
    </Field>
  );
  // No label over an empty box: a record with no project draws no project.
  const projectFact = detail.project ? (
    <Field key="project" label="פרויקט" tech={names.project}>
      {detail.project}
    </Field>
  ) : null;
  // A request's cluster (its catalogue variable) sits beside the project; none, no card.
  const clusterFact =
    kind === "request" && detail.cluster ? (
      <Field key="cluster" label="קלאסטר" tech={names.cluster}>
        <span dir={bidiDir(detail.cluster)}>{detail.cluster}</span>
      </Field>
    ) : null;
  // The service the record was sent to is always a card - "—" where the instance holds none.
  const serviceFact = (
    <Field key="service" label={kind === "problem" ? "שירות" : "הופנה לשירות"} tech={names.service}>
      {detail.service ?? "—"}
    </Field>
  );
  const teamFact = (
    <Field
      key="team"
      label={kind === "problem" ? "צוות" : "הופנה לצוות"}
      tech={names.team}
      icon={kind === "problem" ? <TeamIcon /> : undefined}
    >
      {detail.team_names.length > 0 ? detail.team_names.join(", ") : resolveTeamLabel(detail)}
    </Field>
  );
  // What the record is, then where it was sent: a problem's status, team and service - its nature is
  // a section of its own, below; a ticket's and a request's status, SLA and project (and a request's
  // cluster), then the service and team it was sent to.
  const stripStart =
    kind === "problem"
      ? [statusFact, teamFact, serviceFact]
      : [statusFact, slaFact, projectFact, clusterFact];
  const stripEnd = kind === "problem" ? [] : [serviceFact, teamFact];
  const timelineSteps: TimelineStep[] = [
    {
      key: "opened",
      label: kind === "incident" ? "נפתח" : "נפתחה",
      tech: names.opened_at,
      at: detail.opened_at,
      missing: NOT_RECORDED,
    },
    ...(kind === "incident"
      ? [
          {
            key: "first_response",
            label: "תגובה ראשונה",
            solidLine: true,
            tech: names.first_response,
            at: detail.first_response_at,
            missing:
              (detail.first_response_history
                ? NO_FIRST_RESPONSE[detail.first_response_history]
                : undefined) ?? NOT_RECORDED,
            extra:
              detail.first_response_at && detail.first_response_minutes !== null ? (
                <span
                  className="ops-sla-value ops-detail__sla"
                  data-state={detail.first_response_state ?? "none"}
                >
                  {`${minutesText(detail.first_response_minutes)} מהפתיחה`}
                </span>
              ) : null,
          },
          {
            key: "closed",
            label: "נסגר",
            tech: names.closed_at,
            at: detail.closed_at,
            missing: NOT_RECORDED,
          },
        ]
      : []),
    ...(kind === "problem"
      ? [
          {
            key: "resolved",
            label: "נפתרה",
            tech: names.resolved_at,
            at: detail.resolved_at,
            missing: NOT_RECORDED,
          },
        ]
      : []),
    // A request has no first answer to draw: it is opened and, in the end, closed.
    ...(kind === "request"
      ? [
          {
            key: "closed",
            label: "נסגרה",
            tech: names.closed_at,
            at: detail.closed_at,
            missing: NOT_RECORDED,
          },
        ]
      : []),
  ];
  return (
    <ShowNames.Provider value={showNames}>
      <div className="record-detail__content" data-kind={kind}>
        {outer ? null : (
          <div className="coord-record-bar record-detail__toolbar">
            <NamesToggle checked={showNames} onChange={setShowNames} />
          </div>
        )}
        <section
          className="ops-detail__hero coord-hero record-detail__hero"
          aria-label="פרטי הרשומה"
        >
          <div className="record-detail__strip" role="group" aria-label="תמונת מצב">
            <dl className="record-detail__strip-group">{stripStart}</dl>
            {stripEnd.length > 0 ? (
              <>
                <span className="record-detail__strip-divider" aria-hidden="true" />
                <dl className="record-detail__strip-group">{stripEnd}</dl>
              </>
            ) : null}
          </div>
          <dl className="coord-hero__head record-detail__identity">
            <Field label="מספר" tech={names.number} className="record-detail__number">
              <span className="coord-number">
                <RecordNumber number={detail.number ?? detail.sys_id} href={recordUrl} />
              </span>
            </Field>
            {kind === "request" ? (
              <Field label="שם הבקשה" tech="cat_item.name" className="record-detail__subject">
                <span dir={bidiDir(requestName?.value.text?.trim() || "—")}>
                  {requestName?.value.text?.trim() || "—"}
                </span>
              </Field>
            ) : (
              <Field
                label={kind === "incident" ? "שם טיקט" : "שם התקלה"}
                tech={names.short_description}
                className="record-detail__subject"
              >
                <span dir={bidiDir(detail.short_description ?? "—")}>
                  {detail.short_description ?? "—"}
                </span>
              </Field>
            )}
          </dl>
          {detail.description || detail.unbound.length > 0 ? (
            <section
              className="coord-hero__body record-detail__description"
              aria-label={DESCRIPTION_TITLE[kind]}
            >
              {detail.description ? (
                <dl className="record-detail__description-fields">
                  <Field label="תיאור" tech={names.description} wide>
                    <span
                      className="ops-detail__text coord-hero__text"
                      dir={bidiDir(detail.description)}
                    >
                      {detail.description}
                    </span>
                  </Field>
                </dl>
              ) : null}
              {detail.unbound.length > 0 ? (
                // The fields the profile has no name for, said once, in the description's own type
                // and under its text - not as a note at the foot of the dialog.
                <p className="ops-detail__text coord-hero__text record-detail__unbound" role="note">
                  {`שדות שעדיין לא קושרו לשדה במקור ולכן אינם מוצגים: ${detail.unbound
                    .map((item) => item.label)
                    .join(", ")}.`}
                </p>
              ) : null}
            </section>
          ) : null}
        </section>
        <div className="record-detail__main">
          <RegistryFields
            kind={kind}
            fields={registryFields}
            timezone={timezone}
            leading={contact.cards}
            trailing={formAnswers}
            notes={coverage ? [...contact.notes, coverage] : contact.notes}
          />
          {kind === "problem" ? (
            <NatureSection
              detail={detail}
              timezone={timezone}
              recordUrlOf={recordUrlOf}
              onOpenRecord={
                onOpenRecord ? (item) => onOpenRecord(item.sys_id, item.number) : undefined
              }
            />
          ) : null}
          {kind === "request" && detail.resources.length > 0 ? (
            <DetailSection
              title="משאבים מבוקשים"
              icon="resources"
              className="record-detail__resources"
            >
              <dl className="ops-detail__fields ops-detail__fields--section">
                {detail.resources.map((resource) => (
                  <Field
                    key={resource.key}
                    label={RESOURCE_NAMES[resource.key]}
                    tech={names[resource.key]}
                    className={`record-detail__resource${resource.value === null ? " record-detail__resource--empty" : ""}`}
                  >
                    {resource.value === null ? (
                      "לא התבקש"
                    ) : (
                      <bdi>{formatQuantity(resource.value, resource.unit)}</bdi>
                    )}
                  </Field>
                ))}
              </dl>
            </DetailSection>
          ) : null}
          <DetailSection title="ציר זמן" icon="clock" className="record-detail__timeline">
            <Timeline timezone={timezone} steps={timelineSteps} />
          </DetailSection>
        </div>
      </div>
    </ShowNames.Provider>
  );
}

/** The body of the dialog: loading, failure, or the fields. */
export function RecordDetailBody({
  page,
  sysId,
  timezone,
  recordUrl,
  onOpenRecord,
}: {
  page: DashboardPage;
  sysId: string;
  timezone: string;
  recordUrl: (sysId: string) => string | null;
  /** Opens another record of the same kind in the dialog (a problem's precedent). */
  onOpenRecord?: (sysId: string, number: string | null) => void;
}) {
  const query = useRecordDetail(page, sysId);
  if (query.isPending) {
    return (
      <div role="status" className="ops-records__state">
        <span className="visually-hidden">טוען את הרשומה…</span>
        {Array.from({ length: 6 }, (_, index) => (
          <span key={index} className="skeleton ops-records__skeleton" />
        ))}
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <div role="alert" className="ops-records__state">
        <p>טעינת הרשומה נכשלה.</p>
        <button type="button" className="panel__retry" onClick={() => void query.refetch()}>
          נסה שוב
        </button>
      </div>
    );
  }
  return (
    <RecordDetailFields
      detail={query.data}
      timezone={timezone}
      recordUrl={recordUrl(query.data.sys_id)}
      recordUrlOf={recordUrl}
      onOpenRecord={onOpenRecord}
    />
  );
}

function CloseIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  );
}

/** Shared by the dashboard tables and the chart's record-list drilldown. */
export function RecordDetailHeader({
  page,
  sysId,
  number,
  titleId,
  timezone = "",
  onClose,
  onBack,
  backLabel = "חזרה לרשימה",
  position = null,
}: {
  page: DashboardPage;
  sysId: string;
  number: string | null;
  titleId: string;
  timezone?: string;
  onClose: () => void;
  onBack?: () => void;
  /** What the way back says: to the list the record was opened from, or to the record before it. */
  backLabel?: string;
  /** "3 / 17": where the record stands in the list it is stepped through, when it is in one. */
  position?: string | null;
}) {
  // The same read the body makes: one request, shared by the title and the fields.
  const detail = useRecordDetail(page, sysId).data;
  const kind = PAGE_KIND[page];
  const requestName = detail?.fields.find((field) => field.key === "catalog_item_name");
  const name =
    kind === "request"
      ? requestName?.value.text?.trim() || detail?.short_description
      : detail?.short_description;
  // A request and a ticket are named after their project, a problem after its service.
  const owner = kind === "problem" ? detail?.service : detail?.project;
  const heading = [owner, name].filter(Boolean).join(" · ");
  return (
    <header className="coord-dialog__header record-detail__header">
      <h2 id={titleId} className="coord-dialog__title record-detail__dialog-title" tabIndex={-1}>
        {heading ? (
          <span dir={bidiDir(heading)}>{heading}</span>
        ) : (
          <>
            <span>{`פרטי ${KIND_NOUN[kind]} · `}</span>
            <bdi dir="ltr">{number ?? sysId}</bdi>
          </>
        )}
      </h2>
      {detail?.opened_at || position ? (
        <div className="coord-dialog__meta record-detail__opened">
          {detail?.opened_at ? (
            <span className="coord-dialog__position">
              {"נפתח "}
              <bdi dir="ltr">{formatStamp(detail.opened_at, timezone)}</bdi>
            </span>
          ) : null}
          {position ? (
            <span className="coord-dialog__position record-detail__position" dir="ltr">
              {position}
            </span>
          ) : null}
        </div>
      ) : null}
      <div className="coord-dialog__actions">
        {/* The rightmost thing in the header is the way out: the way back to the list when there is
            one (and then there is no close button), the close button when there is not. */}
        {onBack ? (
          <button type="button" className="coord-dialog__back record-detail__back" onClick={onBack}>
            <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
              <path d="m13 6 6 6-6 6M19 12H5" />
            </svg>
            <span>{backLabel}</span>
          </button>
        ) : (
          <button
            type="button"
            className="coord-dialog__close record-detail__close"
            aria-label="סגירה"
            onClick={onClose}
          >
            <CloseIcon />
          </button>
        )}
        {detail ? (
          <StatusPill
            statusKey={detail.status_key as StageKey | null}
            label={detail.status_label}
            value={detail.status_value}
          />
        ) : null}
      </div>
    </header>
  );
}

/** The record as its own dialog, over the page. */
export function RecordDetailDialog({
  page,
  sysId,
  number,
  onClose,
  timezone,
  recordUrl,
  onBack,
  backLabel,
  onOpenRecord,
  stepper = null,
}: {
  page: DashboardPage;
  sysId: string;
  /** The record's number, for the title while it loads. */
  number: string | null;
  onClose: () => void;
  timezone: string;
  recordUrl: (sysId: string) => string | null;
  onBack?: () => void;
  backLabel?: string;
  /** Opens another record of the same kind in place of this one: a problem's precedent. */
  onOpenRecord?: (sysId: string, number: string | null) => void;
  /** The arrows to the records before and after this one in its list, when it is in one. */
  stepper?: RecordStepper | null;
}) {
  const titleId = useId();
  const sourceUrl = recordUrl(sysId);
  // The names checkbox is in the footer, at the left, so the dialog holds the choice.
  const [showNames, setShowNames] = useState(false);
  return (
    <ModalDialog
      titleId={titleId}
      onClose={onClose}
      // A record with a way back (to its list, to the record before it) has no close button: a press on
      // the dim area beside it is that same way back.
      onOutsidePress={onBack}
      className={`ops-records ops-detail coord-dialog record-detail record-detail--${PAGE_KIND[page]}`}
    >
      <ShowNamesState.Provider value={{ show: showNames, set: setShowNames }}>
        <RecordDetailHeader
          page={page}
          sysId={sysId}
          number={number}
          titleId={titleId}
          timezone={timezone}
          onClose={onClose}
          onBack={onBack}
          backLabel={backLabel}
          position={stepper?.position ?? null}
        />
        {stepper ? <RecordStepArrows stepper={stepper} /> : null}
        {/* Keyed by the record, so a record opened in this one's place (a problem's precedent)
            starts at the top, and the choice of field names - the dialog's - is kept. */}
        <div key={sysId} className="ops-records__body coord-dialog__body record-detail__body">
          <RecordDetailBody
            page={page}
            sysId={sysId}
            timezone={timezone}
            recordUrl={recordUrl}
            onOpenRecord={onOpenRecord}
          />
        </div>
        <footer className="coord-dialog__footer record-detail__footer">
          {sourceUrl ? (
            <a
              className="coord-source-link"
              href={sourceUrl}
              target="_blank"
              rel="noopener noreferrer"
            >
              <ExternalIcon className="coord-source-link__icon" />
              <span>{`פתיחת ה${KIND_NOUN[PAGE_KIND[page]]} ב־ServiceNow`}</span>
            </a>
          ) : (
            <span className="coord-source-link coord-source-link--unavailable">
              קישור ל-ServiceNow אינו זמין: לא הוגדר מופע ServiceNow
            </span>
          )}
          {/* The link is at the right and the names checkbox at the left, on one line. */}
          <NamesToggle checked={showNames} onChange={setShowNames} />
        </footer>
      </ShowNamesState.Provider>
    </ModalDialog>
  );
}

export { KIND_NOUN };
