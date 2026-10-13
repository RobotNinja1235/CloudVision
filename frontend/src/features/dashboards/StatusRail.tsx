import type { CSSProperties } from "react";

import {
  LifecycleStrip,
  type LifecycleStage,
  type StageTone,
} from "@/features/statistics/LifecycleStrip";
import type { BoardResponse, StageCount, StageKey } from "@/types/dashboards";

import { STATUS_COLOURS } from "./constants";
import { formatShare } from "./format";

/**
 * The rail at the top of each page: where the period's records are *now*.
 *
 * It is a current-state distribution, not a pipeline. A ticket can go from waiting for the caller
 * back to in progress and forth again before it closes, so the arrows say which stage a record is
 * in, not that every record walks the same line - and a record is counted once, in the stage its
 * `u_new_status` names today.
 *
 * Tickets and Requests draw the Change strip's chevrons and terminal circle from the shared strip,
 * running right to left as the process does: three arrows - the stage *before* closing - and the
 * closed stage as the circle. Problems have two stages and nothing to be a "total" of, so they
 * draw two segments of their own (:func:`PairRail`).
 *
 * Shares are of the **classified** records - the ones sitting in a stage - so the shares on the
 * rail add up. Records the instance gave no status, or a status this page does not know, are
 * counted by the API and named in one line under the rail, never folded into the arithmetic.
 */

const TONE_OF: Record<StageKey, StageTone> = {
  new: "red",
  open: "red",
  awaiting_caller: "yellow",
  in_progress: "blue",
  closed: "green",
  investigating: "orange",
  resolved: "green",
};

export type RailKind = "tickets" | "requests";

function Outside({ board }: { board: BoardResponse | undefined }) {
  if (!board) return null;
  const parts: string[] = [];
  if (board.unclassified_count > 0) {
    parts.push(`${board.unclassified_count} רשומות ללא סטטוס חדש`);
  }
  if (board.unsupported_count > 0) {
    parts.push(`${board.unsupported_count} רשומות עם סטטוס לא נתמך`);
  }
  if (parts.length === 0) return null;
  return <p className="ops-rail__outside">{`${parts.join(" ו-")} אינן מוצגות בציר.`}</p>;
}

export function StatusRail({
  kind,
  board,
  isPending,
  isError,
  onRetry,
}: {
  kind: RailKind;
  board: BoardResponse | undefined;
  isPending: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  const stages: LifecycleStage[] = (board?.stages ?? placeholders(kind)).map((stage) => {
    const closed = stage.key === "closed";
    const share = `(${formatShare(stage.share)})`;
    return {
      key: stage.key,
      // The terminal circle of the Tickets rail is a total, and says so; the Requests circle is
      // the stage itself, as the design draws it.
      label: closed && kind === "tickets" ? 'סה"כ נסגרו' : stage.label,
      count: stage.count,
      tone: TONE_OF[stage.key],
      terminal: closed,
      percent: closed && kind === "tickets" ? undefined : share,
    };
  });

  return (
    <LifecycleStrip
      className="ops-rail"
      label={kind === "tickets" ? "מצב הטיקטים" : "מצב הבקשות"}
      stages={stages}
      isError={isError}
      isLoading={isPending}
      errorMessage={
        kind === "tickets" ? "לא ניתן לטעון את מצב הטיקטים." : "לא ניתן לטעון את מצב הבקשות."
      }
      onRetry={onRetry}
    >
      <Outside board={board} />
    </LifecycleStrip>
  );
}

/** Stage shells to draw while the counts are on their way: names and colours, no numbers. */
function placeholders(kind: RailKind): StageCount[] {
  const keys: [StageKey, string][] =
    kind === "tickets"
      ? [
          ["new", "חדש"],
          ["awaiting_caller", "ממתין לפונה"],
          ["in_progress", "בטיפול"],
          ["closed", "נסגר"],
        ]
      : [
          ["open", "נפתחה"],
          ["awaiting_caller", "ממתין לפונה"],
          ["in_progress", "בטיפול"],
          ["closed", "נסגרה"],
        ];
  return keys.map(([key, label]) => ({ key, label, count: 0, share: null }));
}

/**
 * The Problems rail: two segments, nothing more.
 *
 * No total circle - a total of two states is not a third thing to look at. Each segment is the
 * stage's count, its share to one decimal, and its name, and the two are drawn as the design draws
 * them: one flat-edged block pressed against the other's arrow.
 */
export function PairRail({
  board,
  isPending,
  isError,
  onRetry,
}: {
  board: BoardResponse | undefined;
  isPending: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  const stages: StageCount[] = board?.stages ?? [
    { key: "investigating", label: "בתחקור", count: 0, share: null },
    { key: "resolved", label: "נפתר", count: 0, share: null },
  ];

  return (
    <section className="panel ops-pair" aria-label="מצב התקלות">
      {isError ? (
        <div className="panel__state panel__state--error" role="alert">
          <p>לא ניתן לטעון את מצב התקלות.</p>
          <button type="button" className="panel__retry" onClick={onRetry}>
            נסה שוב
          </button>
        </div>
      ) : (
        <ol className="ops-pair__flow">
          {stages.map((stage) => (
            <li
              key={stage.key}
              className="ops-pair__segment"
              data-status={stage.key}
              style={{ "--segment": STATUS_COLOURS[stage.key] } as CSSProperties}
            >
              <span className="ops-pair__count">{isPending ? "…" : stage.count}</span>
              {isPending ? null : (
                <span className="ops-pair__share">{formatShare(stage.share, 1)}</span>
              )}
              <span className="ops-pair__label">{stage.label}</span>
            </li>
          ))}
        </ol>
      )}
      <Outside board={board} />
    </section>
  );
}
