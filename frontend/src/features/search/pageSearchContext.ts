import { createContext, useContext } from "react";

import type { SearchPage } from "@/api/dashboards";

/**
 * What a page's own header can ask of the search: open the list of its records.
 *
 * The search dialog is mounted once, by the provider in the shell, so the bar in the header and the
 * page's title (a click on the word "פעילויות" opens the list of activities) open the same one.
 * Outside a provider - a header drawn alone - there is nothing to open, and the title stays plain
 * text.
 */
export interface PageSearchControl {
  /** Open the search on the list of this page's records. */
  open: (page: SearchPage) => void;
  /** What the bar says for that page: "חיפוש טיקטים בServiceNow". */
  label: (page: SearchPage) => string;
}

export const PageSearchContext = createContext<PageSearchControl | null>(null);

export function usePageSearchControl(): PageSearchControl | null {
  return useContext(PageSearchContext);
}
