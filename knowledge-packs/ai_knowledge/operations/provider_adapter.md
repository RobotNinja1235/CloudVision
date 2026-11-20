# Provider adapter ותצורת המודל

מודל הרשת הסגורה יכול לרוץ על שרת פנימי — **אין להניח GPU מקומי** ואין להניח שהמודל רץ על מחשב המשתמש. ה־adapter מפריד בין הספק לבין חוזה השיחה, הכלים וה־renderer, כך שהחלפת מודל אינה נוגעת בהם.

## חוזה אחד, אדפטר אחד

- `AI_LLM_GATEWAY_TYPE=litellm`: שער יחיד. הקוד אינו מסתעף לפי ספק או שם מודל.
- שני תפקידים נפרדים, כל אחד עם כתובת ומפתח משלו, ושניהם נופלים חזרה ל־`AI_LLM_BASE_URL` אם לא הוגדרו:
  - עוזר השיחה: `AI_ASSISTANT_BASE_URL`, `AI_ASSISTANT_API_KEY`, `AI_ASSISTANT_MODEL`
  - מסווג המהות: `AI_CLASSIFIER_BASE_URL`, `AI_CLASSIFIER_API_KEY`, `AI_CLASSIFIER_MODEL`
- Embedding הוא יכולת נפרדת (לא עובר דרך אותו שער): `EMBEDDING_BACKEND`, `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_DIMENSION`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_TIMEOUT_SECONDS`.

## תצורה (כולה ב־`.env`)

| מה | משתנה | הערה |
|---|---|---|
| כתובת פנימית | `AI_*_BASE_URL` | לא מוצגת בשום dump; הנתיב עלול להכיל מפתח |
| מזהה מודל | `AI_ASSISTANT_MODEL`, `AI_CLASSIFIER_MODEL` | alias של הספק |
| Authentication | `AI_*_API_KEY` | `SecretStr`; לא נרשם ביומן |
| Timeouts | `AI_LLM_TIMEOUT_SECONDS`, `EMBEDDING_TIMEOUT_SECONDS` | מגביל את ההמתנה, לא את אורך הפלט |
| תקרת פלט | `AI_LLM_MAX_OUTPUT_TOKENS` | חייבת להיכנס בחלון ההקשר של השרת |
| תקציב פרומפט | `AI_ASSISTANT_PROMPT_BUDGET_TOKENS` | נחתך הראיה הנמוכה ביותר, לא החוקים |
| Concurrency של הסיווג | `RECORD_FACTS_CLASSIFIER_CONCURRENCY` | קריאות מקבילות למסווג |
| רף ביטחון לסיווג | `PROBLEM_NATURE_MIN_CONFIDENCE` | מתחתיו: `low_confidence` |
| מותר מארחים | `AI_INTERNAL_HOST_ALLOWLIST` | בפרופיל `company` רק מארחים אלה, ורק https |
| פרופיל | `DEPLOYMENT_PROFILE` | `development` או `company` |

## יכולות (capabilities)

העוזר נשען על **JSON בלבד** בפלט (`{"answer","cited_evidence_ids","insufficient_evidence"}` או בחירת משפטים) ולא על tool-calling: אין כלי שהמודל מפעיל. לכן כל שרת תואם-צ'אט שמחזיר JSON מתאים. אם בעתיד נוסף structured output או tool use של הספק, זו תוספת ל־adapter בלבד — החוזה והכללים (טקסט אחזור הוא נתון; מספרים מצוטטים לא מחושבים) אינם משתנים.

## מה קורה כשאין שרת

1. **אין fallback אוטומטי** לספק ציבורי.
2. ספירה/רשימה/פילוח מבניים מוצגים על ידי ה־renderer ללא מודל.
3. שאלה שדורשת ניסוח או הסבר מקבלת הודעה קצרה שהשירות אינו זמין — לא ניחוש, ולא קריאה ל־ServiceNow.
4. בלי embedding פנימי: שאילתות מבניות וחיפוש לקסיקלי מקומי ממשיכים, והמערכת מציינת שזה אינו semantic retrieval מלא.

## בדיקת מול המודל הפנימי

עד שמריצים על היעד — `COMPANY_UNVERIFIED`. מה שנבדק כאן: ה־adapter, החוזים וה־mocks. מה שלא נבדק: איכות המודל האמיתי, השהיה, והתאמת הסיווג. הרצת `python -m app.jobs.ai_evaluate` על היעד, עם אותם מקרים בדיוק, היא ההוכחה.
