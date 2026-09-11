/**
 * The activity-classification palette, in the order the chart draws it.
 *
 * Its own module rather than a constant inside the chart file, so it can be
 * asserted directly without exporting a non-component from a component module.
 *
 * **Position is identity.** A category's colour is its index in this list, so
 * a category keeps the same colour between renders and between readers - which
 * is what lets somebody compare two teams' stacks at a glance, or the same
 * team's stack before and after a filter change.
 *
 * The sequence was reversed at the user's request. Only the sequence: the
 * seven categories keep their names, their order in the legend and their
 * meaning, and no colour was added or dropped in the process.
 *
 * There is deliberately no eighth entry. An earlier version reserved a grey
 * one "for `לא סווג`" - nothing has ever sent that label, because the
 * effective change type falls back to `תחזוקה`, and holding a colour for it
 * invited someone to find a use for it.
 */
export const TYPE_COLOURS = [
  "#be123c",
  "#f59e0b",
  "#15803d",
  "#f472b6",
  "#8b2fe0",
  "#1ec8d8",
  "#1877e8",
];
