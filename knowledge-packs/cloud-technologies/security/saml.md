# SAML 2.0 — ספק זהות, ספק שירות, Assertion וכשלים נפוצים

## תשובה קצרה בעברית

SAML 2.0 (Security Assertion Markup Language) הוא תקן מבוסס XML להעברת פרטי זהות ואימות בין ספק זהות (IdP) לספק שירות (SP), ושימושי במיוחד לכניסה יחידה (SSO) לאפליקציות ארגוניות. לאחר שהמשתמש מזדהה מול ה־IdP, הספק מנפיק Assertion חתום – מסמך XML שאומר מי המשתמש, מתי ומול מי הוא אומת, ומה התכונות שלו – והדפדפן מעביר אותו ל־SP, שמאמת את החתימה ואת תנאי התוקף ויוצר סשן. כשלים נפוצים: תעודת חתימה שפג תוקפה או הוחלפה, כתובת ACS או מזהה ספק שגויים, ואי־סנכרון שעונים.

## המרכיבים

- **IdP** – מנפיק את ה־Assertion. **SP** – צורך אותו.
- **Assertion** – מסמך XML חתום שכולל: מנפיק (Issuer), נושא (Subject, כולל NameID), תנאים (Conditions: `NotBefore`, `NotOnOrAfter`, `AudienceRestriction`), הצהרת אימות (AuthnStatement) ותכונות (AttributeStatement – שם, דוא"ל, קבוצות).
- **Metadata** – קובץ XML שכל צד מפרסם: מזהה ישות (entityID), כתובות נקודות קצה, ותעודות ציבוריות לחתימה ולהצפנה. החלפת מטא־דאטה בין הצדדים היא שלב ההגדרה העיקרי.
- **Bindings** – אופן המשלוח: HTTP-Redirect (בקשות קצרות), HTTP-POST (טופס שנשלח אוטומטית בדפדפן, הנפוץ ל־Assertion), Artifact.
- **ACS (Assertion Consumer Service)** – נקודת הקצה ב־SP שמקבלת את ה־Assertion.

## הזרימה

- **SP-initiated:** המשתמש פותח את האפליקציה; ה־SP שולח `AuthnRequest` ל־IdP דרך הדפדפן; ה־IdP מאמת; מחזיר `Response` עם Assertion חתום ל־ACS.
- **IdP-initiated:** המשתמש מתחיל מפורטל ה־IdP, וה־IdP שולח Assertion לאפליקציה בלי בקשה קודמת. זה פחות מאובטח (אין קישור בין התשובה לבקשה), ולכן לעיתים מושבת.

## אבטחה

- ה־SP חייב לאמת את חתימת ה־XML מול תעודת הספק הצפויה, ולא לסמוך על כל חתימה.
- בדיקות חובה: `Issuer`, `Audience` (שייך ל־SP), `Destination`, `NotBefore`/`NotOnOrAfter` (עם מרווח סובלנות קטן לסטיית שעונים), התאמה ל־`InResponseTo`, ומניעת הפעלה חוזרת (Assertion נצרך פעם אחת).
- הגנה מפני התקפות XML Signature Wrapping (עטיפת חתימה) תלויה בשימוש בספריית SAML בוגרת; אין לכתוב מנתח (parser) עצמאי.
- הצפנת Assertion מוסיפה סודיות מעבר ל־TLS.
- **סבב תעודות:** תעודת החתימה של ה־IdP מוחלפת מדי תקופה. כשהתעודה החדשה מתפרסמת ב־metadata, ה־SP צריך לעדכן אותה; החלפה אחרי הפקיעה מפילה כניסות. נהוג לפרסם שתי תעודות בזמן המעבר.

## כשלים ואבחון

| תסמין | סיבה אפשרית |
|---|---|
| "Invalid signature" | תעודת ה־IdP התחלפה או פגה; החתימה היא על Response במקום על Assertion (או להפך) בניגוד למצופה |
| "Audience mismatch" | ה־entityID שהוגדר ב־IdP שונה מזה שה־SP מצפה לו |
| "NotOnOrAfter" / "NotBefore" | סטיית שעונים בין ה־IdP ל־SP |
| 404 או שגיאה ב־ACS | כתובת ה־ACS המוגדרת ב־IdP שונה מזו שב־SP (http מול https, נתיב) |
| המשתמש נכנס בלי הרשאות | התכונה/הקבוצה לא נשלחת, או שמות התכונות שונים |
| `NameID` לא צפוי | פורמט NameID שונה (אימייל מול מזהה קבוע) |
| לולאת הפניות | סשן ה־SP לא נשמר, או כתובת בסיס שגויה מאחורי פרוקסי |

כלי עזר: תוסף דפדפן כמו SAML tracer שמציג את ה־Response המפוענח (בסביבת בדיקה בלבד), בדיקת ה־metadata של שני הצדדים, ולוגים בשני הצדדים בדיוק בזמן הכשל.

## אמירות נפוצות – מתי נכון ומתי לא

- "SAML מיושן" – ותיק, ועדיין נפוץ בארגונים; OIDC נפוץ יותר באפליקציות חדשות.
- "Assertion חתום, ולכן אפשר לסמוך עליו" – רק אם אימתם את החתימה, המנפיק, הקהל והתוקף.
- "החלפת תעודה היא עניין שקט" – היא דורשת תיאום בין שני הצדדים.

## מונחים באנגלית וכינויים

SAML, SAML 2.0, Security Assertion Markup Language, assertion, IdP, SP, metadata, entityID, ACS, Assertion Consumer Service, AuthnRequest, NameID, AudienceRestriction, NotOnOrAfter, bindings, HTTP-POST, HTTP-Redirect, SP-initiated, IdP-initiated, XML Signature, SAML tracer. בעברית: ספק זהות, ספק שירות, הצהרה חתומה, תעודת חתימה.

## מקורות לבדיקה

- סקירה טכנית של SAML 2.0 – https://docs.oasis-open.org/security/saml/Post2.0/sstc-saml-tech-overview-2.0.html
- תקן SAML Core – https://docs.oasis-open.org/security/saml/v2.0/saml-core-2.0-os.pdf
