<div dir="rtl">

# הפעלת CloudVision בחברה, שלב אחר שלב

המסמך נכתב למי שלא מתכנת. בכל שלב כתוב איפה להריץ, מה להריץ, ומה אמור לקרות.

**שתי דרכים.** המסמך הזה מתקין על שרת רגיל, שלב אחר שלב. הדרך הקצרה היא תמונת Docker מוכנה, שמתוארת ב־[COMPANY_DOCKER.he.md](COMPANY_DOCKER.he.md). אם החברה מריצה קונטיינרים, מתחילים משם.

**איך עובדים איתו**

- עוברים לפי הסדר. לא מדלגים על שלב.
- פקודה שבתיבה מעתיקים כמו שהיא, ומדביקים בחלון הפקודות.
- מילה בין סימני קטן וגדול, כמו `<SERVER-NAME>`, מחליפים בערך האמיתי. גם הסימנים נמחקים.
- יש שני מקומות להריץ. **על השרת** הוא חלון הפקודות של השרת בענן. **על המחשב שלך** הוא חלון PowerShell במחשב שלך.
- שלב שנכשל: לא ממשיכים. קוראים את "אם משהו לא עובד" בסוף המסמך.

**מה נבדק ומה לא.** הפקודות של המערכת עצמה, כמו הרופא, בניית הטבלאות והסנכרון הראשון, נבדקו על המחשב שלך מול סביבת הפיתוח. הפקודה שאורזת את הקוד נבדקה גם היא. פקודות השרת של לינוקס, כלומר התקנת חבילות, שירותים ו־nginx, נכתבו לפי הסטנדרט ולא הורצו על שרת של החברה. אם פקודה כזאת נכשלת, שלחו לי את ההודעה.

**אבטחה, חשוב.** למערכת אין כניסה עם סיסמה. כל מי שמגיע לכתובת רואה הכול. לכן פותחים אותה רק ברשת הפנימית של החברה. בשלב האתר יש אפשרות להוסיף סיסמה.

## מילון קצר

- **שרת**: המחשב הווירטואלי שהחברה נותנת לך בענן. עליו המערכת רצה כל היום.
- **חלון הפקודות**: מקום להקליד פקודות. בשרת מתחברים אליו דרך SSH.
- **‎.env**: קובץ ההגדרות. הכתובות והסיסמאות של החברה כתובות בו.
- **בסיס נתונים**: המקום ששומר את כל המידע. שמו PostgreSQL.
- **API**: החלק שעונה לדפדפן.
- **scheduler**: החלק שמושך נתונים חדשים מ־ServiceNow בכל שעה.

## מה צריך לקבל מהחברה לפני שמתחילים

1. **שרת בענן** מצוות הענן של החברה. מבקשים:
   - מערכת הפעלה מסוג Ubuntu Server, בגרסה עשרים וארבע
   - שמונה ליבות, שישה עשר ג'יגה זיכרון, דיסק של חמישים ג'יגה
   - כתובת קבועה ברשת הפנימית, ושם בכתובות של החברה. נקרא לו `<SERVER-NAME>`
   - התחברות בחיבור SSH עם משתמש שיכול להריץ `sudo`
   - עשרים ג'יגה ב־Object Storage, לגיבויים
2. **ServiceNow** ממנהל ServiceNow:
   - הכתובת של המערכת של החברה
   - משתמש API לקריאה בלבד, וסיסמה שלו
   - אזור הזמן של המשתמש הזה חייב להיות ישראל
   - המזהה, שנקרא sys_id, של כל אחת מארבע ההגדרות האלה: Priority Low, Priority Moderate, Priority High - Iron Swords, Priority Critical - Iron Swords
   - הרשאת קריאה בלבד לטבלאות האלה:

<div dir="ltr">

```text
incident, problem, sc_req_item, change_request, sys_journal_field, sys_attachment
kb_category, task_sla, sys_user_group
u_perform_change, u_risk_management, u_roll_back, u_total_roll_back
u_list_activity_promotions, u_preliminary_actions_preparations
sys_db_object, sys_dictionary, sys_choice, sys_ui_list, sys_ui_list_element
sys_ui_related_list, sys_ui_related_list_entry
```

</div>

3. **Grafana** ממנהל Grafana: הכתובת, טוקן של Service account בהרשאת Viewer, המזהה של הדשבורד, מספר הפאנל, ושם המשתנה שמכיל את האתרים.
4. **שירותי AI** ממי שמפעיל אותם בחברה: כתובת השער, מפתח, שמות שני המודלים, וכתובת https של שירות ה־embedding אם יש. אפשר להוסיף אותם אחר כך, והמערכת עובדת גם בלעדיהם.
5. **תעודת אבטחה** לשם של השרת, קובץ תעודה וקובץ מפתח, מצוות האבטחה.
6. **רשת**: השרת מגיע ב־HTTPS אל ServiceNow, אל Grafana ואל שער ה־AI. המשתמשים מגיעים אליו בפורט ארבע מאות ארבעים ושלוש.

## שלב אחד. להתחבר לשרת

**איפה:** על המחשב שלך, ב־PowerShell.

<div dir="ltr">

```powershell
ssh <YOUR-USER>@<SERVER-NAME>
```

</div>

מקלידים את הסיסמה כשמבקשים. משם והלאה כל פקודה היא **על השרת**, עד שכתוב אחרת.

## שלב שניים. להתקין תוכנות על השרת

<div dir="ltr">

```bash
sudo apt update
sudo apt install -y git unzip curl nginx apache2-utils openssl python3-venv python3-pip docker.io docker-compose-v2
sudo systemctl enable --now docker
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs
sudo timedatectl set-timezone Asia/Jerusalem
timedatectl
```

</div>

**מה אמור לקרות:** בפקודה האחרונה מופיעה השורה `System clock synchronized: yes`. אם כתוב no, מבקשים מצוות הענן להפעיל סנכרון שעון. המערכת מחשבת חלונות זמן, ושעון לא נכון גורם לנתונים חסרים.

אם לשרת אין גישה לאינטרנט, מבקשים מצוות הענן כתובות פנימיות להורדת חבילות של apt, של pip, של npm ושל Docker.

## שלב שלוש. להעביר את הקוד לשרת

**איפה:** על המחשב שלך, ב־PowerShell. הפקודות אורזות את התיקייה בלי הסיסמאות ובלי קבצים כבדים.

<div dir="ltr">

```powershell
cd "C:\VSCode Projects\CloudVision"
$files = git ls-files -co --exclude-standard | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
[IO.File]::WriteAllLines("$env:TEMP\cv-files.txt", $files)
tar -a -c -f "$env:TEMP\cloudvision.zip" -T "$env:TEMP\cv-files.txt"
scp "$env:TEMP\cloudvision.zip" <YOUR-USER>@<SERVER-NAME>:/tmp/cloudvision.zip
```

</div>

**איפה:** עכשיו על השרת.

<div dir="ltr">

```bash
sudo mkdir -p /opt/cloudvision
sudo chown "$USER":"$USER" /opt/cloudvision
unzip -q /tmp/cloudvision.zip -d /opt/cloudvision
ls /opt/cloudvision
```

</div>

**מה אמור לקרות:** הרשימה כוללת את התיקיות `backend`, `frontend`, `docs` ואת הקובץ `.env.example`.

## שלב ארבע. להתקין את הצד האחורי

<div dir="ltr">

```bash
cd /opt/cloudvision/backend
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.lock.txt
.venv/bin/pip install --no-deps -e .
```

</div>

ההתקנה לוקחת כמה דקות. הודעות WARNING על גרסת pip אפשר להתעלם מהן. אם ההתקנה נכשלת על חבילה אחת, מריצים במקום שתי הפקודות האחרונות את הפקודה `.venv/bin/pip install -e .` ושולחים לי את ההודעה.

## שלב חמש. לכתוב את קובץ ההגדרות

זה השלב החשוב ביותר. כאן נכתבים כל הערכים של החברה.

<div dir="ltr">

```bash
cd /opt/cloudvision
cp .env.example .env
chmod 600 .env
nano .env
```

</div>

**איך עורכים ב־nano.** החצים מזיזים את הסמן. מקלידים כרגיל. שומרים עם Ctrl ו־O ואז Enter. יוצאים עם Ctrl ו־X. מחפשים טקסט עם Ctrl ו־W.

הקובץ בנוי משני חלקים. החלק הראשון, למעלה, הוא כל מה שכותבים, ורק זה. החלק השני, למטה, הוא ברירות המחדל: כל שורה בו כבויה, ואין מה לכתוב בה. בחלק הראשון יש שורות שמתחילות ב־`# COMPANY:`. מתחת לכל אחת כתוב מה לשים בשורה שאחריה.

אלה השורות לשנות, והערכים שלהן:

<div dir="ltr">

```text
APP_ENV=production
DEPLOYMENT_PROFILE=company
FRONTEND_ORIGIN=https://<SERVER-NAME>

POSTGRES_PASSWORD=<A-LONG-PASSWORD>
DATABASE_URL=postgresql+psycopg://cloudvision:<A-LONG-PASSWORD>@127.0.0.1:5433/cloudvision

SERVICENOW_URL=https://<COMPANY>.service-now.com
SERVICENOW_USERNAME=<API-USER>
SERVICENOW_PASSWORD=<API-PASSWORD>
FIRST_RESPONSE_SLA_SYS_IDS=<ID-LOW>,<ID-MODERATE>,<ID-HIGH>,<ID-CRITICAL>

GRAFANA_URL=https://<GRAFANA-HOST>
GRAFANA_SERVICE_ACCOUNT_TOKEN=<TOKEN>
GRAFANA_DCI_DASHBOARD_UID=<DASHBOARD-UID>
GRAFANA_DCI_PANEL_IDS=<PANEL-NUMBER>
GRAFANA_DCI_SITE_VARIABLE=<VARIABLE-NAME>

AI_DATA_POLICY=company_internal_allowed
```

</div>

**כללים לכתיבה**

- הסיסמה של בסיס הנתונים היא סיסמה חדשה שאתה ממציא, ארוכה. כותבים את אותה סיסמה בשתי השורות. בלי רווחים, ובלי הסימנים `@` ו־`/` ו־`#` ו־`%` בתוכה.
- הכתובת של ServiceNow היא רק השרת, בלי נתיב אחריו.
- מזהה SLA הוא שלושים ושניים תווים, ספרות ואותיות a עד f. מוצאים אותו כך: פותחים את ההגדרה ב־ServiceNow, לוחצים קליק ימני על הכותרת של הטופס, ובוחרים Copy sys_id.
- ארבעת המזהים נכתבים בשורה אחת של `FIRST_RESPONSE_SLA_SYS_IDS`, מופרדים בפסיק, בלי רווחים. הסדר לא משנה. בלי המזהים המערכת לא קוראת את הטבלה task_sla בכלל.
- שורה בלי ערך נשארת ריקה, בלי להימחק.
- שמות העמודות ש־Grafana של החברה מחזיר, ומספר האתרים, כנראה שונים מהדוגמה. את ארבע השורות שמתחת לזה בחלק הראשון, `GRAFANA_DCI_FIELDS` ו־`GRAFANA_DCI_FAMILY_VALUES` ו־`GRAFANA_DCI_STATUS_VALUES` ו־`DCI_EXPECTED_SITE_COUNT`, כותבים רק אחרי שרואים מה Grafana מחזיר: כותבים את הכתובת והטוקן, מריצים `python -m app.jobs.grafana_inspect`, ופותחים את סמל בסיס הנתונים שבראש האתר ואת הכרטיס של Grafana. בחלון יש כל לוח, כל פאנל וכל שדה עם הסוג שלו, ובדיקה של ההגדרות מול מה שחזר.
- את שורות ה־AI וה־embedding משאירים כמו שהן עכשיו. הן מגיעות בשלב תשע.
- הקובץ הזה לא עולה ל־git ולא נשלח באימייל. הוא מכיל סיסמאות.

## שלב שש. להפעיל את בסיס הנתונים

<div dir="ltr">

```bash
cd /opt/cloudvision
sudo docker compose up -d db
sudo docker compose ps
```

</div>

**מה אמור לקרות:** אחרי חצי דקה, בעמודה STATUS כתוב `healthy`. הסיסמה של בסיס הנתונים נקבעת ברגע הראשון. אם שינית אותה אחר כך, צריך למחוק את הנפח ולהתחיל מחדש עם הפקודה `sudo docker compose down -v`, שמוחקת את כל הנתונים.

## שלב שבע. לבנות את הטבלאות ולבדוק

<div dir="ltr">

```bash
cd /opt/cloudvision/backend
.venv/bin/alembic upgrade head
.venv/bin/python -m app.jobs.cloudvision_doctor
```

</div>

**מה אמור לקרות:** הפקודה הראשונה מדפיסה הרבה שורות `Running upgrade`. הפקודה השנייה, הרופא, מדפיסה רשימת בדיקות. בסופה כתוב `0 fail`.

- שורה שמתחילה ב־`FAIL` צריך לתקן. היא אומרת מה חסר.
- שורות `WARN` על הסנכרון הראשון ועל הטעינה הראשונה הן נורמליות עכשיו. הן נעלמות בשלב עשר.
- הרופא לא שולח שום בקשה ל־ServiceNow ולא מדפיס סיסמאות.

אם מופיעה שגיאת הגדרות, היא נותנת את שם השורה שצריך לתקן. את התיקון עושים בקובץ ההגדרות.

**בדיקה ראשונה של ServiceNow.** מבקשים ממנהל ServiceNow להריץ סקריפט קריאה בלבד אחד, שבודק שכל השדות שהמערכת צריכה קיימים אצלם:

<div dir="ltr">

```bash
.venv/bin/python -m app.jobs.servicenow_request_audit --metadata-script
```

</div>

הפקודה מדפיסה סקריפט. מנהל ServiceNow מדביק אותו ב־Scripts - Background, מריץ, ושומר בקובץ את השורה היחידה שמתחילה ב־`CLOUDVISION_FIELD_AUDIT`. את הקובץ מעלים לשרת, ובודקים:

<div dir="ltr">

```bash
.venv/bin/python -m app.jobs.servicenow_request_audit --check-metadata field_audit.txt
```

</div>

## שלב שמונה. האתר

**א. בונים את האתר.**

<div dir="ltr">

```bash
cd /opt/cloudvision/frontend
npm ci
VITE_API_BASE_URL=/api npm run build
ls dist
```

</div>

**מה אמור לקרות:** בתיקייה `dist` יש את הקובץ `index.html`. הערך `/api` נכתב לתוך האתר בזמן הבנייה. אם משנים אותו, בונים שוב.

**ב. התעודה.** מעתיקים את שני הקבצים שקיבלת מצוות האבטחה:

<div dir="ltr">

```bash
sudo mkdir -p /etc/ssl/cloudvision
sudo cp <CERTIFICATE-FILE> /etc/ssl/cloudvision/server.crt
sudo cp <KEY-FILE> /etc/ssl/cloudvision/server.key
sudo chmod 600 /etc/ssl/cloudvision/server.key
```

</div>

לבדיקה בלבד, בלי תעודה של החברה, אפשר ליצור תעודה עצמית. הדפדפן יזהיר ממנה, והשרת לא יסמוך עליה לשירות ה־embedding:

<div dir="ltr">

```bash
sudo openssl req -x509 -nodes -days 365 -newkey rsa:2048 -keyout /etc/ssl/cloudvision/server.key -out /etc/ssl/cloudvision/server.crt -subj "/CN=<SERVER-NAME>" -addext "subjectAltName=DNS:<SERVER-NAME>"
```

</div>

**ג. מגדירים את nginx.** בפקודה שמתחילה ב־`sudo sed` מחליפים את `cloudvision.mycompany.com` בשם האמיתי של השרת.

<div dir="ltr">

```bash
sudo tee /etc/nginx/sites-available/cloudvision > /dev/null <<'EOF'
server {
    listen 80;
    server_name SERVER_NAME_HERE;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name SERVER_NAME_HERE;

    ssl_certificate     /etc/ssl/cloudvision/server.crt;
    ssl_certificate_key /etc/ssl/cloudvision/server.key;

    root /opt/cloudvision/frontend/dist;
    index index.html;
    client_max_body_size 100m;

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_read_timeout 300s;
    }

    location / {
        try_files $uri /index.html;
    }
}

server {
    listen 8443 ssl;
    server_name SERVER_NAME_HERE;

    ssl_certificate     /etc/ssl/cloudvision/server.crt;
    ssl_certificate_key /etc/ssl/cloudvision/server.key;

    location / {
        proxy_pass http://127.0.0.1:8081;
        proxy_read_timeout 300s;
    }
}
EOF

sudo sed -i "s/SERVER_NAME_HERE/cloudvision.mycompany.com/g" /etc/nginx/sites-available/cloudvision
sudo ln -sf /etc/nginx/sites-available/cloudvision /etc/nginx/sites-enabled/cloudvision
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
```

</div>

**מה אמור לקרות:** `nginx -t` מדפיס `syntax is ok`. הבלוק האחרון, בפורט שמונה אלפים ארבע מאות ארבעים ושלוש, נחוץ רק אם מפעילים embedding על השרת הזה בשלב תשע.

**ד. חומת אש.** פותחים רק את הפורטים הנחוצים. הפורט של ה־embedding נשאר סגור לרשת, והשרת עצמו מגיע אליו. הפקודה האחרונה שואלת אם להמשיך, ועונים y.

<div dir="ltr">

```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

</div>

אם לחברה יש חומת אש משלה, מבקשים ממנה לפתוח רק את הפורטים האלה.

**ה. סיסמה לאתר, אם רוצים.** יוצרים משתמש וסיסמה:

<div dir="ltr">

```bash
sudo htpasswd -c /etc/nginx/cloudvision.htpasswd <A-USER-NAME>
```

</div>

ומוסיפים שתי שורות לבלוק של פורט ארבע מאות ארבעים ושלוש בקובץ `/etc/nginx/sites-available/cloudvision`, מעל השורה `location /api/`:

<div dir="ltr">

```text
    auth_basic "CloudVision";
    auth_basic_user_file /etc/nginx/cloudvision.htpasswd;
```

</div>

אחר כך מריצים שוב את שתי הפקודות האחרונות של סעיף ג.

## שלב תשע. שירותי ה־AI

כשהמערכת רצה בפרופיל של החברה, כל כתובת AI חייבת להתחיל ב־https. השם של השרת שלה חייב להופיע ב־`AI_INTERNAL_HOST_ALLOWLIST`. כתובת על אותו שרת, כמו `http://127.0.0.1:8081`, נדחית כבר בהפעלה. מי שאין לו עדיין פרטי AI מדלג על השלב הזה, והמערכת עובדת בלעדיו.

**א. שער ה־AI של החברה.** הכתובת בלי `/v1` בסופה. פותחים את הקובץ שוב עם `nano /opt/cloudvision/.env` וממלאים:

<div dir="ltr">

```text
AI_LLM_BASE_URL=https://<GATEWAY-HOST>
AI_LLM_API_KEY=<KEY>
AI_ASSISTANT_MODEL=<MODEL-NAME>
AI_CLASSIFIER_MODEL=<MODEL-NAME>
AI_INTERNAL_HOST_ALLOWLIST=<GATEWAY-HOST>,<EMBEDDING-HOST>
```

</div>

**ב. שירות ה־embedding.** זה השירות שמאפשר חיפוש לפי משמעות. יש שתי דרכים.

**אם יש בחברה שירות כזה**, כותבים את הכתובת שלו:

<div dir="ltr">

```text
EMBEDDING_BACKEND=openai-compatible
EMBEDDING_BASE_URL=https://<EMBEDDING-HOST>
EMBEDDING_MODEL=<MODEL-NAME>
EMBEDDING_DIMENSION=<NUMBER>
```

</div>

**אם אין**, מפעילים אחד על השרת הזה. הוא צורך כשבעה ג'יגה זיכרון. קודם מוסיפים ל־`.env` שורה אחת, ומכינים תיקייה למודל:

<div dir="ltr">

```text
EMBEDDING_CACHE_DIR=/var/lib/cloudvision/e5
```

</div>

<div dir="ltr">

```bash
sudo mkdir -p /var/lib/cloudvision/e5
cd /opt/cloudvision
sudo docker compose up -d embeddings
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8081/health
```

</div>

בפעם הראשונה הוא מוריד מודל של כשני ג'יגה, וזה לוקח כמה דקות. הפקודה האחרונה מדפיסה `200` כשהשירות מוכן. הכתובת https שלו כבר מוכנה מ־nginx בשלב שמונה, ולכן כותבים ב־`.env`:

<div dir="ltr">

```text
EMBEDDING_BACKEND=openai-compatible
EMBEDDING_BASE_URL=https://<SERVER-NAME>:8443
EMBEDDING_MODEL=intfloat/multilingual-e5-large-instruct
EMBEDDING_DIMENSION=1024
AI_INTERNAL_HOST_ALLOWLIST=<GATEWAY-HOST>,<SERVER-NAME>
```

</div>

בלי חיפוש, כלומר עם `EMBEDDING_BACKEND=disabled`, כל שאר המערכת עובדת. רק החיפוש לפי משמעות לא.

בודקים שההגדרות נטענות:

<div dir="ltr">

```bash
cd /opt/cloudvision/backend
.venv/bin/python -m app.jobs.cloudvision_doctor
```

</div>

## שלב עשר. הסנכרון הראשון

הסנכרון הראשון טוען מ־ServiceNow את כל הרשומות של השנה האחרונה. הוא רק קורא, ולא משנה דבר ב־ServiceNow. עד שהוא מסתיים, הסנכרון השעתי ממתין.

**נתוני SLA.** התגובה הראשונה לכל טיקט נקראת מהטבלה task_sla. המערכת מבקשת רק את השורות שהושלמו של ארבע ההגדרות Priority, ושומרת לכל טיקט רגע אחד בלבד: הסוף של המחזור הראשון. מהשורות עצמן לא נשמר דבר. כל שנה של טיקטים תופסת כשלושה מגה בבסיס הנתונים. אין צורך לערוך את קובץ ההגדרות. ארבעת המזהים כבר כתובים בקובץ `.env` משלב חמש, ועד שיכתבו שם הטבלה לא נקראת בכלל.

לפני הסנכרון הראשון מוודאים שמשתמש ה־API יכול לקרוא את task_sla, כולל השדות task, sla, stage, start_time, end_time ו־sys_updated_on. אם אין לו הרשאה, הסנכרון הראשון יכשל על הטבלה הזאת ויאמר זאת, והשאר ימשיך. כרטיס False Urgent נשאר כבוי בחברה.

אחרי הסנכרון הראשון מריצים את `doctor` ומסתכלים בקבוצה `first response`. היא מראה כמה טיקטים קיבלו תגובה ראשונה, ואת מוני הריצה. אם הסנכרון הראשון לא קרא אף שורה, ה־doctor מזהיר על כך. הסיבה היא מזהי SLA שגויים, או שהערך של Stage בשורה שהושלמה אינו `completed`. המספר `multi_definition_cycles` הוא כמה טיקטים שינו עדיפות אחרי הפתיחה, והמספר `later_cycle` הוא כמה שורות לא נשמרו כי הן מחזורים מאוחרים.

**איפה:** על השרת.

<div dir="ltr">

```bash
cd /opt/cloudvision/backend
.venv/bin/python -m app.jobs.activity_children_sync --discover --accept
.venv/bin/python -m app.jobs.servicenow_general_sync --dry-run
```

</div>

הפקודה הראשונה מזהה את הטבלאות הקשורות לפעילויות. השנייה לא כותבת כלום. היא מדפיסה כמה רשומות יש בכל טבלה. משווים למספרים שציפית להם, ורק אז ממשיכים לטעינה בפועל:

<div dir="ltr">

```bash
.venv/bin/python -m app.jobs.servicenow_general_sync --confirm
.venv/bin/python -m app.jobs.refresh_record_facts
```

</div>

**מה אמור לקרות:** הטעינה נמשכת דקות, לא שעות. בסופה כל טבלה נרשמת כטעונה. אם החיבור נפל באמצע, מריצים שוב את אותה פקודה והיא ממשיכה מהמקום שעצרה.

**מהות תקלות ומהות פעילויות.** הפקודה `refresh_record_facts` שואלת את המודל מה סוג כל תקלה ומה סוג כל פעילות. הסנכרון הראשון עצמו טוען את הפעילויות עם סוג ברירת מחדל ולא שואל את המודל, ולכן בלי השלב הזה כל הפעילויות נראות כתחזוקה. כל הרצה שואלת על עד מאתיים רשומות מכל סוג, והסנכרון השעתי ממשיך לבד. כדי לסיים הכל עכשיו, מריצים:

<div dir="ltr">

```bash
.venv/bin/python -m app.jobs.refresh_record_facts --only problem_nature --drain
.venv/bin/python -m app.jobs.refresh_record_facts --only activity_nature --drain
```

</div>

כל רשומה לוקחת כמה שניות. רשומה שהמודל ענה עליה משהו שאינו ברשימה הסגורה נשארת ממתינה ותישאל שוב.

**אם טבלה נכשלה עם 403**, חסרה הרשאת קריאה לטבלה הזאת. מבקשים ממנהל ServiceNow להוסיף אותה, ואז מריצים שוב את אותה פקודה של הטעינה.

**החיפוש הראשון.** בונים אותו פעם אחת. אם בשלב תשע הפעלת embedding, זה הזמן. הבנייה לוקחת כמה שעות, ולכן מריצים אותה ברקע:

<div dir="ltr">

```bash
.venv/bin/python -m app.jobs.build_search_index --dry-run
nohup .venv/bin/python -m app.jobs.build_search_index --confirm > /tmp/index.log 2>&1 &
tail -f /tmp/index.log
```

</div>

יוצאים מהצפייה בלוג עם Ctrl ו־C. הבנייה ממשיכה גם כשסוגרים את החלון. אחרי שהחיפוש נבנה, הסנכרון השעתי מעדכן אותו לבד.

## שלב אחד עשר. להפעיל את המערכת לצמיתות

עכשיו הופכים את ה־API ואת ה־scheduler לשירותים. הם עולים לבד כשהשרת מתאתחל, ועולים מחדש אם נפלו.

<div dir="ltr">

```bash
sudo tee /etc/systemd/system/cloudvision-api.service > /dev/null <<'EOF'
[Unit]
Description=CloudVision API
After=network-online.target docker.service
Wants=network-online.target

[Service]
User=SERVICE_USER_HERE
WorkingDirectory=/opt/cloudvision/backend
Environment=SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
ExecStart=/opt/cloudvision/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 4
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/cloudvision-scheduler.service > /dev/null <<'EOF'
[Unit]
Description=CloudVision scheduler
After=network-online.target docker.service
Wants=network-online.target

[Service]
User=SERVICE_USER_HERE
WorkingDirectory=/opt/cloudvision/backend
Environment=SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
ExecStart=/opt/cloudvision/backend/.venv/bin/python -m app.jobs.cloudvision_scheduler
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF

sudo sed -i "s/SERVICE_USER_HERE/$USER/" /etc/systemd/system/cloudvision-api.service /etc/systemd/system/cloudvision-scheduler.service
sudo systemctl daemon-reload
sudo systemctl enable --now cloudvision-api cloudvision-scheduler
sudo systemctl status cloudvision-api cloudvision-scheduler --no-pager
curl -s http://127.0.0.1:8000/api/health
```

</div>

**מה אמור לקרות:** בשני השירותים כתוב `active (running)`. הפקודה האחרונה מדפיסה שורה שמתחילה ב־`{"status":"ok"`.

השורה עם `SSL_CERT_FILE` גורמת למערכת לסמוך על תעודות החברה שמותקנות בשרת. בלעדיה, ההודעה `certificate verify failed` מופיעה בכל קריאה לכתובת https פנימית.

## שלב שנים עשר. בדיקה אחרונה

**איפה:** על השרת.

<div dir="ltr">

```bash
cd /opt/cloudvision/backend
.venv/bin/python -m app.jobs.cloudvision_doctor
sudo systemctl is-active cloudvision-api cloudvision-scheduler nginx docker
```

</div>

**מה אמור לקרות:** הרופא מסיים ב־`0 fail`, ובשורות של הטבלאות כתוב `loaded by the general sync`. הפקודה השנייה מדפיסה `active` ארבע פעמים.

**בדפדפן:** פותחים `https://<SERVER-NAME>`.

- עמוד הכרטיסים מראה נתונים.
- בכותרת העליונה, ליד הקישור ל־ServiceNow, לוחצים על החלון שמציג את בקשות ה־GET לטבלאות. בלשונית "סנכרון כללי" רואים את כל הטבלאות וכמה שורות נקראו. בלשונית "סנכרון שעתי" רואים את הבקשה האחרונה של כל טבלה.
- אחרי שעה, בלשונית "סנכרון שעתי" נוספת בקשה חדשה לכל טבלה.

מסיימים כאן. המערכת רצה.

## בחיי היום יום

**לראות שהכול תקין.** על השרת:

<div dir="ltr">

```bash
cd /opt/cloudvision/backend
.venv/bin/python -m app.jobs.cloudvision_doctor
curl -s http://127.0.0.1:8000/api/sync/health
sudo journalctl -u cloudvision-scheduler -n 40 --no-pager
```

</div>

השורה של `sync/health` מדפיסה `"state":"ok"` כשהסנכרון השעתי חי, ואת מספר הדקות שהוא מאחר.

**להפעיל מחדש**, אחרי כל שינוי בקובץ ההגדרות:

<div dir="ltr">

```bash
sudo systemctl restart cloudvision-api cloudvision-scheduler
```

</div>

**לעדכן גרסה.** על המחשב שלך מכינים קובץ חדש כמו בשלב שלוש ומעלים אותו. על השרת:

<div dir="ltr">

```bash
cd /opt/cloudvision
unzip -o -q /tmp/cloudvision.zip -d /opt/cloudvision
cd backend
.venv/bin/pip install -r requirements.lock.txt
.venv/bin/alembic upgrade head
cd ../frontend
npm ci
VITE_API_BASE_URL=/api npm run build
sudo systemctl restart cloudvision-api cloudvision-scheduler
```

</div>

קובץ ההגדרות לא נמצא בקובץ הזיפ, ולכן העדכון לא נוגע בו.

**גיבוי יומי.** פעם בלילה, ושמירה של ארבעה עשר עותקים. את הקובץ מעתיקים ל־Object Storage בכלי שהחברה נותנת.

<div dir="ltr">

```bash
sudo mkdir -p /var/backups/cloudvision
sudo crontab -e
```

```text
0 2 * * * docker exec cloudvision-db pg_dump -U cloudvision -Fc cloudvision > /var/backups/cloudvision/cloudvision-$(date +\%F).dump
30 2 * * * find /var/backups/cloudvision -name "cloudvision-*.dump" -mtime +14 -delete
```

</div>

## אם משהו לא עובד

- **המערכת לא עולה, וההודעה מזכירה `AI_INTERNAL_HOST_ALLOWLIST` או https.** כתובת AI בפרופיל של החברה חייבת להיות https, והשם שלה חייב להופיע ברשימה. ראו שלב תשע.
- **`certificate verify failed`.** התעודה של החברה לא מותקנת בשרת. מבקשים מצוות הענן להתקין אותה, ומריצים `sudo update-ca-certificates` ואז הפעלה מחדש. תעודה עצמית לא תעבוד לשירות ה־embedding.
- **`401` מ־ServiceNow.** השם או הסיסמה בקובץ ההגדרות שגויים.
- **`403` על טבלה.** חסרה הרשאת קריאה לטבלה. החלון של בקשות ה־GET אומר איזו.
- **האתר נפתח אבל ריק.** בודקים אם ה־API עונה, עם `curl -s http://127.0.0.1:8000/api/health`. אם הוא עונה, הבעיה ב־nginx, ובודקים אותו עם `sudo nginx -t` ועם הלוג שלו.
- **אין נתונים חדשים אחרי שעה.** מריצים את הרופא. אם כתוב שהסבבים ממתינים לסנכרון הראשון, מריצים את שלב עשר. בלוג של ה־scheduler תופיע בכל סבב המילה `waiting_for_general_sync`.
- **הסנכרון הראשון נעצר.** מריצים שוב את אותה פקודה, והיא ממשיכה.
- **הדיסק מלא.** בודקים עם `df -h`, ומבקשים הגדלה של דיסק הנתונים.

## כל המשתנים, בקצרה

הרשימה המלאה, עם הסבר לכל משתנה, נמצאת בקובץ `.env.example` שבתיקייה הראשית. כל משתנה שלא מופיע בשלב חמש ובשלב תשע נשאר כמו שהוא. הוא כבוי בחלק השני של הקובץ, והערך שכתוב לידו הוא הערך שהמערכת משתמשת בו.

</div>
