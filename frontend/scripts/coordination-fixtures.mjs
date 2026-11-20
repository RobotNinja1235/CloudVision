/**
 * Synthetic data for the Phase 18 screenshot review.
 *
 * Every record here is invented: team names, titles and people follow the
 * reference pictures, not any company data, so the captures can be kept and
 * compared without exposing anything. Nothing in the application imports this
 * file - it is served only by `capture-coordination.mjs`, which answers the
 * page's API requests inside the browser it drives. The production path never
 * sees a fixture.
 *
 * The clock is frozen at 3 September 2026 12:00 in Israel, so "next week" is
 * Sunday 6 to Saturday 12 September - the corrected dates for the reference,
 * whose own header put 7 September (a Monday) under Sunday.
 */

export const FROZEN_NOW = Date.UTC(2026, 8, 3, 9, 0, 0);

let serial = 0;
const sysId = () => (++serial).toString(16).padStart(32, "a");

/** Local Israel wall time (UTC+3 all of September 2026) to an ISO instant. */
function il(day, time, month = 9) {
  const [h, m] = time.split(":").map(Number);
  return new Date(Date.UTC(2026, month - 1, day, h - 3, m)).toISOString();
}

function act(team, title, startDay, startTime, endDay, endTime, month = 9, endMonth = month) {
  const id = sysId();
  return {
    sys_id: id,
    number: `CHG00${String(30000 + serial).padStart(5, "0")}`,
    title,
    team,
    service: null,
    planned_start: il(startDay, startTime, month),
    planned_end: il(endDay, endTime, endMonth),
    u_state: -3,
    state_label: "ממתין לביצוע",
    u_type: 0,
    type_label: "תיאום פעילות יחידתי",
    change_type: null,
    updated_at: null,
  };
}

/** The specification's dense Tuesday, FX-01 .. FX-12, on 8 September. */
const DENSE_TUESDAY = [
  act("Databases", "MongoDB Upgrade", 8, "07:00", 8, "19:00"),
  act("Databases", "PostgreSQL Upgrade", 8, "10:00", 8, "16:00"),
  act("Databases", "Redis Maintenance", 8, "11:30", 8, "14:15"),
  act("Cloud Platform", "Cloud Migration - Phase 2", 8, "08:00", 13, "18:00"),
  act("Network", "Network Refresh - Core", 8, "08:15", 8, "14:00"),
  act("Security", "Security Patching - Web Servers", 8, "10:20", 8, "16:10"),
  act("Infrastructure", "DR Test - Site B", 8, "08:30", 8, "12:45"),
  act("Applications", "Team Workshop", 8, "13:00", 8, "17:00"),
  act("DR & Backup", "Backup Validation", 8, "01:00", 8, "06:00"),
  act("Maintenance", "Certificate Renewal", 8, "09:10", 8, "18:40"),
  act("Other", "Vendor Meeting", 8, "11:00", 8, "12:00"),
  act("Projects", "New Region Deployment", 8, "10:40", 8, "16:30"),
];

export const CLOUD_MIGRATION = DENSE_TUESDAY[3];

const REST_OF_SEPTEMBER = [
  // Around the first week, including one that began before it.
  act("Projects", "Capacity Review", 3, "09:00", 7, "15:00"),
  act("DR & Backup", "Backup Validation", 2, "01:00", 2, "06:00"),
  act("Security", "Security Review", 3, "10:00", 3, "14:00"),
  act("Infrastructure", "DR Test - Site B", 3, "14:00", 3, "18:00"),
  act("Cloud Platform", "Platform Optimization", 4, "09:00", 4, "17:00"),
  // Next week, 6 - 12 September.
  act("Network", "FW Upgrade", 6, "08:00", 6, "17:00"),
  act("Applications", "Service Validation", 6, "10:00", 6, "15:00"),
  act("Security", "Security Review", 7, "09:00", 7, "13:00"),
  act("Projects", "Compliance Audit", 7, "08:00", 7, "15:00"),
  act("Cloud Platform", "Kubernetes Upgrade", 9, "10:00", 9, "16:00"),
  act("Databases", "Database Maintenance - Core", 9, "22:00", 11, "08:00"),
  act("Network", "Network Maintenance", 9, "21:00", 12, "06:00"),
  act("Infrastructure", "Hardware Replacement", 9, "08:00", 9, "18:00"),
  act("Applications", "Application Deployment", 9, "22:00", 10, "04:00"),
  act("Maintenance", "Tech Refresh", 9, "09:00", 9, "17:00"),
  act("Cloud Platform", "Platform Optimization", 10, "09:00", 10, "17:00"),
  act("DR & Backup", "DR Exercise - Full", 10, "08:00", 10, "20:00"),
  act("Other", "Planning", 10, "14:00", 10, "16:00"),
  act("Maintenance", "Weekend Patch Window", 11, "22:00", 12, "06:00"),
  // Week +2, 13 - 19 September.
  act("Cloud Platform", "Platform Optimization", 14, "09:00", 17, "17:00"),
  act("Databases", "Storage Expansion - Cluster 3", 14, "08:00", 18, "18:00"),
  act("Network", "Network Maintenance", 15, "21:00", 18, "06:00"),
  act("Security", "Security Patching - Web Servers", 16, "10:00", 18, "16:00"),
  act("Infrastructure", "New Region Deployment", 17, "10:00", 19, "16:00"),
  act("Applications", "Application Deployment", 15, "22:00", 17, "04:00"),
  act("Applications", "Performance Test", 19, "09:00", 20, "18:00"),
  act("DR & Backup", "Backup System Upgrade", 16, "22:00", 18, "06:00"),
  act("Maintenance", "Tech Refresh", 14, "09:00", 17, "17:00"),
  act("Projects", "Compliance Audit", 18, "08:00", 20, "15:00"),
  act("Other", "Vendor Meeting", 19, "11:00", 20, "12:00"),
  // Week +3, 20 - 26 September.
  act("Cloud Platform", "Monitoring Enhancements", 21, "08:00", 24, "18:00"),
  act("Cloud Platform", "Kubernetes Upgrade", 25, "09:00", 26, "17:00"),
  act("Databases", "PostgreSQL Migration", 21, "07:00", 22, "19:00"),
  act("Databases", "MongoDB Upgrade", 23, "10:00", 27, "16:00"),
  act("Network", "FW Upgrade", 22, "08:00", 24, "17:00"),
  act("Security", "Security Review", 21, "09:00", 22, "13:00"),
  act("Security", "Vulnerability Assessment", 24, "08:00", 26, "18:00"),
  act("Infrastructure", "Hardware Replacement", 21, "08:00", 23, "18:00"),
  act("Infrastructure", "DR Test - Site B", 25, "08:00", 26, "12:00"),
  act("Applications", "Service Validation", 22, "10:00", 24, "15:00"),
  act("Applications", "Team Workshop", 26, "13:00", 27, "17:00"),
  act("DR & Backup", "Backup Validation", 21, "01:00", 22, "06:00"),
  act("DR & Backup", "DR Exercise - Full", 24, "08:00", 26, "20:00"),
  act("Maintenance", "System Decommission", 21, "10:00", 25, "16:00"),
  act("Projects", "Cloud Strategy Workshop", 23, "08:00", 24, "13:00"),
  act("Other", "Executive Review", 25, "10:00", 26, "12:00"),
  // End of the month.
  act("Security", "Security Patching - Web Servers", 28, "09:00", 28, "16:00"),
  act("Maintenance", "Certificate Renewal", 29, "08:00", 29, "18:00"),
  act("Projects", "Quarter Planning", 30, "09:00", 2, "12:00", 9, 10),
];

export const SEPTEMBER = [...DENSE_TUESDAY, ...REST_OF_SEPTEMBER];

const TEAMS = [
  "Cloud Platform",
  "Databases",
  "Network",
  "Security",
  "Infrastructure",
  "Applications",
  "DR & Backup",
  "Maintenance",
  "Projects",
  "Other",
];

/** Ten activities running at exactly the same time - not merely on one day. */
export const TEN_AT_ONCE = TEAMS.map((team, i) =>
  act(team, `Parallel Change ${i + 1}`, 8, "09:00", 8, "12:00"),
);

export function windowResponse(items, startDate, endDateExclusive) {
  const start = Date.parse(`${startDate}T00:00:00+03:00`);
  const end = Date.parse(`${endDateExclusive}T00:00:00+03:00`);
  const inside = items.filter(
    (a) => Date.parse(a.planned_start) < end && Date.parse(a.planned_end) > start,
  );
  return {
    window: {
      start_date: startDate,
      end_date_exclusive: endDateExclusive,
      timezone: "Asia/Jerusalem",
      start: new Date(start).toISOString(),
      end: new Date(end).toISOString(),
    },
    items: inside,
    total: inside.length,
    coverage: "complete",
    excluded_states: [4],
    schedule_issues: [],
    schedule_issue_count: 0,
    as_of: "2026-09-03T08:50:00Z",
  };
}

const f = (name, label, kind, value, display = value) => ({ name, label, kind, value, display });

/** The six related tables of a record: how each is named, and how it is laid out. */
const SECTION_DEFS = [
  [
    "participants",
    "u_list_activity_promotions",
    "משתתפי הפעילות",
    "ListActivityPromotions",
    "full",
  ],
  [
    "preparations",
    "u_preliminary_actions_preparations",
    "פעולות מקדימות והכנות",
    "Preliminary actions - preparations",
    "full",
  ],
  ["execution", "u_perform_change", "שלבי ביצוע הפעילות", "perform changes", "full"],
  ["rollback", "u_roll_back", "שלבי חזרה לאחור", "Roll Backs", "full"],
  ["rollback_total", "u_total_roll_back", "סהכ זמן חזרה לאחור", "total roll backs", "attached"],
  ["risk", "u_risk_management", "ניהול סיכונים", "risk managements", "full"],
];

/**
 * One activity's record, as `GET /activity-coordination/activities/{id}` and
 * `GET /activity-coordination/records` answer it: the ten form fields the owner
 * named with the instance's own labels, the nature (made by the classifier, not
 * ServiceNow), the check for similar activities, the files, and the six related
 * tables with their first rows.
 */
export function recordResponse(activity) {
  // The duration is always the gap between the two dates.
  const duration = Math.round(
    (Date.parse(activity.planned_end) - Date.parse(activity.planned_start)) / 1000,
  );
  return {
    summary: {
      sys_id: activity.sys_id,
      number: "CHG0030061",
      title: activity.title,
      team: activity.team,
      service: "Cloud Migration",
      planned_start: activity.planned_start,
      planned_end: activity.planned_end,
      u_state: -3,
      state_label: "ממתין לביצוע",
      u_type: 0,
      type_label: "תיאום פעילות יחידתי",
      planned_duration_seconds: duration,
      actual_start: null,
      actual_end: null,
      change_type: "מיגרציה",
      state_since: null,
    },
    approval: null,
    nature: {
      value: "מיגרציה",
      source: "ai",
      confidence: 0.94,
      classified_at: "2026-09-02T09:12:00Z",
      model: "qwen2.5-14b",
    },
    similar: {
      state: "found",
      reason: null,
      window_start: "2026-07-03T06:00:00Z",
      window_end: "2026-09-03T06:00:00Z",
      total: 2,
      items: [
        {
          sys_id: "e".repeat(31) + "1",
          number: "CHG0030012",
          title: "העברת מסד נתונים לאשכול חדש",
          team: activity.team,
          planned_start: "2026-08-20T19:00:00Z",
          planned_end: "2026-08-20T22:00:00Z",
          u_state: 3,
          state_label: "הסתיים",
        },
        {
          sys_id: "e".repeat(31) + "2",
          number: "CHG0030004",
          title: "מעבר שירות הדיווחים לענן",
          team: activity.team,
          planned_start: "2026-07-14T18:00:00Z",
          planned_end: "2026-07-14T21:00:00Z",
          u_state: 4,
          state_label: "בוטל",
        },
      ],
    },
    form: {
      state: "loaded",
      schedule_changed: false,
      fetched_at: "2026-09-03T08:59:00Z",
      fields: [
        f("number", "Number", "text", "CHG0030061"),
        f("assignment_group", "Assignment group", "reference", "g1", activity.team),
        f("business_service", "Service", "reference", "s1", "Cloud Migration"),
        f("short_description", "Short description", "text", activity.title),
        f(
          "description",
          "Description",
          "text",
          "העברה של שירותים קריטיים לענן - שלב 2 כולל העברת שירותי ליבה, עדכון תצורות ותיאום עם צוותי התשתיות והאפליקציות.",
        ),
        f("u_state", "סטטוס פעילות", "choice", "-3", "ממתין לביצוע"),
        f("u_type", "סוג פעילות", "choice", "0", "תיאום פעילות יחידתי"),
        f("start_date", "Planned start date", "datetime", activity.planned_start),
        f("u_duration", "משך מתוכנן", "duration", String(duration), `${duration / 3600} Hours`),
        f("end_date", "Planned end date", "datetime", activity.planned_end),
      ],
    },
    attachments: {
      state: "loaded",
      groups: [
        {
          field: "u_previous_investigations",
          label: "תחקירים קודמים",
          files: [
            {
              sys_id: "f".repeat(31) + "1",
              file_name: "perfect.txt",
              content_type: "text/plain",
              size_bytes: 1536,
              created_at: "2026-09-02T08:15:00Z",
              created_by: "harel",
              is_image: false,
              content_state: "available",
              update_state: null,
              version: "1790000000-abcdef012345",
              source_updated_at: "2026-09-02T08:15:00Z",
              stored_updated_at: "2026-09-02T08:15:00Z",
              stored_published_at: "2026-09-02T08:25:00Z",
            },
          ],
        },
        { field: "u_previous_investigations_2", label: "תחקירים קודמים 2", files: [] },
      ],
    },
    sections: SECTION_DEFS.map(([key, table, label, technical_label, layout]) => {
      const loaded = RELATED[key];
      return {
        key,
        table,
        label,
        technical_label,
        layout,
        state: loaded.state,
        reason: loaded.reason,
        columns: loaded.columns,
        rows: loaded.rows,
        total: loaded.total,
        has_more: false,
      };
    }),
  };
}

const col = (name, label, kind = "text") => ({ name, label, kind });

function section(key, table, columns, rows) {
  return {
    key,
    table,
    state: "loaded",
    reason: null,
    parent_field: "u_change",
    relationship_source: "form_related_list",
    columns,
    rows: rows.map((cells, i) => ({
      sys_id: `${key}-${i}`,
      cells: cells.map((value, j) => {
        const c = columns[j];
        return f(
          c.name,
          c.label,
          c.kind,
          value === null ? null : String(value),
          value === null ? null : String(value),
        );
      }),
    })),
    total: rows.length,
    offset: 0,
    limit: 50,
  };
}

const STEP_COLUMNS = [
  col("u_order", "סדר", "number"),
  col("u_type", "סוג"),
  col("u_subject", "נושא"),
  col("u_action_perform", "פעולה"),
  col("u_operating_factor", "גורם מבצע"),
  col("u_duration", "משך", "duration"),
  col("u_state", "מצב"),
];

export const RELATED = {
  participants: section(
    "participants",
    "u_list_activity_promotions",
    [
      col("u_name", "שם"),
      col("u_facility", "מתקן בו נדרש להתייצב"),
      col("u_number_mobile", "טלפון נייד"),
      col("u_role", "תפקיד"),
      col("u_seniority", "ותק/נסיון"),
      col("u_team", "צוות/חברה"),
    ],
    [
      ["Dana Levi", "TLV-DC1", "050-000-0001", "Team Lead", "5+", "Cloud Migration"],
      ["Noa Cohen", "TLV-DC1", "050-000-0002", "Engineer", "3-5", "Platform"],
      ["Itay Barak", "HAIFA-DC", "050-000-0003", "Senior Engineer", "5+", "Infrastructure"],
    ],
  ),
  preparations: section(
    "preparations",
    "u_preliminary_actions_preparations",
    [
      col("u_change_action", "פעולה"),
      col("u_operating_factor", "גורם מבצע"),
      col("u_execution_state", "מצב ביצוע"),
      col("u_comments", "הערות"),
    ],
    [
      ["גיבוי מלא", "תשתיות", "בוצע", "גיבוי מלא לפני תחילת העבודה"],
      ["הכנת סקריפטים", "אוטומציה", "בוצע", "סקריפטים אושרו ע״י צוות הפעלה"],
      ["תיאום עם צוותים", "אנשים", "בביצוע", "תיאום אחרון עם צוות האפליקציה"],
    ],
  ),
  execution: section("execution", "u_perform_change", STEP_COLUMNS, [
    [1, "Config", "Update load balancer", "Update config", "תשתיות", 1800, "בוצע"],
    [2, "Deploy", "Migrate service", "Deploy to cloud", "אפליקציות", 3600, "בוצע"],
    [3, "Config", "Update DNS", "Change DNS records", "רשת", 1200, "מתוכנן"],
  ]),
  rollback: section("rollback", "u_roll_back", STEP_COLUMNS, [
    [1, "Config", "Load balancer", "Revert config", "תשתיות", 1800, "מתוכנן"],
    [2, "Deploy", "Service", "Rollback deployment", "אפליקציות", 2700, "מתוכנן"],
  ]),
  rollback_total: section(
    "rollback_total",
    "u_total_roll_back",
    [col("u_duration_roll_back", "משך כולל", "duration")],
    [[0]],
  ),
  risk: section(
    "risk",
    "u_risk_management",
    [
      col("u_risk", "סיכון"),
      col("u_hardware", "רכיב"),
      col("u_reasonability", "סבירות"),
      col("u_risk_level", "רמת סיכון"),
      col("u_response", "תגובה / תיקון"),
    ],
    [["אי זמינות שירות", "LB / Servers", "נמוכה", "בינונית", "ניטור, גיבוי ושחזור מהיר"]],
  ),
};
