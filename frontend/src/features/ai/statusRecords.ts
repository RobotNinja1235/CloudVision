import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { fetchRecordPage, RECORD_PAGE_QUERY_KEY, type RecordPage } from "@/api/assistant";
import type { RecordsPage, StatusRecord } from "@/types/dashboards";

import { recordStatus, stateNumber, text } from "./recordResults";

/**
 * The records behind a status chip, drawn by the dialog the Cloud Statistics pages draw their lists
 * with (`RecordsDialog`) - the same columns, the same words, the same colours, a row that opens
 * the record - so the list a chip opens is *that page's own list*, narrowed to the answer.
 *
 * The rows are the assistant's (the server read them from the answer's own stored query, narrowed
 * to the chip's states); this only puts them in the shape that dialog reads.
 */

const orNull = (value: unknown): string | null => text(value) || null;

/** One row of an answer's table, as a record of a Cloud Statistics list. */
export function toStatusRecord(table: string, row: Record<string, unknown>): StatusRecord {
  const status = recordStatus(row);
  const team = orNull(row.team);
  const sysId = text(row.sys_id) || text(row.number);
  return {
    sys_id: sysId,
    number: orNull(row.number),
    short_description: orNull(row.short_description),
    // The assistant's rows carry the team's name, not its identity: it is the name that is shown.
    team_id: team,
    team_name: team,
    mapping_status: team ? "mapped" : "none",
    impact: orNull(row.impact),
    impact_label: orNull(row.impact_label),
    // An activity's list is dated by its plan; the other three by when the record was opened.
    date: table === "change_request" ? orNull(row.planned_start) : orNull(row.opened_at),
    service: orNull(row.service),
    project: orNull(row.project),
    state_key: status.key,
    state_label: status.named ? status.label : null,
    state_value: stateNumber(row),
    planned_start: orNull(row.planned_start),
    planned_end: orNull(row.planned_end),
  };
}

export function toRecordsPage(table: string, page: RecordPage): RecordsPage {
  return {
    total: page.total,
    offset: page.offset,
    limit: page.page_size,
    date_kind: "opened",
    records: page.rows.map((row) => toStatusRecord(table, row)),
    status: null,
    reason: null,
  };
}

/**
 * One page of the answer's records that have the states of a chip. The page being left stays on
 * screen while the next one loads, so the dialog does not collapse and jump.
 */
export function useStatusRecords(params: {
  conversationId: number;
  messageId: number;
  evidenceId: string;
  table: string;
  states: readonly number[];
  offset: number;
}) {
  const { conversationId, messageId, evidenceId, table, states, offset } = params;
  return useQuery({
    queryKey: [
      RECORD_PAGE_QUERY_KEY,
      "status-list",
      conversationId,
      messageId,
      evidenceId,
      offset,
      ...states,
    ],
    queryFn: () => fetchRecordPage(conversationId, messageId, evidenceId, offset, states),
    select: (page) => toRecordsPage(table, page),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    retry: false,
  });
}
