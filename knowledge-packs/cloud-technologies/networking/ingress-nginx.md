# NGINX Ingress Controller — ניתוב Ingress, סיום TLS ושגיאות 502/503/504

## תשובה קצרה בעברית

NGINX Ingress Controller הוא בקר Ingress ב־Kubernetes שמשתמש ב־NGINX כנתב: הוא קורא אובייקטי Ingress ומגדיר ב־NGINX ניתוב לפי שם מארח ונתיב, סיום TLS ופרמטרים כמו timeouts וגודל גוף בקשה. חשוב להבחין בין שני פרויקטים בעלי שם דומה: `ingress-nginx` של קהילת Kubernetes, שהוכרז כפרויקט בפרישה (התחזוקה במאמץ סביר הסתיימה במרץ 2026, ואין בו שחרורים ותיקוני אבטחה נוספים), לבין NGINX Ingress Controller של F5 NGINX, שהוא פרויקט נפרד שעדיין מתוחזק. הכיוון הרשמי של Kubernetes לניתוב חדש הוא Gateway API.

## איך זה עובד

- הבקר רץ כ־Deployment או DaemonSet באשכול (לעיתים מאחורי Service מסוג LoadBalancer שמקבל כתובת חיצונית).
- הוא עוקב אחרי אובייקטי Ingress ו־Service ו־EndpointSlices, מייצר מהם הגדרות NGINX, ומרענן את NGINX אוטומטית.
- בקשה מגיעה לבקר, הוא בוחר כלל לפי `host` ו־`path`, ומעביר ל־Pod ישירות (לרוב) או דרך ה־Service.
- `IngressClass` ו־`ingressClassName` קובעים איזה בקר מטפל באובייקט – כשיש כמה בקרים באשכול, חייבים להגדיר אותו.

## הגדרות נפוצות

- **TLS.** סוד מסוג `kubernetes.io/tls` עם תעודה ומפתח, מוזכר ב־`spec.tls`. הבקר יכול לסיים TLS ולדבר HTTP עם ה־backend, או להצפין מחדש.
- **annotations** (בבקר הקהילתי: `nginx.ingress.kubernetes.io/...`): שכתוב נתיב, `proxy-body-size`, `proxy-read-timeout`, הפניית HTTPS, אימות בסיסי, הגבלת קצב, רשימות מותרות לפי IP (allowlist). ה־annotations שונים בין שני הפרויקטים ואינם ניידים.
- **קיבולת.** מספר עותקי בקר, משאבי CPU וזיכרון, מספר חיבורים בו־זמנית (`worker_connections`) ו־keepalive לשרתים אחוריים.

## מצב הפרויקט (נכון לשנת 2026)

הודעת פרישה של `ingress-nginx` הקהילתי פורסמה בנובמבר 2025, והתחזוקה כמיטב היכולת הסתיימה במרץ 2026. אפשרויות ההגירה: מעבר ל־Gateway API עם מימוש כמו Envoy Gateway, Cilium, Istio או מימוש של הספק; מעבר לבקר אחר שנתמך (Traefik, HAProxy Ingress, NGINX Ingress Controller של F5); או שימוש בבקר מנוהל של הפלטפורמה. אין להניח ש"NGINX Ingress" פירושו הפרויקט שפרש – בדקו איזה בקר מותקן (`kubectl get ingressclass`, תמונת הקונטיינר).

## כשלים נפוצים ואבחון

- **502 Bad Gateway** – הבקר לא קיבל תשובה תקינה מה־Pod: ה־Pod קרס או מופעל מחדש, הפורט ב־Service שגוי, פרוטוקול לא תואם (HTTP מול HTTPS אל ה־backend), או חיבור נסגר באמצע. בדקו `kubectl get endpoints`, לוגי ה־Pod ולוגי הבקר.
- **503 Service Unavailable** – אין נקודות קצה מוכנות: selector שגוי או readiness נכשלת.
- **504 Gateway Timeout** – ה־backend לא ענה בזמן; השוו את `proxy-read-timeout` לזמן התגובה האמיתי.
- **413 Request Entity Too Large** – `proxy-body-size` קטן מדי.
- **404 מהבקר** – אין כלל תואם: host או path שגויים, `pathType`, או `ingressClassName` חסר.
- **שגיאות תעודה** – סוד TLS חסר או לא תואם לשם המארח, תעודה שפג תוקפה, או שרשרת חסרה.
- **אחרי עדכון הגדרה** – בדקו בלוגי הבקר שהגדרת ה־NGINX החדשה נטענה בלי שגיאות, כי הגדרה שגויה אינה מוחלת והישנה נשארת בתוקף.

## מה בודקים כשיש אי־התאמה

`kubectl describe ingress` (הכללים והאירועים), `kubectl get svc,endpoints`, לוגי הבקר (קוד תגובה ו־upstream), בדיקת הגישה ל־Service ישירות מתוך האשכול כדי להפריד בין בעיית ניתוב לבעיית אפליקציה.

## אמירות נפוצות – מתי נכון ומתי לא

- "Ingress הוא רכיב של Kubernetes שעובד לבד" – נדרש בקר מותקן.
- "NGINX Ingress פרש" – נכון לפרויקט הקהילתי `ingress-nginx`, לא ל־NGINX Ingress Controller של F5.
- "אפשר להעביר annotations בין בקרים" – לא; הם ייחודיים לכל בקר.

## מונחים באנגלית וכינויים

NGINX Ingress Controller, ingress-nginx, Ingress, IngressClass, annotation, TLS termination, proxy-body-size, proxy-read-timeout, 502, 503, 504, 413, Gateway API, Envoy Gateway, Traefik, HAProxy Ingress. בעברית: בקר כניסה, נג'ינקס אינגרס, סיום TLS, שער.

## מקורות לבדיקה

- ההודעה על פרישת Ingress NGINX – https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/
- Ingress ב־Kubernetes – https://kubernetes.io/docs/concepts/services-networking/ingress/
- בקרי Ingress – https://kubernetes.io/docs/concepts/services-networking/ingress-controllers/
- NGINX Ingress Controller של F5 – https://docs.nginx.com/nginx-ingress-controller/
