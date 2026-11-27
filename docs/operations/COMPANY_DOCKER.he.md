<div dir="rtl">

# הפעלת CloudVision בחברה עם Docker

כל המערכת באריזה אחת, תמונת Docker בשם `cloudvision`. אין בה סיסמאות ואין בה נתונים. הכתובות והסיסמאות של החברה נכנסות מבחוץ, בקובץ הגדרות.

**מה בתיקיית החבילה**

- `cloudvision-0.2.1.tar.gz` — התמונה של המערכת: ה־API, האתר, ה־scheduler וכל הפקודות.
- `pgvector-pg16.tar.gz` — תמונת בסיס הנתונים. אפשר להוריד אותה מהרשת של החברה במקום.
- `docker-compose.company.yml` — מפעיל את הכול ביחד.
- `company.env.example` — תבנית קובץ ההגדרות.
- `cloudvision-source.zip` — קוד המקור, למי שרוצה לבנות את התמונה מחדש.
- `SHA256SUMS.txt` — לבדוק שהקבצים לא נפגמו בהעברה.

**ארבעה מושגים, במילים פשוטות**

- **תמונה.** קופסה סגורה שמכילה תוכנה מוכנה לריצה. כאן יש שתיים: תמונה של המערכת, ותמונה של בסיס הנתונים.
- **קונטיינר.** תמונה שרצה. כשמפעילים את התמונה מקבלים קונטיינר.
- **קובץ compose.** הוראות הפעלה: איזה קונטיינרים לפתוח, באיזה סדר, ואיך לחבר ביניהם. הקובץ `docker-compose.company.yml`.
- **קובץ `.env`.** דף ההגדרות של החברה: כתובות, שמות משתמש וסיסמאות. הוא היחיד שממלאים בעצמם, והוא נשאר על השרת ולא יוצא ממנו.

**מה צריך בשרת של החברה.** Docker Engine עם התוסף Compose, בגרסה שנייה. שמונה ג'יגה זיכרון פנוי. שלושים ג'יגה דיסק. גישה ב־HTTPS אל ServiceNow, אל Grafana ואל שער ה־AI. אם שירות ה־embedding רץ על אותו שרת, צריך שישה עשר ג'יגה זיכרון ושמונה ליבות, כמו ב־`RESOURCE_SIZING.md`.

**אבטחה.** למערכת אין כניסה עם סיסמה. כברירת מחדל היא נפתחת רק על השרת עצמו. פותחים אותה לרשת רק אחרי שהחברה החליטה מי מגיע אליה.

## שלב אחד. להעביר ולטעון

מעתיקים את התיקייה לשרת. בודקים שלמות, וטוענים את התמונות:

<div dir="ltr">

```bash
cd cloudvision-company-package
sha256sum -c SHA256SUMS.txt
docker load -i cloudvision-0.2.1.tar.gz
docker load -i pgvector-pg16.tar.gz
docker images
```

</div>

**מה אמור לקרות:** כל שורה בבדיקה מסתיימת ב־OK. ברשימה יש `cloudvision` ו־`pgvector/pgvector`.

## שלב שניים. קובץ ההגדרות

<div dir="ltr">

```bash
cp company.env.example .env
chmod 600 .env
mkdir -p ca
nano .env
```

</div>

התבנית בנויה בארבעה חלקים. חלק אחד ממלאים לפני ההפעלה הראשונה. חלק שני ממלאים כשיש פרטים, והמערכת עובדת גם בלעדיו. חלק שלישי קבוע לחברה, וחלק רביעי הוא ברירות מחדל כבויות. שלישי ורביעי לא נוגעים בהם. מעל כל קבוצה כתוב ממי לבקש.

- **סיסמת בסיס הנתונים:** ממציאים סיסמה ארוכה. אותיות וספרות בלבד, כי היא נכתבת בתוך כתובת.
- **ServiceNow:** הכתובת, משתמש לקריאה בלבד, סיסמה, וארבעת מזהי ה־SLA בשורה אחת, מופרדים בפסיק, בלי רווחים. זו השורה `FIRST_RESPONSE_SLA_SYS_IDS`.
- **Grafana:** הכתובת, טוקן, מזהה הדשבורד, מספר הפאנל ושם משתנה האתרים. ארבע השורות שאחריהן, שמות השדות ומספר האתרים, כותבים אחרי שרואים מה Grafana של החברה מחזיר. מריצים `docker compose -f docker-compose.company.yml run --rm api job grafana_inspect`, ופותחים באתר את סמל בסיס הנתונים שבראש העמוד ואת הכרטיס של Grafana. החלון מראה כל לוח, כל פאנל וכל שדה עם הסוג שלו.
- **AI:** משאירים ריק עד שיש פרטים. המערכת עובדת בלעדיו. כשיש: כתובת השער בלי `/v1` בסוף, המפתח, שם מודל לעוזר ושם מודל לסיווג, כפי שהשער מציג אותם, ורק שם השרת, בלי https ובלי פורט, בשורה `AI_INTERNAL_HOST_ALLOWLIST`. לשירות ה־embedding יש שורות משלו, ובשורה `EMBEDDING_API_KEY` המפתח שלו, אם יש לו מפתח משלו.
- **כתובת האתר:** השורה `FRONTEND_ORIGIN`, בדיוק כמו שמקלידים בדפדפן.

אין לכתוב `DATABASE_URL`. קובץ ה־compose בונה אותה לבד.

**תעודת החברה.** אם שער ה־AI, ServiceNow או Grafana עונים בתעודה שהחברה הנפיקה בעצמה, הקונטיינרים צריכים את קובץ הרשות שלה. את הקובץ נותן מי שמפעיל את שער ה־AI. זה אותו קובץ שכלי הפיתוח של החברה טוענים כשהם פונים אליו. שמים אותו בתיקייה `ca`, בשם `company-ca.pem`, וכותבים ב־`.env` את השורה `SSL_CERT_FILE`:

<div dir="ltr">

```bash
cp <PATH-OF-THE-AUTHORITY-FILE> ca/company-ca.pem
```

```text
SSL_CERT_FILE=/etc/cloudvision/ca/company-ca.pem
```

</div>

הקובץ מחליף את הרשימה המובנית של רשויות התעודות, ולכן הוא חייב להכיל כל רשות שהשירותים צריכים. אם ServiceNow או Grafana עונים בתעודה ציבורית, מצרפים לקובץ גם את חבילת הרשויות של השרת:

<div dir="ltr">

```bash
cat <PATH-OF-THE-AUTHORITY-FILE> /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem > ca/company-ca.pem
```

</div>

בדביאן ובאובונטו חבילת השרת היא `/etc/ssl/certs/ca-certificates.crt`. את התיקייה `ca` יוצרים תמיד, גם בלי תעודה, כי קובץ ה־compose מחבר אותה לקונטיינרים.

## שלב שלוש. להפעיל

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml up -d
docker compose -f docker-compose.company.yml ps
```

</div>

**מה אמור לקרות:** אחרי חצי דקה ברשימה: `db` בריא, `migrate` יצא עם `Exited (0)`, `api` בריא, ו־`scheduler` רץ. `migrate` בנה את הטבלאות, ואחריו כולם התחילו.

בדיקה מהירה:

<div dir="ltr">

```bash
curl -s http://127.0.0.1:8000/api/health
```

</div>

הפקודה מדפיסה שורה שמתחילה ב־`{"status":"ok"`.

## שלב ארבע. הסנכרון הראשון

הסנכרון הראשון טוען מ־ServiceNow את כל הרשומות של השנה האחרונה. הוא רק קורא. עד שהוא מסתיים, ה־scheduler ממתין ולא שואל כלום. אחרי שהוא מסתיים, ה־scheduler מתחיל לבד, בלי הפעלה מחדש.

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml run --rm api doctor
docker compose -f docker-compose.company.yml run --rm api job activity_children_sync --discover --accept
docker compose -f docker-compose.company.yml run --rm api job servicenow_general_sync --dry-run
```

</div>

הרופא, `doctor`, בודק את ההגדרות. הפקודה השנייה מזהה את הטבלאות של הפעילויות. השלישית לא כותבת כלום. היא מדפיסה כמה רשומות יש בכל טבלה. משווים למספרים שציפית להם, ורק אז:

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml run --rm api job servicenow_general_sync --confirm
docker compose -f docker-compose.company.yml run --rm api job refresh_record_facts
```

</div>

**מה אמור לקרות:** הטעינה נמשכת דקות. אם החיבור נפל, מריצים שוב את אותה פקודה והיא ממשיכה מהמקום שעצרה. אם טבלה נכשלה עם 403, חסרה הרשאת קריאה לטבלה הזאת.

**נתוני SLA.** התגובה הראשונה לכל טיקט נקראת מהטבלה task_sla, ורק כשארבעת מזהי ה־SLA כתובים בשורה `FIRST_RESPONSE_SLA_SYS_IDS` ב־`.env`. אין צורך בבנייה מחדש ולא בעריכת קבצים בתוך קונטיינר. מהשורות לא נשמר דבר, חוץ מהרגע של התגובה הראשונה לכל טיקט.

**מהות התקלה ומהות הפעילות.** כשכתובות שורות ה־AI ב־`.env`, ה־scheduler מסווג לבד כל תקלה וכל פעילות: מה הסיבה של התקלה, ובשביל מה הפעילות קיימת. הוא עושה את זה במחזורים, ובסיום הסנכרון הראשון יש הרבה לסווג. כדי לסווג הכול מיד, מריצים כל פקודה עד שהיא מדווחת שלא נשאר דבר:

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml run --rm api job refresh_record_facts --only problem_nature --drain
docker compose -f docker-compose.company.yml run --rm api job refresh_record_facts --only activity_nature --drain
```

</div>

הפקודות מדברות רק עם בסיס הנתונים ועם שער ה־AI, ואינן פונות ל־ServiceNow. ההגדרות שמלמדות את המודל נמצאות בקוד, ולכן מסד נתונים חדש מסווג בדיוק כמו הקודם. פעילות שסוג הפעילות שלה במקור הוא נוהל תקלה או פעילות מתפרצת מסווגת טיפול בתקלה, בלי שאלה למודל.

**החיפוש לפי משמעות.** רק אם יש שירות embedding בכתובת https. כותבים את ארבע שורות ה־`EMBEDDING` ב־`.env`, ואת `EMBEDDING_API_KEY` אם לשירות יש מפתח, מריצים `up -d` שוב, ובונים את האינדקס. הבנייה לוקחת שעות, ולכן ברקע:

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml run -d --name cv-index api job build_search_index --confirm
docker logs -f cv-index
```

</div>

## שלב חמש. לפתוח את האתר

ברירת המחדל פותחת את האתר רק על השרת, בכתובת `http://127.0.0.1:8000`. כדי לפתוח לרשת, כותבים ב־`.env` את השורה `CLOUDVISION_BIND=0.0.0.0`, ומריצים `up -d` שוב. כתובת https ושם יפה מגיעים מה־proxy של החברה, לא מהתמונה.

## בחיי היום יום

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml ps
docker compose -f docker-compose.company.yml logs --tail 50 scheduler
docker compose -f docker-compose.company.yml run --rm api doctor
curl -s http://127.0.0.1:8000/api/sync/health
```

</div>

השורה האחרונה מדפיסה `"state":"ok"` כשהסנכרון השעתי חי.

- **אחרי שינוי ב־`.env`:** מריצים `docker compose -f docker-compose.company.yml up -d`. הוא יוצר מחדש את מה ששונה.
- **גרסה חדשה:** טוענים את התמונה החדשה, כותבים ב־`.env` את השורה `CLOUDVISION_IMAGE=cloudvision:<הגרסה>`, ומריצים `up -d`. הטבלאות מתעדכנות לבד.
- **גיבוי:** פעם בלילה, ושמירה של ארבעה עשר עותקים.

<div dir="ltr">

```bash
docker compose -f docker-compose.company.yml exec -T db pg_dump -U cloudvision -Fc cloudvision > cloudvision-$(date +%F).dump
```

</div>

## בענן מנוהל של החברה

אם החברה מריצה קונטיינרים בפלטפורמה משלה, לוקחים את התמונה לבדה. שלוש עבודות, כולן מאותה תמונה:

- **migrate:** עבודה חד־פעמית לפני כל גרסה. הפקודה: `migrate`.
- **api:** הפקודה `api`. פורט שמונה אלפים. בדיקת חיים: `/api/health`. אפשר להריץ כמה עותקים.
- **scheduler:** הפקודה `scheduler`. עותק אחד בלבד.

כל ההגדרות מגיעות כמשתני סביבה, אותם שמות כמו ב־`company.env.example`. את `DATABASE_URL` כותבים במלואה, כי אין compose שבונה אותה. בסיס הנתונים הוא PostgreSQL עם התוסף vector. תיקיית הקבצים `/opt/cloudvision/input-export` היא נפח משותף ל־api ול־scheduler, אם משתמשים בקבצי WhatsApp. התמונה רצה כמשתמש רגיל, מספר עשרת אלפים ואחד, לא כ־root.

## אם משהו לא עובד

- **`api` או `scheduler` יוצאים מיד.** `docker compose -f docker-compose.company.yml logs api`. השגיאה אומרת איזו שורה ב־`.env` לתקן. הסיבה הנפוצה: כתובת AI שאינה https בפרופיל של החברה.
- **`migrate` נכשל.** בדרך כלל סיסמת בסיס הנתונים. אם שינית אותה אחרי שהבסיס כבר נוצר, היא לא משתנה בו. הפקודה `docker compose -f docker-compose.company.yml down -v` מוחקת את בסיס הנתונים ומתחילה מחדש, ולכן משתמשים בה רק לפני שנטענו נתונים.
- **`401` מ־ServiceNow.** השם או הסיסמה שגויים.
- **`403` על טבלה.** חסרה הרשאת קריאה לטבלה הזאת.
- **`certificate verify failed` מול שער ה־AI, ServiceNow או Grafana.** קובץ הרשות של החברה לא נטען, או שחסרה בו רשות. ראו את הפסקה תעודת החברה בשלב שניים.
- **אין נתונים חדשים אחרי שעה.** הרופא יגיד אם הסבבים ממתינים לסנכרון הראשון.

</div>
