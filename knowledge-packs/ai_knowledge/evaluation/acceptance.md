# קבלה — מתי החבילה והעוזר "מוכנים"

## מה נבדק אוטומטית ועובר

| בדיקה | מה מוכיח | איפה |
|---|---|---|
| `build_ai_knowledge --check` | החבילה, ה־registry והטקסונומיה מתואמים | `tests/services/knowledge/test_ai_knowledge_pack.py` |
| `expected_plans.jsonl` | כל שאלה מהחבילה מייצרת בדיוק את ה־plan הכתוב | `tests/schema/search/test_ai_knowledge_plans.py` |
| מטריצת A01–A24 | כל תרחיש מצביע על בדיקה שקיימת | `tests/services/knowledge/test_ai_knowledge_pack.py` |
| golden של תשובות | המבנה והניסוח של הרשימות והספירות לא זזו | `tests/services/assistant/test_answer_golden.py` |
| ספרייה כללית הוצאה | chunks ישנים אינם נשלפים | `tests/schema/search/test_retired_library.py` |

## מה אינו נבדק כאן (ואין לטעון שנבדק)

1. **המודל האמיתי של החברה** — איכות פירוש כוונה, איכות סיווג מהות, ניסוח. `COMPANY_UNVERIFIED` עד הרצה על היעד.
2. **embedding פנימי** — איכות החיפוש הסמנטי.
3. **שרת בגודל ייצור** — השהיה, תורים, זיכרון.
4. **קריאה חיה ל־ServiceNow של החברה** — כל מה שקשור ל־dot-walk של משתני הבקשה, לשם גוף הטיקט ולאיות `u_environment` נבדק רק מול mocks ו־PDI (`COMPANY_UNVERIFIED`).

## קריטריונים להרצה על היעד

הרצת `python -m app.jobs.ai_evaluate` על מקרי `evaluation/cases.jsonl` עם המודל האמיתי, **כשהמקרים עצמם נשארים כפי שהם**:

- כל תשובת ספירה שווה ל־`SELECT count(*)` מקומי (אורקל SQL).
- אין רשומה בתשובה שאינה בתוצאת הכלי; אין שורה מומצאת באפס תוצאות.
- בקשה במצב 4 או 5 אינה מופיעה בשום תשובה.
- "Urgent" מסנן `impact=4`; "בתחקור" כולל 101 ו־102.
- כל סיווג מהות עבר את ה־validator; טקסט קצר נמנע ולא נדחס ל"אחר".
- אין פנייה לרשת חיצונית ואין GET ל־ServiceNow בזמן שאלה (נמדד ברישום הבקשות).
- דוחות הריצה נשמרים בשם ייחודי: דוח קיים נדרס.

כישלון בהרצה מדווח כפי שהוא ואינו "מתוקן" בהתאמת המקרה.
