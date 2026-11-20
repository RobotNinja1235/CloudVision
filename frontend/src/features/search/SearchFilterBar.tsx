import { Fragment, useEffect, useId, useRef, useState } from "react";

import type { SearchCondition, SearchJoin } from "@/api/dashboards";
import type { SearchField } from "@/types/dashboards";

import {
  blankCondition,
  describeCondition,
  fieldOf,
  isComplete,
  isCompound,
  joinAt,
  MAX_CONDITIONS,
  operatorOf,
  readFilter,
  removeAt,
  toCondition,
  toDraft,
  withField,
  withJoin,
  withOperator,
  type DraftCondition,
} from "./searchFilters";
import { readDraft, stringifyConditions, writeDraft } from "./searchFilterStore";

/**
 * The deep filter of a search list: what a person who knows what they are after builds, like the
 * condition builder of a ServiceNow list - rows of *field, condition, value*, as many as they like,
 * and for each row how it joins the one above it: **and** (one more that must hold), **or** (an
 * alternative of the row above it - `A, B, C(or)` is *A and (B or C)*) or **a new group** (a
 * set of criteria on its own - a record need only satisfy one group).
 *
 * The fields, their conditions and the choices they are made from come from the server
 * (`/search-fields`), so the screen offers exactly what the list can do. The rows are drafts: they
 * are applied together, by the button or by Enter, and only when every row is complete - a half
 * written row never turns into a narrower list than the one the person means. What is applied
 * stands as chips under the bar, each removable on its own, joined by the words that join them;
 * pressing a chip opens the builder on them. A filter with an "or" in it is also read back in words,
 * with the brackets that settle what binds what, so the question that was built can be checked.
 */

interface Props {
  /** The list's fields, or undefined while they are being read. */
  fields: readonly SearchField[] | undefined;
  /** The fields could not be read: the filter says so instead of offering nothing. */
  failed?: boolean;
  applied: readonly SearchCondition[];
  onApply: (conditions: SearchCondition[]) => void;
  /**
   * What the rows being built are kept under, in the browser: with it, rows that were not applied
   * come back after the dialog was closed, the page left or the page refreshed (2026-11-09).
   */
  storageKey?: string;
}

/** The word between two chips, and what each join is called in the row's own choice. */
const JOINS: readonly { join: SearchJoin; word: string; label: string; hint: string }[] = [
  { join: "and", word: "וגם", label: "וגם", hint: "התנאי חייב להתקיים גם הוא" },
  { join: "or", word: "או", label: "או", hint: "התנאי הוא חלופה לתנאי שמעליו" },
  {
    join: "new",
    word: "או",
    label: "או · קבוצה חדשה",
    hint: "קבוצת תנאים נפרדת - מספיק שקבוצה אחת תתקיים",
  },
];

const joinOf = (join: SearchJoin) => JOINS.find((item) => item.join === join) ?? JOINS[0];

function FunnelIcon() {
  return (
    <svg
      className="ops-filter__icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M4 5h16l-6.2 7.4V19l-3.6-2v-4.6z" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg
      className="ops-filter__icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.4"
      strokeLinecap="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  );
}

/** How many options a list of choices has before it gets a box to look in. */
const SEARCHABLE_FROM = 8;

function ChoiceList({
  options,
  values,
  onChange,
}: {
  options: readonly { value: string; label: string }[];
  values: readonly string[];
  onChange: (values: string[]) => void;
}) {
  const [looking, setLooking] = useState("");
  const needle = looking.trim().toLowerCase();
  const shown = needle
    ? options.filter((option) => option.label.toLowerCase().includes(needle))
    : options;
  const toggle = (value: string) =>
    onChange(values.includes(value) ? values.filter((item) => item !== value) : [...values, value]);
  return (
    <div className="ops-filter__choices" role="group" aria-label="הערכים לבחירה">
      {options.length >= SEARCHABLE_FROM ? (
        <input
          type="search"
          className="ops-filter__find"
          aria-label="חיפוש בערכים"
          placeholder="חיפוש בערכים…"
          autoComplete="off"
          value={looking}
          onChange={(event) => setLooking(event.target.value)}
        />
      ) : null}
      {options.length === 0 ? (
        <p className="ops-filter__none">אין ערכים לבחירה</p>
      ) : (
        <ul className="ops-filter__options">
          {shown.map((option) => (
            <li key={option.value}>
              <label className="ops-filter__option">
                <input
                  type="checkbox"
                  checked={values.includes(option.value)}
                  onChange={() => toggle(option.value)}
                />
                <span>{option.label}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ValueEditor({
  field,
  draft,
  onChange,
}: {
  field: SearchField;
  draft: DraftCondition;
  onChange: (values: string[]) => void;
}) {
  const arity = operatorOf(field, draft.operator)?.arity ?? "none";
  if (arity === "none") return <span className="ops-filter__none">בלי ערך</span>;
  if (field.kind === "choice") {
    return <ChoiceList options={field.options ?? []} values={draft.values} onChange={onChange} />;
  }
  if (field.kind === "date") {
    if (arity === "two") {
      return (
        <span className="ops-filter__dates">
          <input
            type="date"
            aria-label="מתאריך"
            value={draft.values[0] ?? ""}
            onChange={(event) => onChange([event.target.value, draft.values[1] ?? ""])}
          />
          <span aria-hidden="true">עד</span>
          <input
            type="date"
            aria-label="עד תאריך"
            value={draft.values[1] ?? ""}
            onChange={(event) => onChange([draft.values[0] ?? "", event.target.value])}
          />
        </span>
      );
    }
    return (
      <input
        type="date"
        aria-label="תאריך"
        value={draft.values[0] ?? ""}
        onChange={(event) => onChange([event.target.value])}
      />
    );
  }
  return (
    <input
      type="text"
      aria-label="ערך"
      className="ops-filter__text"
      autoComplete="off"
      spellCheck={false}
      value={draft.values[0] ?? ""}
      onChange={(event) => onChange([event.target.value])}
    />
  );
}

export function SearchFilterBar({ fields, failed = false, applied, onApply, storageKey }: Props) {
  const panelId = useId();
  const nextId = useRef(1);
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState<DraftCondition[]>([]);
  const [incomplete, setIncomplete] = useState(false);

  const newId = () => nextId.current++;
  const ready = fields !== undefined && fields.length > 0;
  const allComplete =
    fields !== undefined &&
    drafts.every((draft) => isComplete(draft, fieldOf(fields, draft.field)));
  // What the rows say as a question, read back in words - only for a filter with an "or" in it,
  // and only once every row says something.
  const reading =
    fields && allComplete && isCompound(drafts)
      ? readFilter(
          drafts.map((draft, position) => toCondition(draft, position)),
          fields,
        )
      : null;

  // The rows left unapplied last time come back, and the builder with them. Rows that name a field
  // or a condition this list no longer has are not brought back.
  const keptRows = () => {
    if (!storageKey || !fields || fields.length === 0) return null;
    const kept = readDraft(storageKey);
    if (!kept) return null;
    const sound = kept.filter(
      (row) => operatorOf(fieldOf(fields, row.field), row.operator) !== undefined,
    );
    if (sound.length !== kept.length || sound.length === 0) {
      writeDraft(storageKey, null);
      return null;
    }
    return sound;
  };
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current || !storageKey || !fields || fields.length === 0) return;
    restored.current = true;
    const kept = keptRows();
    if (!kept) return;
    setDrafts(kept.map((row) => toDraft(newId(), row)));
    setIncomplete(false);
    setOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fields, storageKey]);

  // While the builder is open every change is kept - unless the rows are exactly what is applied,
  // when there is nothing to remember.
  useEffect(() => {
    if (!storageKey || !open || !restored.current) return;
    const rows = drafts.map((draft, position) => ({
      ...toCondition(draft, position),
    }));
    writeDraft(
      storageKey,
      stringifyConditions(rows) === stringifyConditions(applied) ? null : rows,
    );
  }, [drafts, open, applied, storageKey]);

  const edit = () => {
    if (!fields || fields.length === 0) return;
    const kept = keptRows();
    setDrafts(
      kept
        ? kept.map((row) => toDraft(newId(), row))
        : applied.length > 0
          ? applied.map((condition) => toDraft(newId(), condition))
          : [blankCondition(newId(), fields[0] as SearchField)],
    );
    setIncomplete(false);
    setOpen(true);
  };

  const apply = () => {
    if (!fields) return;
    if (!allComplete) {
      setIncomplete(true);
      return;
    }
    onApply(drafts.map((draft, position) => toCondition(draft, position)));
    if (storageKey) writeDraft(storageKey, null);
    setOpen(false);
  };

  const replace = (id: number, make: (draft: DraftCondition) => DraftCondition) =>
    setDrafts((current) => current.map((draft) => (draft.id === id ? make(draft) : draft)));

  const add = (join: SearchJoin) => {
    if (!fields) return;
    setDrafts((current) => [
      ...current,
      // The first row has nothing above it to join.
      withJoin(blankCondition(newId(), fields[0] as SearchField), current.length ? join : "and"),
    ]);
  };

  const remove = (id: number) => {
    setDrafts((current) =>
      removeAt(
        current,
        current.findIndex((draft) => draft.id === id),
      ),
    );
    setIncomplete(false);
  };

  const removeApplied = (index: number) => onApply(removeAt(applied, index));

  // Everything goes: what is applied, the rows being built and what was kept of them. The builder
  // stays open on one blank row.
  const clearFilter = () => {
    if (!fields || fields.length === 0) return;
    if (storageKey) writeDraft(storageKey, null);
    if (applied.length > 0) onApply([]);
    setDrafts([blankCondition(newId(), fields[0] as SearchField)]);
    setIncomplete(false);
  };

  const full = drafts.length >= MAX_CONDITIONS;

  return (
    <div className="ops-filter">
      <div className="ops-filter__bar">
        <button
          type="button"
          className="ops-filter__toggle"
          aria-expanded={open}
          aria-controls={panelId}
          disabled={!ready}
          title={failed ? "השדות לסינון אינם זמינים כרגע" : undefined}
          onClick={() => (open ? setOpen(false) : edit())}
        >
          <FunnelIcon />
          <span>סינון מתקדם</span>
          {applied.length > 0 ? (
            <span className="ops-filter__count" aria-label={`${applied.length} תנאים פעילים`}>
              {applied.length}
            </span>
          ) : null}
        </button>

        {applied.length > 0 && fields ? (
          <ul className="ops-filter__chips" aria-label="התנאים שהוחלו">
            {applied.map((condition, index) => {
              const join = joinAt(condition, index);
              const said = describeCondition(condition, fields);
              const words = [said.field, said.operator, said.value].filter(Boolean).join(" ");
              return (
                <Fragment key={`${condition.field}-${index}`}>
                  {index > 0 ? (
                    <>
                      {/* A new group starts a line of its own, under a rule. */}
                      {join === "new" ? (
                        <li role="presentation" className="ops-filter__break" />
                      ) : null}
                      <li role="presentation" className="ops-filter__link" data-join={join}>
                        {joinOf(join)?.word}
                      </li>
                    </>
                  ) : null}
                  <li className="ops-filter__chip">
                    <button
                      type="button"
                      className="ops-filter__chip-text"
                      title="עריכת הסינון"
                      onClick={edit}
                    >
                      <strong>{said.field}</strong> <span>{said.operator}</span>{" "}
                      {said.value ? <em>{said.value}</em> : null}
                    </button>
                    <button
                      type="button"
                      className="ops-filter__chip-remove"
                      aria-label={`הסרת התנאי: ${words}`}
                      onClick={() => removeApplied(index)}
                    >
                      <CloseIcon />
                    </button>
                  </li>
                </Fragment>
              );
            })}
          </ul>
        ) : null}

        {applied.length > 0 ? (
          <button
            type="button"
            className="ops-filter__clear"
            onClick={() => {
              if (storageKey) writeDraft(storageKey, null);
              onApply([]);
            }}
          >
            נקה הכל
          </button>
        ) : null}
      </div>

      {/* While the builder is open it reads back what is being built; this is what is in force. */}
      {!open && applied.length > 0 && fields && isCompound(applied) ? (
        <p className="ops-filter__reads">
          <strong>הסינון קורא:</strong> {readFilter(applied, fields)}
        </p>
      ) : null}

      {open && fields ? (
        <div
          id={panelId}
          className="ops-filter__panel"
          role="group"
          aria-label="בניית סינון"
          onKeyDown={(event) => {
            // Enter in a box of words or a day is "apply"; in a button, a list or a choice it is not.
            const target = event.target as HTMLElement;
            if (
              event.key === "Enter" &&
              target instanceof HTMLInputElement &&
              (target.type === "text" || target.type === "date")
            ) {
              event.preventDefault();
              apply();
            }
          }}
        >
          <ul className="ops-filter__rows">
            {drafts.map((draft, index) => {
              const field = fieldOf(fields, draft.field) ?? (fields[0] as SearchField);
              const missing = incomplete && !isComplete(draft, field);
              const join = joinAt(draft, index);
              return (
                <li
                  key={draft.id}
                  className="ops-filter__row"
                  aria-label={`תנאי ${index + 1}`}
                  data-join={index > 0 ? join : undefined}
                  data-incomplete={missing ? "true" : undefined}
                >
                  {index === 0 ? (
                    <span className="ops-filter__join-spacer" aria-hidden="true" />
                  ) : (
                    <select
                      aria-label="חיבור לתנאי הקודם"
                      className="ops-filter__join"
                      title={joinOf(join)?.hint}
                      value={join}
                      onChange={(event) => {
                        const chosen = JOINS.find((item) => item.join === event.target.value);
                        if (chosen) replace(draft.id, (current) => withJoin(current, chosen.join));
                      }}
                    >
                      {JOINS.map((item) => (
                        <option key={item.join} value={item.join} title={item.hint}>
                          {item.label}
                        </option>
                      ))}
                    </select>
                  )}
                  <select
                    aria-label="שדה"
                    value={field.key}
                    onChange={(event) => {
                      const chosen = fieldOf(fields, event.target.value);
                      if (chosen) replace(draft.id, (current) => withField(current, chosen));
                    }}
                  >
                    {fields.map((item) => (
                      <option key={item.key} value={item.key}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="תנאי"
                    value={draft.operator}
                    onChange={(event) =>
                      replace(draft.id, (current) =>
                        withOperator(current, field, event.target.value),
                      )
                    }
                  >
                    {field.operators.map((operator) => (
                      <option key={operator.key} value={operator.key}>
                        {operator.label}
                      </option>
                    ))}
                  </select>
                  <ValueEditor
                    field={field}
                    draft={draft}
                    onChange={(values) => replace(draft.id, (current) => ({ ...current, values }))}
                  />
                  <button
                    type="button"
                    className="ops-filter__remove"
                    aria-label="הסרת התנאי"
                    onClick={() => remove(draft.id)}
                  >
                    <CloseIcon />
                  </button>
                </li>
              );
            })}
          </ul>

          {reading ? (
            <p className="ops-filter__reads">
              <strong>הסינון קורא:</strong> {reading}
            </p>
          ) : null}

          {incomplete ? (
            <p className="ops-filter__error" role="alert">
              יש להשלים כל תנאי - שדה, תנאי וערך - לפני ההחלה.
            </p>
          ) : null}

          <div className="ops-filter__foot">
            <div className="ops-filter__adders">
              <button
                type="button"
                className="ops-filter__add"
                onClick={() => add("and")}
                disabled={full}
                title="תנאי נוסף שחייב להתקיים"
              >
                + הוספת תנאי (וגם)
              </button>
              <button
                type="button"
                className="ops-filter__add"
                onClick={() => add("or")}
                disabled={full || drafts.length === 0}
                title="חלופה לתנאי האחרון - מספיק שאחד מהם יתקיים"
              >
                + הוספת תנאי (או)
              </button>
              <button
                type="button"
                className="ops-filter__add"
                onClick={() => add("new")}
                disabled={full || drafts.length === 0}
                title="קבוצת תנאים נפרדת - מספיק שקבוצה אחת תתקיים"
              >
                + הוספת קבוצה (או)
              </button>
            </div>

            <div className="ops-filter__actions">
              <button
                type="button"
                className="ops-filter__cancel ops-filter__cancel--clear"
                onClick={clearFilter}
              >
                ניקוי הסינון
              </button>
              <span className="ops-filter__spacer" />
              <button type="button" className="ops-filter__cancel" onClick={() => setOpen(false)}>
                ביטול
              </button>
              <button type="button" className="ops-filter__apply" onClick={apply}>
                החלת הסינון
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
