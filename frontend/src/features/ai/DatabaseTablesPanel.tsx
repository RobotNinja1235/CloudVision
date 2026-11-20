import { useId, useMemo, useState } from "react";

import type { DatabaseTables } from "@/types/sessions";

/**
 * The tables of CloudVision's own database, and how many rows each holds (2026-11-10, the owner).
 *
 * Names and counts only - no column, no row - so the list answers "how big is what I have" and nothing
 * else. Beside what is asked of ServiceNow, this is what the database holds because of it. A table
 * too large to count in a few seconds shows the planner's estimate, marked as one.
 */

type Order = "name" | "rows";

function count(value: number): string {
  return value.toLocaleString("he-IL");
}

export function DatabaseTablesPanel({ data }: { data: DatabaseTables }) {
  const [order, setOrder] = useState<Order>("name");
  const [filter, setFilter] = useState("");
  const filterId = useId();
  const needle = filter.trim().toLowerCase();
  const shown = useMemo(() => {
    const kept = needle
      ? data.tables.filter((table) => table.name.toLowerCase().includes(needle))
      : [...data.tables];
    if (order === "rows") {
      kept.sort((a, b) => (b.rows ?? -1) - (a.rows ?? -1) || a.name.localeCompare(b.name));
    }
    return kept;
  }, [data.tables, needle, order]);
  const shownRows = shown.reduce((sum, table) => sum + (table.rows ?? 0), 0);

  return (
    <section className="sn-dbtables" aria-label="טבלאות מהDB">
      <p className="sn-dbtables__lead">
        הטבלאות של מסד הנתונים של CloudVision ומספר הרשומות בכל אחת. רק שמות ומספרים, בלי עמודות
        ובלי תוכן.
      </p>
      <div className="sn-dbtables__bar">
        <span className="sn-dbtables__total" data-testid="db-total">
          {data.total_tables === 1 ? "טבלה אחת" : `${count(data.total_tables)} טבלאות`}
          {" · "}
          {data.total_rows === 1 ? "רשומה אחת" : `${count(data.total_rows)} רשומות`}
        </span>
        <label className="sn-dbtables__filter" htmlFor={filterId}>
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
        <span className="sn-dbtables__order" role="group" aria-label="סדר הרשימה">
          <button type="button" aria-pressed={order === "name"} onClick={() => setOrder("name")}>
            לפי שם
          </button>
          <button type="button" aria-pressed={order === "rows"} onClick={() => setOrder("rows")}>
            לפי כמות
          </button>
        </span>
      </div>
      {shown.length === 0 ? (
        <p className="sn-queries__state" role="note">
          אין טבלה בשם הזה.
        </p>
      ) : (
        <ul className="sn-dbtables__list">
          {shown.map((table) => (
            <li key={table.name} className="sn-dbtables__row">
              <code className="sn-dbtables__name" dir="ltr">
                {table.name}
              </code>
              {table.rows === null ? (
                <span className="sn-dbtables__rows sn-dbtables__rows--unknown">לא נספרה</span>
              ) : (
                <span
                  className={`sn-dbtables__rows${table.rows === 0 ? " sn-dbtables__rows--empty" : ""}`}
                  title={table.approximate ? "הערכה: הספירה המדויקת לקחה יותר מדי זמן" : undefined}
                >
                  <bdi dir="ltr">
                    {table.approximate ? "~" : ""}
                    {count(table.rows)}
                  </bdi>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {needle && shown.length > 0 ? (
        <p className="sn-dbtables__sub">
          {shown.length === 1 ? "טבלה אחת" : `${count(shown.length)} טבלאות`} מתאימות,{" "}
          {shownRows === 1 ? "רשומה אחת" : `${count(shownRows)} רשומות`}.
        </p>
      ) : null}
    </section>
  );
}
