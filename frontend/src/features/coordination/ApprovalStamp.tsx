import { useEffect, useRef } from "react";

import { useApprovalMutations } from "@/api/coordination";
import type { Approval } from "@/types/coordination";

import { fullDateTime } from "./calendar";
import { approvalLabel, formatInstant } from "./text";

/**
 * The coordination meeting's approval of an activity, drawn three ways.
 *
 * - **A mark on the card** - a small round stamp beside the title. It is a mark
 *   and not a colour: a card's colour says which team owns the activity, and an
 *   approval must not recolour it. The card's accessible name carries the same
 *   fact for a screen reader, so the stamp itself is decorative.
 * - **A chip in the record's header**, so the status is visible whatever the body
 *   has scrolled to.
 * - **The controls at the top of the record**, which is where the button is: the
 *   meeting opens an activity, agrees, and stamps it there. They are small - a
 *   button's worth of the corner, not a row of their own.
 *
 * What the stamp says comes from the server. An approval whose activity has been
 * rescheduled since is *stale* - the meeting agreed to a different plan - and the
 * page shows that as its own state ("approved for the earlier schedule") and offers
 * to approve again, rather than letting a green stamp go on vouching for a plan
 * nobody agreed to. Whether it is stale is the server's `plan_changed`; nothing
 * here compares two windows.
 *
 * The approval is CloudVision's own record. It is never written to ServiceNow.
 */

function CheckIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" focusable="false">
      <path
        d="M5.5 12.5l4.2 4.2L18.5 7.8"
        fill="none"
        stroke="currentColor"
        strokeWidth="3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** The small round mark that sits beside a card's title. */
export function ApprovalMark({ approval }: { approval: Approval }) {
  return (
    <span
      className={`coord-stamp${approval.plan_changed ? " coord-stamp--stale" : ""}`}
      title={approvalLabel(approval)}
      aria-hidden="true"
    >
      {approval.plan_changed ? "!" : <CheckIcon className="coord-stamp__icon" />}
    </span>
  );
}

/** The status in the record's header: a word, a glyph, and nothing to press. */
export function ApprovalChip({ approval }: { approval: Approval }) {
  return (
    <span
      className={`coord-approval-chip${approval.plan_changed ? " coord-approval-chip--stale" : ""}`}
    >
      {approval.plan_changed ? (
        <span className="coord-approval-chip__bang" aria-hidden="true">
          !
        </span>
      ) : (
        <CheckIcon className="coord-approval-chip__icon" />
      )}
      {approvalLabel(approval)}
    </span>
  );
}

/**
 * The approval's controls: the button that gives it and the one that takes it back.
 *
 * Small on purpose. The status is not said twice - the header's chip already says
 * "approved" - so what stands beside the buttons is only what the chip cannot say:
 * when the approval was given and, for an activity that has been rescheduled since,
 * the plan the meeting agreed to.
 */
export function ApprovalControls({
  sysId,
  approval,
  timeZone,
}: {
  sysId: string;
  approval: Approval | null;
  timeZone: string;
}) {
  const { approve, revoke } = useApprovalMutations(sysId);
  const busy = approve.isPending || revoke.isPending;
  const failed = approve.isError || revoke.isError;
  const bar = useRef<HTMLElement>(null);
  const awaitingResult = useRef(false);
  // Each press starts clean: a failure of the last one must not outlive a press
  // that has since succeeded, or sit beside the other button's answer.
  const press = (action: typeof approve) => {
    approve.reset();
    revoke.reset();
    awaitingResult.current = true;
    action.mutate(undefined, {
      onError: () => {
        awaitingResult.current = false;
      },
    });
  };
  // The button that was pressed is replaced by the other one - "approved" gives
  // way to "withdraw" - and a keyboard user's focus would fall to the page behind
  // the dialog. So when a press has changed what the controls say, focus stays
  // inside them, on the first button that is left.
  const standing = approval ? (approval.plan_changed ? "stale" : "approved") : "none";
  useEffect(() => {
    if (!awaitingResult.current) return;
    awaitingResult.current = false;
    const active = document.activeElement;
    if (!active || active === document.body || !bar.current?.contains(active)) {
      bar.current?.querySelector<HTMLElement>("button:not(:disabled)")?.focus();
    }
  }, [standing, approval?.approved_at]);

  const given = approval ? formatInstant(approval.approved_at, timeZone) : null;
  const plan =
    approval?.plan_changed && approval.planned_start && approval.planned_end
      ? `${fullDateTime(Date.parse(approval.planned_start), timeZone)} - ${fullDateTime(
          Date.parse(approval.planned_end),
          timeZone,
        )}`
      : null;

  return (
    <section
      ref={bar}
      className={`coord-approval coord-approval--${standing}`}
      aria-label="אישור בתיאום"
    >
      <div className="coord-approval__actions">
        {!approval || approval.plan_changed ? (
          <button
            type="button"
            className="coord-approval__button coord-approval__button--primary"
            disabled={busy}
            onClick={() => press(approve)}
          >
            <CheckIcon className="coord-approval__button-icon" />
            {approve.isPending ? "שומר…" : approval ? "אישור מחדש" : "מאושר"}
          </button>
        ) : null}
        {approval ? (
          <button
            type="button"
            className="coord-approval__button"
            disabled={busy}
            onClick={() => press(revoke)}
          >
            {revoke.isPending ? "שומר…" : "ביטול אישור"}
          </button>
        ) : null}
      </div>

      <div className="coord-approval__text" role="status">
        {approval ? (
          <>
            <p>
              {"אושרה בתיאום ב-"}
              <bdi dir="ltr">{given}</bdi>
            </p>
            {approval.plan_changed ? (
              <p className="coord-approval__warning">
                {"התזמון של הפעילות השתנה מאז האישור"}
                {plan ? (
                  <>
                    {". האישור ניתן לתזמון "}
                    <bdi dir="ltr" className="coord-approval__plan">
                      {plan}
                    </bdi>
                  </>
                ) : null}
                {"."}
              </p>
            ) : null}
          </>
        ) : (
          // Said to a screen reader; to everyone else the button says it.
          <p className="visually-hidden">הפעילות טרם אושרה בתיאום</p>
        )}
      </div>

      {failed ? (
        <p className="coord-approval__error" role="alert">
          שמירת האישור נכשלה. האישור לא השתנה; אפשר לנסות שוב.
        </p>
      ) : null}
    </section>
  );
}
