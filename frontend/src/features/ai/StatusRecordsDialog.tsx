import { useState } from "react";

import type { SearchPage } from "@/api/dashboards";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import { ACTIVITY_SHAPE_COLOURS, SHAPE_COLOURS } from "@/features/dashboards/constants";
import { RecordsDialog, type RecordColumn } from "@/features/dashboards/RecordsDialog";
import { SEARCH_TARGETS } from "@/features/search/PageSearch";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import type { StatusGroup } from "@/types/assistant";
import type { StageKey } from "@/types/dashboards";

import { useStatusRecords } from "./statusRecords";

/**
 * The records of an answer that have one status: what a click on a chip under its table opens.
 *
 * It is the dialog the Cloud Statistics pages draw their own lists with - the title in the colour of
 * the status, the columns and headings of that page's list, a row that opens the record in its own
 * format, the arrows for ten more - over the records the *answer* was about, narrowed to the status:
 * never a wider population than the question asked for. The records come from the server, which
 * runs the answer's stored query with the chip's states added.
 */

/** The page whose list each table's records are drawn in. */
const PAGE_OF_TABLE: Record<string, SearchPage> = {
  change_request: "changes",
  incident: "incidents",
  sc_req_item: "requests",
  problem: "problems",
};

/**
 * A request's SLA is read from its form, which the assistant's rows do not carry: a column of dashes
 * would say "no level" of every request, so the list leaves it out rather than say it.
 */
const WITHOUT_IMPACT = (layout: readonly RecordColumn[]): readonly RecordColumn[] =>
  layout.filter((column) => column !== "impact");

/** The fill and ink of the title's badge: the colour the status has on its own page. */
function badgeOf(table: string, group: StatusGroup): { colour: string; ink: string } | undefined {
  if (table === "change_request") {
    const shape = ACTIVITY_SHAPE_COLOURS[group.states[0] ?? Number.NaN];
    return shape ? { colour: shape.fill, ink: shape.ink } : undefined;
  }
  const shape = group.key ? SHAPE_COLOURS[group.key as StageKey] : undefined;
  return shape ? { colour: shape.fill, ink: shape.ink } : undefined;
}

export function StatusRecordsDialog({
  table,
  group,
  conversationId,
  messageId,
  evidenceId,
  onClose,
}: {
  table: string;
  group: StatusGroup;
  conversationId: number;
  messageId: number;
  /** The listing the chips sit under: the query that decides which records the answer is about. */
  evidenceId: string;
  onClose: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const timezone = config?.timezone ?? FALLBACK_TIMEZONE;
  const page = PAGE_OF_TABLE[table] ?? "incidents";
  const target = SEARCH_TARGETS.find((item) => item.page === page) ?? SEARCH_TARGETS[0]!;
  const isActivity = table === "change_request";
  const query = useStatusRecords({
    conversationId,
    messageId,
    evidenceId,
    table,
    states: group.states,
    offset,
  });
  const badge = badgeOf(table, group);

  return (
    <RecordsDialog
      title={`${target.noun} · ${group.label}`}
      colour={badge?.colour}
      ink={badge?.ink}
      query={query}
      offset={offset}
      onOffset={setOffset}
      onClose={onClose}
      recordUrl={(sysId) =>
        isActivity || !target.source
          ? buildServiceNowRecordUrl(baseUrl, sysId)
          : buildStatisticsRecordUrl(baseUrl, target.source, sysId)
      }
      timezone={timezone}
      noun={target.noun}
      showImpact={target.impact && table === "incident"}
      impactHeader="SLA"
      columns={target.columns}
      adjust={table === "sc_req_item" ? WITHOUT_IMPACT : undefined}
      nameHeader={target.nameHeader}
      detailPage={isActivity ? undefined : page === "changes" ? undefined : page}
      activity={isActivity ? { timeZone: timezone, baseUrl } : undefined}
    />
  );
}
