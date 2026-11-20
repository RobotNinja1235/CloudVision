# הרצה ללא אינטרנט

המערכת עוברת לרשת סגורה. הרכיבים שהיא תלויה בהם בזמן ריצה הם **פנימיים בלבד**: PostgreSQL, ServiceNow הפנימי, המודל הפנימי ו־embedding פנימי (אם קיים).

## מה נדרש

| רכיב | הדרישה | איפה נבדק |
|---|---|---|
| Frontend | אין fonts, icons, scripts או CDN ציבוריים. כל נכס נמצא ב־bundle | `npm run check:offline` (`frontend/scripts/check-offline-bundle.mjs`) |
| מודל שיחה/סיווג | כתובת פנימית ו־allowlist; ב־`DEPLOYMENT_PROFILE=company` רק https ורק מארח מאושר | `app/core/ai_policy.py`, `tests/core/test_ai_policy.py` |
| Embedding | פנימי. אם אין — מצב `lexical` ברור, **לא** מוצג כ־semantic retrieval מלא | `Settings.embedding_is_semantic`, `tests/schema/search/test_offline_runtime.py` |
| ServiceNow | הקריאה היחידה היא הסנכרון השעתי (GET בלבד). **שאלת משתמש אינה קוראת ל־ServiceNow** | `tests/schema/search/test_offline_runtime.py`, `docs/operations/HOURLY_SYNC.md` |
| Tokenization / dictionaries | נשלחים עם המערכת; אין הורדה בזמן ריצה | — |

## אין fallback ציבורי

- כשהמודל הפנימי אינו זמין, העוזר **אינו** פונה לספק אחר. ספירה או רשימה שכבר חושבו ב־SQL מוצגות על ידי ה־renderer; שאלה שדורשת מודל נענית שהשירות אינו זמין.
- תקלה במודל אינה מפעילה משיכה מחדש מ־ServiceNow, ואינה מחזירה תשובה "מהזיכרון".
- URL, מזהה מודל, authentication ו־timeouts הם **תצורה** (`.env`), לא מחרוזות בקוד ה־UI.

## בדיקות במצב רשת חסומה

הבדיקות מדמות רשת חסומה: כל חיבור יוצא אל מארח שאינו ברשימת הפנימיים נכשל, ואחר כך מוודאים שהשירות (א) הצליח לענות על שאלה מבנית, (ב) לא ניסה לפנות לשום כתובת חיצונית, (ג) לא פנה ל־ServiceNow. הרצה מלאה על היעד — כולל המודל האמיתי — היא `COMPANY_UNVERIFIED` עד שמבוצעת שם ומתועדת.

## מה נשאר בלתי מאומת

- מודל החברה האמיתי ו־embedding שלו (נבדקים עם mocks ו־adapter מוכן).
- מהירות וזמני תגובה על החומרה היעד.
- התאמה של תשובת הסיווג לטקסונומיה בשפה של החברה — נמדדת רק בהרצת `ai_evaluate` על היעד.
