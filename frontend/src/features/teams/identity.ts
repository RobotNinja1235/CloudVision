import type { MappingStatus } from "@/types/analytics";

/**
 * How CloudVision names a ServiceNow assignment group. One rule, four callers.
 *
 * Incident, Problem and Request Item all store `assignment_group` as the
 * referenced `sys_id`, and all three resolve it against the same local `teams`
 * table. They were nonetheless each carrying their own copy of the label rule,
 * and the copies had drifted: Problems showed the identity beside an unmapped
 * group while Tickets and Requests did not. With no team rows configured — the
 * live state, since organisation management is a later phase — that meant ten
 * different owning groups on the Tickets page all rendering as the same
 * sentence, and a chart of ten teams reading as one team drawn ten times.
 *
 * So the rule lives here and the four callers delegate. Changes is the one
 * dashboard that does not: its column holds the group's *display name* rather
 * than an identity, so it has nothing to resolve and nothing to fall back to.
 *
 * Two things this deliberately does not do.
 *
 * **It never invents a name.** An unresolved group is reported as unresolved,
 * with the identity that distinguishes it. A `sys_id` is evidence, not a team
 * name, and it is presented as a qualifier rather than as the answer.
 *
 * **It never flattens the four mapping states.** "No local team for this
 * group" and "two active teams claim this group" are different problems for
 * whoever has to fix the mapping, and only one of them is urgent.
 */

export interface TeamBucketLike {
  team_id: string | null;
  team_name: string | null;
  mapping_status?: MappingStatus;
}

/** Said when ServiceNow assigned the work to nobody at all. */
export const UNASSIGNED_LABEL = "ללא צוות";

/** Said when a group resolves to no local team. */
export const UNMAPPED_LABEL = "צוות לא ממופה";

/** Said when two active local teams claim one group. */
export const AMBIGUOUS_LABEL = "מיפוי צוות לא חד-משמעי";

/**
 * A ServiceNow identity, shortened to something a person can compare.
 *
 * Eight hex characters: enough to tell two groups apart at a glance and short
 * enough not to crowd the label it qualifies. Collisions are possible in
 * principle and have never mattered here — the full identity is on the record
 * — but two groups sharing a prefix would still render as two rows, which is
 * the property that matters.
 */
export function shortIdentity(sysId: string): string {
  return sysId.slice(0, 8);
}

/**
 * What one team bucket is called.
 *
 * A trusted name wins. Otherwise the honest state, qualified by the identity
 * so that distinct groups stay distinct on a chart and in a table.
 */
export function resolveTeamLabel(bucket: TeamBucketLike): string {
  if (bucket.team_name) {
    return bucket.team_name;
  }
  if (!bucket.team_id) {
    return UNASSIGNED_LABEL;
  }
  const unnamed = bucket.mapping_status === "ambiguous" ? AMBIGUOUS_LABEL : UNMAPPED_LABEL;
  return `${unnamed} · ${shortIdentity(bucket.team_id)}`;
}

/**
 * Whether a bucket's label can be taken at face value.
 *
 * Only a `mapped` group has a name CloudVision stands behind. Unmapped,
 * ambiguous and unassigned buckets are all real work with no trustworthy name,
 * and charts colour them apart rather than hiding them.
 */
export function isNamedTeam(bucket: { mapping_status?: string }): boolean {
  return bucket.mapping_status === "mapped";
}
