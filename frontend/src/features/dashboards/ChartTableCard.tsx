import type { ReactNode } from "react";

import {
  ChartPanel,
  TopPanel,
  type PanelStatus,
  type PanelTotal,
} from "@/features/statistics/panels";

/**
 * One card, one question: a chart on top and the records behind it underneath, in the same card.
 *
 * Both halves come from one request, so they share one state - a failure, a quiet period and a
 * pending request are three different things and each says so - and the table is the same figure
 * seen record by record, never a different population. The table is collapsible and open by
 * default: the rows are half of what the card is for.
 *
 * `status` says in the card's top corner which status every record in it is in, and `total` how
 * much the chart rests on in its bottom corner (see `ChartPanel`).
 */
export function ChartTableCard({
  title,
  subtitle,
  icon,
  status,
  total,
  isPending,
  isError,
  onRetry,
  isEmpty,
  emptyMessage,
  chart,
  tableTitle,
  table,
}: {
  title: string;
  subtitle: string;
  icon: ReactNode;
  status?: PanelStatus;
  total?: PanelTotal;
  isPending: boolean;
  isError: boolean;
  onRetry: () => void;
  /** Nothing to draw: the chart and the table both say so rather than draw nothing. */
  isEmpty: boolean;
  emptyMessage: string;
  chart: ReactNode;
  tableTitle: string;
  table: ReactNode;
}) {
  return (
    <ChartPanel
      title={title}
      subtitle={subtitle}
      icon={icon}
      status={status}
      total={total}
      isLoading={isPending}
      isError={isError}
      onRetry={onRetry}
      isEmpty={isEmpty}
      emptyMessage={emptyMessage}
      footer={
        // An empty card says why once, in the chart's place, and has no table: a table whose only
        // row is "nothing", pinned to the bottom of the card, would leave a gap in the middle.
        isError || isPending || isEmpty ? null : <TopPanel title={tableTitle}>{table}</TopPanel>
      }
    >
      {/* One element, so the card is always header / body / table - three rows the grid can share
          with the card beside it, which is what puts both tables' title bars on one line. */}
      <div className="ops-card__body">{chart}</div>
    </ChartPanel>
  );
}
