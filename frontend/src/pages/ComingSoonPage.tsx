import { useLocation } from "react-router-dom";

import { findRoute } from "@/navigation/routes";

/**
 * A truthful destination for a feature a later phase owns.
 *
 * The whole value of this page is what it does *not* do. It fetches nothing,
 * renders no chart, and shows no number. A placeholder with plausible demo
 * metrics is worse than a broken link: it looks finished, and someone will
 * eventually make a decision from a figure that was never real.
 *
 * So it says what the page will be and which phase builds it, and stops.
 */
export function ComingSoonPage() {
  const { pathname } = useLocation();
  const route = findRoute(pathname);

  return (
    <main className="page-frame coming-soon" aria-labelledby="coming-soon-title">
      <h1 id="coming-soon-title" className="page-frame__title">
        {route?.label ?? "עמוד זה"}
      </h1>
      <p className="coming-soon__note">
        {route ? `העמוד ייפתח בשלב ${route.phase}.` : "העמוד טרם נבנה."}
      </p>
      <p className="coming-soon__detail">
        הניווט והמסגרת המשותפת כבר קיימים. הנתונים והגרפים של העמוד הזה שייכים לשלב הבא ולא נבנו
        עדיין, ולכן לא מוצג כאן מידע כלשהו.
      </p>
    </main>
  );
}
