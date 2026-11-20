import type { SearchCondition, SearchJoin, SearchSort } from "@/api/dashboards";
import type { SearchField, SearchFieldOperator } from "@/types/dashboards";

/**
 * The deep filter of the search lists, as the screen holds it before it is asked.
 *
 * A person builds a filter as rows - a field, a condition on it, the values - that are not yet a
 * question: some are half written. The rows are kept as drafts; what goes to the server is only
 * what is complete (`toCondition`), and a filter with an incomplete row is not applied at all, so a
 * list never quietly answers a narrower or wider question than the one on screen.
 *
 * **How the rows combine is ServiceNow's.** A row says how it joins the one above it: `and` (one
 * more that must hold), `or` (an alternative of the row above it, not of the whole filter -
 * `A, B, C(or)` is *A and (B or C)*) or `new` (a new set of criteria - `A, B, C(new), D` is
 * *(A and B) or (C and D)*). The server reads the same three words.
 */

/** A filter is a question, not a program: the server takes this many conditions. */
export const MAX_CONDITIONS = 12;

/** A row of the filter being built. `id` is the row's identity on screen, never sent. */
export interface DraftCondition {
  id: number;
  field: string;
  operator: string;
  values: string[];
  /** How the row joins the one above it; absent is `and`. The first row has nothing to join. */
  join?: SearchJoin;
}

const byKey = <T extends { key: string }>(items: readonly T[], key: string): T | undefined =>
  items.find((item) => item.key === key);

export function fieldOf(fields: readonly SearchField[], key: string): SearchField | undefined {
  return byKey(fields, key);
}

export function operatorOf(
  field: SearchField | undefined,
  key: string,
): SearchFieldOperator | undefined {
  return field ? byKey(field.operators, key) : undefined;
}

/** A new row for this field: its first condition and no value yet. */
export function blankCondition(id: number, field: SearchField): DraftCondition {
  return { id, field: field.key, operator: field.operators[0]?.key ?? "", values: [] };
}

/**
 * The row after another field was chosen. The condition and the values belonged to the old field
 * and mean nothing to the new one, so both start again.
 */
export function withField(draft: DraftCondition, field: SearchField): DraftCondition {
  // How the row joins the one above it is the row's place in the filter, not about its field.
  return { ...blankCondition(draft.id, field), ...(draft.join ? { join: draft.join } : {}) };
}

/**
 * The row after another condition was chosen on the same field. The values stay when the new
 * condition takes the same kind of value (the same words under "starts with" and "ends with"), and
 * are dropped when it does not (a list of choices has no place under "is empty").
 */
export function withOperator(
  draft: DraftCondition,
  field: SearchField,
  operatorKey: string,
): DraftCondition {
  const before = operatorOf(field, draft.operator)?.arity;
  const after = operatorOf(field, operatorKey)?.arity;
  return {
    ...draft,
    operator: operatorKey,
    values: before !== undefined && before === after ? draft.values : [],
  };
}

/** `2026-10-17` as `17/10/2026`, the way a day is written in the lists; anything else as it is. */
export function formatDay(iso: string): string {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  return parts ? `${parts[3]}/${parts[2]}/${parts[1]}` : iso;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Whether the row says everything its condition needs: a value where one is needed, two days where
 * a span is asked and the end is not before the start, a choice where a list is asked.
 */
export function isComplete(draft: DraftCondition, field: SearchField | undefined): boolean {
  const operator = operatorOf(field, draft.operator);
  if (!field || !operator) return false;
  const values = draft.values.map((value) => value.trim());
  switch (operator.arity) {
    case "none":
      return true;
    case "one":
      return (
        values.length === 1 &&
        values[0] !== "" &&
        (field.kind !== "date" || DAY.test(values[0] ?? ""))
      );
    case "two": {
      const [from, to] = values;
      return (
        values.length === 2 &&
        DAY.test(from ?? "") &&
        DAY.test(to ?? "") &&
        (from ?? "") <= (to ?? "")
      );
    }
    case "many":
      return values.length >= 1 && values.every((value) => value !== "");
  }
}

/**
 * What the server is asked: the row without its identity, its values trimmed - and, for a row that
 * is not the first (`position`), the join when it is not the `and` every row has without one.
 */
export function toCondition(draft: DraftCondition, position = 0): SearchCondition {
  const condition: SearchCondition = {
    field: draft.field,
    operator: draft.operator,
    values: draft.values.map((value) => value.trim()).filter((value) => value !== ""),
  };
  if (position > 0 && (draft.join === "or" || draft.join === "new")) condition.join = draft.join;
  return condition;
}

/** A condition that is applied, as a row to edit. */
export function toDraft(id: number, condition: SearchCondition): DraftCondition {
  return {
    id,
    field: condition.field,
    operator: condition.operator,
    values: [...condition.values],
    ...(condition.join === "or" || condition.join === "new" ? { join: condition.join } : {}),
  };
}

/** How a row at `index` joins the one above it: the first has nothing above, so it is `and`. */
export function joinAt(item: { join?: SearchJoin }, index: number): SearchJoin {
  return index === 0 ? "and" : (item.join ?? "and");
}

/** The row with another join; `and` is the join a row has without one, so it is not written. */
export function withJoin<T extends { join?: SearchJoin }>(item: T, join: SearchJoin): T {
  const next = { ...item };
  if (join === "and") delete next.join;
  else next.join = join;
  return next;
}

/** How strongly a join separates a row from the one above it: an alternative, a term, a set. */
const REACH: Record<SearchJoin, number> = { or: 0, and: 1, new: 2 };

/**
 * The rows after the one at `index` is taken out.
 *
 * A row's join is about the row above it, so taking a row out must not change what the others mean.
 * The row that follows a removed *alternative* is untouched. The row that follows a removed row that
 * began a term or a set takes over its place: an alternative of the removed row is now a condition
 * of its own (`A, B, C(or)` without B is *A and C*, not *A or C*), and the first row of a set whose
 * opener was removed opens the set itself. The first row of the filter has nothing above it.
 */
export function removeAt<T extends { join?: SearchJoin }>(items: readonly T[], index: number): T[] {
  const gone = items[index];
  if (!gone) return [...items];
  const rest = items.filter((_, position) => position !== index);
  const removed = joinAt(gone, index);
  const heir = rest[index];
  if (heir && removed !== "or") {
    const own = heir.join ?? "and";
    rest[index] = withJoin(heir, REACH[own] >= REACH[removed] ? own : removed);
  }
  const first = rest[0];
  if (first && first.join !== undefined) rest[0] = withJoin(first, "and");
  return rest;
}

/**
 * The conditions as ServiceNow reads them: sets of criteria (alternatives of one another), each a
 * list of terms that must all hold, each term a list of alternatives of which one must - the
 * server's own reading (`search_filters.criteria`).
 */
export function criteriaOf(conditions: readonly SearchCondition[]): SearchCondition[][][] {
  const sets: SearchCondition[][][] = [];
  conditions.forEach((condition, index) => {
    const join = joinAt(condition, index);
    const current = sets[sets.length - 1];
    if (!current || join === "new") sets.push([[condition]]);
    else if (join === "or") (current[current.length - 1] as SearchCondition[]).push(condition);
    else current.push([condition]);
  });
  return sets;
}

/** Whether any row is an alternative or opens a set: a filter that is more than a list of musts. */
export function isCompound(conditions: readonly { join?: SearchJoin }[]): boolean {
  return conditions.some((condition, index) => joinAt(condition, index) !== "and");
}

/** The words of a condition, for the chip that stands for it: "סטטוס הוא אחד מ נסגר, בטיפול". */
export function describeCondition(
  condition: SearchCondition,
  fields: readonly SearchField[],
): { field: string; operator: string; value: string } {
  const field = fieldOf(fields, condition.field);
  const operator = operatorOf(field, condition.operator);
  const labels = new Map((field?.options ?? []).map((option) => [option.value, option.label]));
  const shown = condition.values.map((value) =>
    field?.kind === "date" ? formatDay(value) : (labels.get(value) ?? value),
  );
  return {
    field: field?.label ?? condition.field,
    operator: operator?.label ?? condition.operator,
    value: operator?.arity === "two" ? shown.join(" – ") : shown.join(", "),
  };
}

/**
 * What the conditions say, in words and with the brackets that settle what binds what: "(סטטוס הוא
 * אחד מ נסגר וגם צוות הוא Storage) או (מספר מכיל INC)". The screen shows it under a filter that has
 * an "or" in it, so a person can read back the question they built before the list answers it.
 */
export function readFilter(
  conditions: readonly SearchCondition[],
  fields: readonly SearchField[],
): string {
  const say = (condition: SearchCondition): string => {
    const said = describeCondition(condition, fields);
    return [said.field, said.operator, said.value].filter(Boolean).join(" ");
  };
  const sets = criteriaOf(conditions);
  return sets
    .map((terms) => {
      const text = terms
        .map((alternatives) => {
          const either = alternatives.map(say).join(" או ");
          return alternatives.length > 1 && terms.length > 1 ? `(${either})` : either;
        })
        .join(" וגם ");
      const compound = terms.length > 1 || terms.some((alternatives) => alternatives.length > 1);
      return sets.length > 1 && compound ? `(${text})` : text;
    })
    .join(" או ");
}

/**
 * What pressing a column's heading does to the order: ascending, then descending, then off (the
 * list's own order again). Pressing another column starts that one ascending.
 */
export function nextSort(current: SearchSort | null, field: string): SearchSort | null {
  if (current?.field !== field) return { field, direction: "asc" };
  return current.direction === "asc" ? { field, direction: "desc" } : null;
}
