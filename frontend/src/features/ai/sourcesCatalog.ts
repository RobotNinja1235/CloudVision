import grafanaLogo from "@/assets/logos/grafana.svg";
import postgresLogo from "@/assets/logos/postgres.svg";
import serviceNowLogo from "@/assets/logos/servicenow.svg";

import { QUERIES_TITLE } from "./ServiceNowQueries";

/**
 * The places the sources window has a category for, in the order of its tabs, with what each is
 * called and what the window says while it is on show.
 */

export type SourceKind = "servicenow" | "grafana" | "postgres";

export const SOURCE_ORDER: SourceKind[] = ["servicenow", "grafana", "postgres"];

export const GRAFANA_TITLE = "בקשות ל־Grafana והתשובות שלהן";
export const POSTGRES_TITLE = "Postgres DB - שמירת המידע של CloudVision";

interface SourceInfo {
  /** The name on the tab. */
  name: string;
  /** The window's title while the category is on show; the mark in the popup is named by it too. */
  title: string;
  lede: string;
  logo: string;
}

export const SOURCES: Record<SourceKind, SourceInfo> = {
  servicenow: {
    name: "ServiceNow",
    title: QUERIES_TITLE,
    lede: "הבקשה האחרונה שנשלחה לכל טבלה בServiceNow.",
    logo: serviceNowLogo,
  },
  grafana: {
    name: "Grafana",
    title: GRAFANA_TITLE,
    lede: "כל בקשה שנשלחה ל־Grafana, התשובה שלו, והשדות שהוא מחזיר: כדי לראות איך להשתמש בהם.",
    logo: grafanaLogo,
  },
  postgres: {
    name: "Postgres DB",
    title: POSTGRES_TITLE,
    lede: "הטבלאות של מסד הנתונים של CloudVision: כמה רשומות בכל אחת וכמה מקום היא תופסת. בלי עמודות ובלי תוכן.",
    logo: postgresLogo,
  },
};
