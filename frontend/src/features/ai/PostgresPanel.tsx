import { Fragment, useId, useMemo, useState } from "react";

import { useAppTimeZone } from "@/api/uiConfig";
import type { PostgresFamily, PostgresOverview, PostgresTable } from "@/types/sessions";

import { shortVersion, sizeText } from "./postgresWords";
import { formatWhen } from "./queriesFormat";
import { ChevronIcon } from "./queriesKit";

/**
 * The "Postgres DB" category of the sources window (the owner, 2026-11-21): CloudVision's own
 * database, where everything the other sources bring is kept.
 *
 * What it answers is "how big is what I have, what is it, and is it looked after": the server (its
 * version, how large the database is, how many sessions are open, which extensions it has), how the
 * room is shared between the families of tables, and for every table its rows, what they weigh, what
 * its indexes weigh, and when it was last vacuumed and analysed. No column and no value: nothing here
 * reveals what a table holds.
 *
 * Drawn from the page's tokens only, so the dark theme answers for it without a rule of its own.
 */

type Order = "name" | "rows" | "size";

/** Families in the order they are listed, with the words and the one of six hues each is drawn in. */
const FAMILIES: Record<PostgresFamily, { label: string; hue: number; hint: string }> = {
  servicenow_mirror: {
    label: "ServiceNow: רשומות שנמשכו",
    hue: 1,
    hint: "טיקטים, בקשות, תקלות ופעילויות כפי שהן ב־ServiceNow",
  },
  servicenow_sync: {
    label: "ServiceNow: ניהול הסנכרון",
    hue: 1,
    hint: "מה נשאל, מתי ומאיפה להמשיך",
  },
  activity: {
    label: "פירוט הפעילויות",
    hue: 2,
    hint: "הטבלאות והקבצים שתלויים בפעילות",
  },
  derived: {
    label: "נתונים נגזרים",
    hue: 3,
    hint: "מהות, SLA ותגובה ראשונה: מה ש־CloudVision חישב בעצמו",
  },
  search_ai: {
    label: "חיפוש ו־AI",
    hue: 4,
    hint: "האינדקס לחיפוש, השיחות והידע",
  },
  whatsapp: { label: "WhatsApp", hue: 6, hint: "הודעות וקבוצות שיחה" },
  dci: { label: "DCI ו־Grafana", hue: 6, hint: "אתרים, קווים, תצפיות ומה ש־Grafana החזיר" },
  organization: { label: "ארגון ולקוחות", hue: 5, hint: "צוותים, אנשים, לקוחות ומערכות" },
  system: { label: "מערכת", hue: 5, hint: "גרסת הסכמה ונוכחות" },
  other: { label: "אחר", hue: 5, hint: "טבלה שאין לה שיוך" },
};

const FAMILY_ORDER = Object.keys(FAMILIES) as PostgresFamily[];

function count(value: number): string {
  return value.toLocaleString("he-IL");
}

function percent(part: number, whole: number): number {
  return whole > 0 ? Math.round((part / whole) * 1000) / 10 : 0;
}

/** A name with a place to break after each underscore: a long one wraps at a word, not inside one. */
function Breakable({ text }: { text: string }) {
  const parts = text.split("_");
  return (
    <bdi dir="ltr">
      {parts.map((part, index) => (
        <Fragment key={index}>
          {part}
          {index < parts.length - 1 ? (
            <>
              _<wbr />
            </>
          ) : null}
        </Fragment>
      ))}
    </bdi>
  );
}

function Stat({
  label,
  value,
  hint,
  testId,
  identifier = false,
}: {
  label: string;
  value: React.ReactNode;
  hint?: React.ReactNode;
  testId?: string;
  /** The value is a name (the database, a migration), not a figure: set in the monospace, and it wraps. */
  identifier?: boolean;
}) {
  return (
    <div className="pg-stat" data-testid={testId}>
      <span className="pg-stat__label">{label}</span>
      <span className={identifier ? "pg-stat__value pg-stat__value--id" : "pg-stat__value"}>
        {value}
      </span>
      {hint ? <span className="pg-stat__hint">{hint}</span> : null}
    </div>
  );
}

interface FamilyTotal {
  family: PostgresFamily;
  tables: number;
  rows: number;
  bytes: number;
}

function TableRow({
  table,
  biggest,
  whole,
  open,
  onToggle,
  timeZone,
}: {
  table: PostgresTable;
  biggest: number;
  /** What every table takes together, for the share this one is. */
  whole: number;
  open: boolean;
  onToggle: () => void;
  timeZone: string;
}) {
  const detailId = useId();
  const family = FAMILIES[table.family] ?? FAMILIES.other;
  const width = biggest > 0 ? Math.max(1.5, (table.total_bytes / biggest) * 100) : 0;
  const vacuumed = formatWhen(table.last_vacuum, timeZone)?.short;
  const analysed = formatWhen(table.last_analyze, timeZone)?.short;
  return (
    <li
      className={`pg-row pg-row--${family.hue}`}
      data-table={table.name}
      data-family={table.family}
    >
      <button
        type="button"
        className="pg-row__main"
        aria-expanded={open}
        aria-controls={detailId}
        onClick={onToggle}
      >
        <span className="pg-row__name">
          <ChevronIcon className="pg-row__chevron" />
          <code dir="ltr">{table.name}</code>
          <span className="pg-chip" data-hue={family.hue}>
            {family.label}
          </span>
        </span>
        <span className="pg-row__rows">
          {table.rows === null ? (
            <span className="pg-row__unknown">לא נספרה</span>
          ) : (
            <bdi
              dir="ltr"
              className={table.rows === 0 ? "pg-row__empty" : undefined}
              title={table.approximate ? "הערכה: הספירה המדויקת לקחה יותר מדי זמן" : undefined}
            >
              {table.approximate ? "~" : ""}
              {count(table.rows)}
            </bdi>
          )}
        </span>
        <span className="pg-row__size">
          <bdi dir="ltr">{sizeText(table.total_bytes)}</bdi>
          <span className="pg-row__bar" aria-hidden="true">
            <span className="pg-row__fill" style={{ width: `${width}%` }} />
          </span>
        </span>
      </button>
      {open ? (
        <dl id={detailId} className="pg-row__detail">
          <div>
            <dt>נתונים</dt>
            <dd>
              <bdi dir="ltr">{sizeText(table.heap_bytes)}</bdi>
            </dd>
          </div>
          <div>
            <dt>אינדקסים</dt>
            <dd>
              <bdi dir="ltr">{sizeText(table.index_bytes)}</bdi>
              <span className="pg-row__sub">
                {table.indexes === 1 ? "אחד" : count(table.indexes)}
              </span>
            </dd>
          </div>
          <div>
            <dt>ערכים גדולים</dt>
            <dd>
              <bdi dir="ltr">{sizeText(table.toast_bytes)}</bdi>
            </dd>
          </div>
          <div>
            <dt>עמודות</dt>
            <dd>
              <bdi dir="ltr">{count(table.columns)}</bdi>
            </dd>
          </div>
          <div>
            <dt>שורות שנמחקו ולא פונו</dt>
            <dd>
              <bdi dir="ltr">{table.dead_rows === null ? "—" : count(table.dead_rows)}</bdi>
            </dd>
          </div>
          <div>
            <dt>ניקוי אחרון</dt>
            <dd>{vacuumed ? <bdi dir="ltr">{vacuumed}</bdi> : "עוד לא"}</dd>
          </div>
          <div>
            <dt>סטטיסטיקה עודכנה</dt>
            <dd>{analysed ? <bdi dir="ltr">{analysed}</bdi> : "עוד לא"}</dd>
          </div>
          <div>
            <dt>חלק ממה שהטבלאות תופסות</dt>
            <dd>
              <bdi dir="ltr">{percent(table.total_bytes, whole)}%</bdi>
            </dd>
          </div>
          {table.comment ? (
            <div className="pg-row__comment">
              <dt>הערה</dt>
              <dd>{table.comment}</dd>
            </div>
          ) : null}
        </dl>
      ) : null}
    </li>
  );
}

export function PostgresPanel({ data }: { data: PostgresOverview }) {
  const timeZone = useAppTimeZone();
  const filterId = useId();
  const [order, setOrder] = useState<Order>("size");
  const [filter, setFilter] = useState("");
  const [family, setFamily] = useState<PostgresFamily | null>(null);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const needle = filter.trim().toLowerCase();

  const totals = useMemo<FamilyTotal[]>(() => {
    const by = new Map<PostgresFamily, FamilyTotal>();
    for (const table of data.tables) {
      const found = by.get(table.family) ?? {
        family: table.family,
        tables: 0,
        rows: 0,
        bytes: 0,
      };
      found.tables += 1;
      found.rows += table.rows ?? 0;
      found.bytes += table.total_bytes;
      by.set(table.family, found);
    }
    return FAMILY_ORDER.flatMap((name) => {
      const found = by.get(name);
      return found ? [found] : [];
    });
  }, [data.tables]);

  const shown = useMemo(() => {
    const kept = data.tables.filter(
      (table) =>
        (family === null || table.family === family) &&
        (needle === "" || table.name.toLowerCase().includes(needle)),
    );
    if (order === "rows") {
      kept.sort((a, b) => (b.rows ?? -1) - (a.rows ?? -1) || a.name.localeCompare(b.name));
    } else if (order === "size") {
      kept.sort((a, b) => b.total_bytes - a.total_bytes || a.name.localeCompare(b.name));
    } else {
      kept.sort((a, b) => a.name.localeCompare(b.name));
    }
    return kept;
  }, [data.tables, family, needle, order]);

  const biggest = useMemo(
    () => data.tables.reduce((most, table) => Math.max(most, table.total_bytes), 0),
    [data.tables],
  );
  const shownBytes = shown.reduce((sum, table) => sum + table.total_bytes, 0);
  const shownRows = shown.reduce((sum, table) => sum + (table.rows ?? 0), 0);
  const filtered = family !== null || needle !== "";
  const started = formatWhen(data.started_at, timeZone)?.short;
  const dataBytes = Math.max(0, data.tables_bytes - data.index_bytes);

  function toggle(name: string) {
    setOpen((current) => {
      const next = new Set(current);
      if (next.has(name)) {
        next.delete(name);
      } else {
        next.add(name);
      }
      return next;
    });
  }

  return (
    <section className="pg" aria-label="Postgres DB">
      <div className="pg-stats">
        <Stat
          label="מסד הנתונים"
          value={<Breakable text={data.database} />}
          identifier
          hint={
            <>
              PostgreSQL{" "}
              <bdi dir="ltr" title={data.server_version || undefined}>
                {shortVersion(data.server_version) || "?"}
              </bdi>
            </>
          }
          testId="pg-database"
        />
        <Stat
          label="גודל על הדיסק"
          value={<bdi dir="ltr">{sizeText(data.size_bytes)}</bdi>}
          hint={
            <>
              נתונים <bdi dir="ltr">{sizeText(dataBytes)}</bdi> · אינדקסים{" "}
              <bdi dir="ltr">{sizeText(data.index_bytes)}</bdi>
            </>
          }
          testId="pg-size"
        />
        <Stat
          label="טבלאות ורשומות"
          value={
            <span data-testid="pg-total">
              {data.total_tables === 1 ? "טבלה אחת" : `${count(data.total_tables)} טבלאות`}
              {" · "}
              {data.total_rows === 1 ? "רשומה אחת" : `${count(data.total_rows)} רשומות`}
            </span>
          }
          hint="מניין מדויק; טבלה גדולה מאוד נספרת בהערכה"
        />
        <Stat
          label="חיבורים פתוחים"
          value={
            <bdi dir="ltr">
              {count(data.connections)}
              {data.max_connections !== null ? ` / ${count(data.max_connections)}` : ""}
            </bdi>
          }
          hint={started ? <>פעיל מאז {started}</> : undefined}
        />
        <Stat
          label="גרסת הסכמה"
          value={data.migration ? <Breakable text={data.migration} /> : "—"}
          identifier
          hint={
            data.extensions.length > 0 ? (
              <span className="pg-ext">
                {data.extensions.map((item) => (
                  <span key={item.name} className="pg-chip pg-chip--plain" dir="ltr">
                    {item.name} {item.version}
                  </span>
                ))}
              </span>
            ) : undefined
          }
        />
      </div>

      <div className="pg-share" role="group" aria-label="חלוקת המקום לפי סוג">
        <div className="pg-share__bar" aria-hidden="true">
          {totals
            .filter((item) => item.bytes > 0)
            .map((item) => (
              <span
                key={item.family}
                className={`pg-share__part pg-share__part--${FAMILIES[item.family].hue}`}
                style={{ width: `${percent(item.bytes, data.tables_bytes)}%` }}
              />
            ))}
        </div>
        <ul className="pg-share__legend">
          {totals.map((item) => {
            const info = FAMILIES[item.family];
            const pressed = family === item.family;
            return (
              <li key={item.family}>
                <button
                  type="button"
                  className={`pg-share__item pg-share__item--${info.hue}`}
                  aria-pressed={pressed}
                  title={info.hint}
                  onClick={() => setFamily(pressed ? null : item.family)}
                >
                  <span className="pg-share__dot" aria-hidden="true" />
                  <span className="pg-share__name">{info.label}</span>
                  <span className="pg-share__figures">
                    <bdi dir="ltr">{sizeText(item.bytes)}</bdi>
                    <span className="pg-share__sub">
                      {item.tables === 1 ? "טבלה אחת" : `${count(item.tables)} טבלאות`}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>

      <div className="pg-bar">
        <label className="pg-filter" htmlFor={filterId}>
          <span className="visually-hidden">סינון לפי שם טבלה</span>
          <input
            id={filterId}
            type="search"
            dir="ltr"
            placeholder="סינון לפי שם"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        </label>
        <span className="pg-order" role="group" aria-label="סדר הרשימה">
          <button type="button" aria-pressed={order === "size"} onClick={() => setOrder("size")}>
            לפי גודל
          </button>
          <button type="button" aria-pressed={order === "rows"} onClick={() => setOrder("rows")}>
            לפי כמות
          </button>
          <button type="button" aria-pressed={order === "name"} onClick={() => setOrder("name")}>
            לפי שם
          </button>
        </span>
        {filtered ? (
          <button
            type="button"
            className="pg-clear"
            onClick={() => {
              setFamily(null);
              setFilter("");
            }}
          >
            ניקוי הסינון
          </button>
        ) : null}
      </div>

      {shown.length === 0 ? (
        <p className="sn-queries__state" role="note">
          אין טבלה שמתאימה לסינון.
        </p>
      ) : (
        <>
          <div className="pg-head" aria-hidden="true">
            <span>טבלה</span>
            <span>רשומות</span>
            <span>גודל</span>
          </div>
          <ul className="pg-list">
            {shown.map((table) => (
              <TableRow
                key={table.name}
                table={table}
                biggest={biggest}
                whole={data.tables_bytes}
                open={open.has(table.name)}
                onToggle={() => toggle(table.name)}
                timeZone={timeZone}
              />
            ))}
          </ul>
        </>
      )}
      {filtered && shown.length > 0 ? (
        <p className="pg-sub">
          {shown.length === 1 ? "טבלה אחת" : `${count(shown.length)} טבלאות`} מתאימות,{" "}
          {shownRows === 1 ? "רשומה אחת" : `${count(shownRows)} רשומות`}
          {", "}
          <bdi dir="ltr">{sizeText(shownBytes)}</bdi>
          {" - "}
          <bdi dir="ltr">{percent(shownBytes, data.tables_bytes)}%</bdi> ממה שהטבלאות תופסות.
        </p>
      ) : null}
    </section>
  );
}
