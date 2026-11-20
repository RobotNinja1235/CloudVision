import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useCoordinationActivities, useFilesWindow } from "@/api/coordination";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { markReturnToDialog } from "@/components/dialogReturn";
import { ActivityDialog } from "@/features/coordination/ActivityDialog";
import { ActivitySearch } from "@/features/coordination/ActivitySearch";
import { FilesWindowStatusLine } from "@/features/coordination/FilesWindowStatusLine";
import { BoardSpotlight } from "@/features/coordination/BoardSpotlight";
import { CoordinationToolbar } from "@/features/coordination/CoordinationToolbar";
import { DayGrid } from "@/features/coordination/DayGrid";
import { MonthCalendar } from "@/features/coordination/MonthCalendar";
import { TeamPaletteProvider } from "@/features/coordination/TeamPaletteProvider";
import { TeamTimeline } from "@/features/coordination/TeamTimeline";
import { useRecordPrefetch } from "@/features/coordination/useRecordPrefetch";
import { useOpenRecordLists } from "@/features/dashboards/recordListRegistry";
import { setRecordPaging, type RecordStepper } from "@/features/dashboards/recordSequence";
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
  // The header's search lists records of every kind; a row of that list opens its activity in the
  // list's own place, so this page does not draw it a second time (`?activity=` is shared).
  const openLists = useOpenRecordLists();
  // The search lives in the address bar too: a reload or Back keeps it, and it is still
  // there when an opened activity is closed.
  const searchQuery = params.get("q") ?? "";

  useEffect(() => {
    if (!valid) setParams(writeSelection(params, selection), { replace: true });
  }, [valid, params, selection, setParams]);

  const range = useMemo(() => (today ? visibleRange(selection, today) : null), [selection, today]);
  // The window the board shows: what the activities are loaded for.
  const windowRequest = useMemo(
    () =>
      range
        ? {
            startDate: range.startDate,
            endDateExclusive: range.endDateExclusive,
            timezone: timeZone,
          }
        : null,
    [range, timeZone],
  );
  const activities = useCoordinationActivities(windowRequest);
  // How current the files are, and for which dates: a read of PostgreSQL. The files themselves are
  // kept up to date by the synchronisation, so using a filter asks nothing of ServiceNow.
  const filesWindow = useFilesWindow();

  const changeSearch = (next: string) => {
    const updated = new URLSearchParams(params);
    if (next.trim()) updated.set("q", next);
    else updated.delete("q");
    // Typing is not a place to go back to: each pause would pad the history.
    setParams(updated, { replace: true });
  };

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
  // The records the reader came from by clicking a similar activity, most recent last:
  // what "back" returns to. Stepping with the arrows, or closing, starts over.
  const [trail, setTrail] = useState<string[]>([]);
  const openSimilar = (sysId: string) => {
    if (openSysId) setTrail((current) => [...current, openSysId]);
    openActivity(sysId);
  };
  const stepTo = (sysId: string) => {
    setTrail([]);
    openActivity(sysId);
  };
  const goBack = () => {
    const previous = trail[trail.length - 1];
    if (!previous) return;
    // The activity it returns to is put back where it was, without the entrance of a dialog opened afresh.
    markReturnToDialog();
    setTrail(trail.slice(0, -1));
    openActivity(previous);
  };
  const closeActivity = () => {
    setRecordPaging(false);
    setTrail([]);
    const next = new URLSearchParams(params);
    next.delete("activity");
    setParams(next);
  };

  const items = useMemo(() => activities.data?.items ?? [], [activities.data]);
  const loading = activities.isPending;
  const openSummary = items.find((item) => item.sys_id === openSysId) ?? null;
  // The order the dialog steps through: the board's activities by planned start, so
  // the arrows never leave the window that is on screen.
  const ordered = useMemo(
    () =>
      [...items].sort(
        (a, b) =>
          (a.planned_start ?? "").localeCompare(b.planned_start ?? "") ||
          (a.number ?? "").localeCompare(b.number ?? ""),
      ),
    [items],
  );
  const openIndex = ordered.findIndex((item) => item.sys_id === openSysId);
  // The arrows of the dialog: the board's activities in that order, one at a time.
  const stepper: RecordStepper | null =
    openIndex >= 0 && ordered.length > 1
      ? {
          position: `${openIndex + 1} / ${ordered.length}`,
          hasPrevious: openIndex > 0,
          hasNext: openIndex < ordered.length - 1,
          go: (direction) => {
            const target = ordered[openIndex + direction];
            if (!target) return;
            setRecordPaging(true);
            stepTo(target.sys_id);
          },
        }
      : null;
  // A dialog that is not open is not being stepped through: the next one opens the way it always has.
  useEffect(() => {
    if (!openSysId) setRecordPaging(false);
  }, [openSysId]);
  // The real current date: once the page has been open past midnight it is the
  // rolled-over one, not the day the relative weeks were counted from.
  const todayDate = rolledTo ?? today;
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
          isToday={
            todayDate !== null &&
            formatZonedDate(zonedDateAt(dayStart, timeZone)) === formatZonedDate(todayDate)
          }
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
          today={todayDate}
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
          today={todayDate}
        />
      );
    }
  }

  const issues = activities.data?.schedule_issues ?? [];
  const issueCount = activities.data?.schedule_issue_count ?? 0;
  // How far the meeting has got, counted from the activities the board is showing.
  const approved = items.filter((item) => item.approval).length;

  return (
    <TeamPaletteProvider teams={items.map((item) => item.team)}>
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

        <div className="coord-subbar">
          <div className="coord-subbar__start">
            <ActivitySearch
              query={searchQuery}
              onQueryChange={changeSearch}
              onOpen={openActivity}
              timeZone={timeZone}
            />
            <FilesWindowStatusLine window={filesWindow.data} range={range} timeZone={timeZone} />
          </div>
          {items.length > 0 && !loading ? (
            <p className="coord-progress">
              <span>{`אושרו ${approved} מתוך ${items.length} פעילויות`}</span>
              {preload.state === "loading" ? (
                <span className="coord-progress__loading">
                  {`· פרטי הפעילויות נטענים ברקע (${preload.loaded}/${preload.total})`}
                </span>
              ) : null}
              <span className="coord-progress__bar" aria-hidden="true">
                <span
                  className="coord-progress__fill"
                  style={{ width: `${Math.round((approved / items.length) * 100)}%` }}
                />
              </span>
            </p>
          ) : null}
        </div>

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

        {(activities.isError && !activities.data) || !board ? null : (
          <BoardSpotlight>{board}</BoardSpotlight>
        )}

        {activities.data?.as_of ? (
          <p className="coord-asof">
            {"נכון לסנכרון ServiceNow האחרון: "}
            <bdi dir="ltr">{fullDateTime(Date.parse(activities.data.as_of), timeZone)}</bdi>
          </p>
        ) : null}

        {openSysId && openLists === 0 ? (
          <ActivityDialog
            key={openSysId}
            sysId={openSysId}
            timeZone={timeZone}
            serviceNowBaseUrl={config.data?.servicenow_base_url ?? null}
            fallbackTitle={openSummary?.title ?? null}
            onClose={closeActivity}
            onOpenActivity={stepTo}
            onOpenSimilar={openSimilar}
            onBack={trail.length > 0 ? goBack : null}
            stepper={stepper}
          />
        ) : null}
      </main>
    </TeamPaletteProvider>
  );
}
