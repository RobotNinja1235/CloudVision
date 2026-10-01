import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useCoordinationActivities } from "@/api/coordination";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { ActivityDialog } from "@/features/coordination/ActivityDialog";
import { BoardSpotlight } from "@/features/coordination/BoardSpotlight";
import { CoordinationToolbar } from "@/features/coordination/CoordinationToolbar";
import { DayGrid } from "@/features/coordination/DayGrid";
import { MonthCalendar } from "@/features/coordination/MonthCalendar";
import { TeamTimeline } from "@/features/coordination/TeamTimeline";
import { useRecordPrefetch } from "@/features/coordination/useRecordPrefetch";
import {
  boardTitle,
  dayBoundaries,
  fullDateTime,
  stepCalendar,
  visibleRange,
} from "@/features/coordination/calendar";
import {
  clickPreset,
  clickView,
  parseSelection,
  sameSelection,
  selectDay,
  selectWeek,
  writeSelection,
  type CalendarView,
  type TimeSelection,
  type WeekOffset,
} from "@/features/coordination/selection";
import { formatZonedDate, zonedDateAt, type ZonedDate } from "@/features/time-range/zonedTime";

/**
 * Activity coordination - the planning board for the coordination meeting.
 *
 * **The selection lives in the address bar**, so Back and Forward move between
 * the ranges the meeting looked at, and a link opens the board where it was
 * left - including an open activity. A no-op click writes nothing, so history
 * is not padded with duplicate entries.
 *
 * **"Today" is captured once**, in the application zone, when the page opens.
 * The relative-week presets mean weeks relative to *that* day, so a board left
 * open past midnight on Saturday does not silently slide to a different set of
 * weeks under the meeting. When the date does roll over, the page offers to
 * move the presets forward rather than doing it unasked.
 *
 * **Loading never shows old cards under a new title.** Each window is its own
 * query; while a new window loads the board keeps the new dates' grid and draws
 * a skeleton, and a slow answer for the previous window lands in its own cache
 * entry instead of on screen.
 *
 * **Every record is loaded behind the board.** Once a filter has put activities on
 * the board, their records - form fields, files, related tables - are fetched in the
 * background, twenty to a request, earliest first. Clicking a card then opens a
 * record that is already here.
 */

function useToday(timeZone: string, ready: boolean) {
  const [today, setToday] = useState<ZonedDate | null>(null);
  const [rolledTo, setRolledTo] = useState<ZonedDate | null>(null);

  useEffect(() => {
    if (ready && today === null) setToday(zonedDateAt(Date.now(), timeZone));
  }, [ready, today, timeZone]);

  useEffect(() => {
    if (today === null) return;
    const check = () => {
      const now = zonedDateAt(Date.now(), timeZone);
      setRolledTo(formatZonedDate(now) === formatZonedDate(today) ? null : now);
    };
    const timer = window.setInterval(check, 60_000);
    return () => window.clearInterval(timer);
  }, [today, timeZone]);

  const applyRollover = () => {
    if (rolledTo) {
      setToday(rolledTo);
      setRolledTo(null);
    }
  };
  return { today, rolledTo, applyRollover };
}

export function ActivityCoordinationPage() {
  const config = useUiConfig();
  const timeZone = config.data?.timezone ?? FALLBACK_TIMEZONE;
  // Wait for the application zone before capturing "today": a day computed in
  // the fallback zone and then kept would be the wrong day for the rest of the
  // session wherever the two zones disagree.
  const { today, rolledTo, applyRollover } = useToday(timeZone, !config.isPending);

  const [params, setParams] = useSearchParams();
  const { selection, valid } = parseSelection(params);
  const openSysId = params.get("activity");

  useEffect(() => {
    if (!valid) setParams(writeSelection(params, selection), { replace: true });
  }, [valid, params, selection, setParams]);

  const range = useMemo(() => (today ? visibleRange(selection, today) : null), [selection, today]);
  const activities = useCoordinationActivities(
    range
      ? { startDate: range.startDate, endDateExclusive: range.endDateExclusive, timezone: timeZone }
      : null,
  );

  const select = (next: TimeSelection) => {
    if (sameSelection(next, selection)) return;
    setParams(writeSelection(params, next));
  };
  const todayText = today ? formatZonedDate(today) : "";
  const onPreset = (week: WeekOffset) => select(clickPreset(selection, week));
  const onView = (view: CalendarView) => select(clickView(view, todayText));
  const onStep = (direction: -1 | 1) => select(stepCalendar(selection, direction));
  const onSelectWeek = (week: WeekOffset) => select(selectWeek(week));
  const onSelectDay = (date: ZonedDate) => select(selectDay(formatZonedDate(date)));

  const openActivity = (sysId: string) => {
    const next = new URLSearchParams(params);
    next.set("activity", sysId);
    setParams(next);
  };
  const closeActivity = () => {
    const next = new URLSearchParams(params);
    next.delete("activity");
    setParams(next);
  };

  const items = activities.data?.items ?? [];
  const loading = activities.isPending;
  const openSummary = items.find((item) => item.sys_id === openSysId) ?? null;
  // As soon as the board has its activities, every record is loaded behind it, so
  // that opening one finds it already here.
  const preload = useRecordPrefetch(items);

  let board: React.ReactNode = null;
  if (range) {
    if (selection.kind === "calendar" && selection.view === "day") {
      const [dayStart, dayEnd] = dayBoundaries(range.dates, timeZone) as [number, number];
      board = (
        <DayGrid
          dayStart={dayStart}
          dayEnd={dayEnd}
          activities={items}
          timeZone={timeZone}
          onOpen={openActivity}
          selectedSysId={openSysId}
          loading={loading}
        />
      );
    } else if (selection.kind === "calendar" && selection.view === "month") {
      board = (
        <MonthCalendar
          range={range}
          activities={items}
          timeZone={timeZone}
          onOpen={openActivity}
          selectedSysId={openSysId}
          loading={loading}
        />
      );
    } else {
      board = (
        <TeamTimeline
          range={range}
          activities={items}
          timeZone={timeZone}
          onOpen={openActivity}
          showWeekGroups={selection.kind === "presets" && range.weeks.length > 1}
          selectedSysId={openSysId}
          loading={loading}
          onSelectWeek={onSelectWeek}
          onSelectDay={onSelectDay}
        />
      );
    }
  }

  const issues = activities.data?.schedule_issues ?? [];
  const issueCount = activities.data?.schedule_issue_count ?? 0;
  // How far the meeting has got, counted from the activities the board is
  // showing. An approval whose activity was rescheduled since is counted on its
  // own: the meeting did not agree to the plan the activity now has.
  const approved = items.filter((item) => item.approval && !item.approval.plan_changed).length;
  const outdated = items.filter((item) => item.approval?.plan_changed).length;

  return (
    <main className="coord-page" aria-labelledby="coordination-title">
      <h1 id="coordination-title" className="visually-hidden">
        תיאום פעילויות
      </h1>

      {range ? (
        <CoordinationToolbar
          selection={selection}
          title={boardTitle(selection, range)}
          today={todayText}
          onPreset={onPreset}
          onView={onView}
          onStep={onStep}
        />
      ) : (
        <div className="coord-toolbar coord-toolbar--loading" role="status">
          <span className="visually-hidden">טוען…</span>
          <span className="skeleton coord-skeleton-toolbar" />
        </div>
      )}

      <div className="coord-notices">
        {rolledTo && selection.kind === "presets" ? (
          <div className="coord-notice" role="status">
            <span>התאריך התחלף. השבועות היחסיים עדיין מחושבים מהיום שבו נפתח הלוח.</span>
            <button type="button" className="coord-link-button" onClick={applyRollover}>
              עדכון לפי התאריך החדש
            </button>
          </div>
        ) : null}
        {activities.isError ? (
          <div className="coord-notice coord-notice--error" role="alert">
            <span>טעינת הפעילויות נכשלה</span>
            <button
              type="button"
              className="coord-link-button"
              onClick={() => void activities.refetch()}
            >
              נסה שוב
            </button>
          </div>
        ) : null}
        {activities.data?.coverage === "partial" ? (
          <div className="coord-notice coord-notice--warn" role="status">
            {`מוצגים נתונים חלקיים: ${items.length} מתוך ${activities.data.total} פעילויות בטווח.`}
          </div>
        ) : null}
        {issueCount > 0 ? (
          <details className="coord-notice coord-notice--warn">
            <summary>{`לחלק מהפעילויות חסר תזמון תקין (${issueCount})`}</summary>
            <ul>
              {issues.map((issue) => (
                <li key={issue.sys_id}>
                  <bdi dir="ltr">{issue.number ?? issue.sys_id}</bdi>
                  {` · ${issue.title ?? ""} · `}
                  {issue.problem === "missing"
                    ? "חסר מועד התחלה או סיום"
                    : "מועד הסיום אינו אחרי מועד ההתחלה"}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>

      {items.length > 0 && !loading ? (
        <p className="coord-progress">
          <span className="coord-progress__bar" aria-hidden="true">
            <span
              className="coord-progress__fill"
              style={{ width: `${Math.round((approved / items.length) * 100)}%` }}
            />
          </span>
          <span>{`אושרו ${approved} מתוך ${items.length} פעילויות`}</span>
          {outdated > 0 ? (
            <span className="coord-progress__outdated">
              {outdated === 1
                ? "· פעילות אחת אושרה לתזמון קודם"
                : `· ${outdated} פעילויות אושרו לתזמון קודם`}
            </span>
          ) : null}
          {preload.state === "loading" ? (
            <span className="coord-progress__loading">
              {`· פרטי הפעילויות נטענים ברקע (${preload.loaded}/${preload.total})`}
            </span>
          ) : null}
        </p>
      ) : null}

      {(activities.isError && !activities.data) || !board ? null : (
        <BoardSpotlight>{board}</BoardSpotlight>
      )}

      {activities.data?.as_of ? (
        <p className="coord-asof">
          {"נכון לסנכרון ServiceNow האחרון: "}
          <bdi dir="ltr">{fullDateTime(Date.parse(activities.data.as_of), timeZone)}</bdi>
        </p>
      ) : null}

      {openSysId ? (
        <ActivityDialog
          key={openSysId}
          sysId={openSysId}
          timeZone={timeZone}
          serviceNowBaseUrl={config.data?.servicenow_base_url ?? null}
          fallbackTitle={openSummary?.title ?? null}
          onClose={closeActivity}
        />
      ) : null}
    </main>
  );
}
