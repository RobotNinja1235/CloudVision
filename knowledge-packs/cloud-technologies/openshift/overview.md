# OpenShift — פלטפורמת Kubernetes של Red Hat

## תשובה קצרה בעברית

OpenShift היא פלטפורמת קונטיינרים ארגונית של Red Hat שבנויה על Kubernetes. היא מוסיפה לליבת Kubernetes רכיבים משולבים: ניהול ועדכון של האשכול כולו באמצעות Operators, מערכת הפעלה לצמתים שמנוהלת מרכזית, מדיניות אבטחה מחמירה כברירת מחדל (Security Context Constraints), ניתוב חיצוני באמצעות Routes, רישום תמונות פנימי, קונסולת ניהול וניטור מובנה. אפליקציה שרצה על Kubernetes בדרך כלל תרוץ גם עליה, אבל ברירות המחדל המחמירות עלולות לחסום קונטיינרים שדורשים הרשאות רחבות, כמו הרצה כמשתמש root.

## מה OpenShift מוסיפה על Kubernetes

- **Operators לניהול האשכול.** רכיבי הפלטפורמה עצמם (רשת, ניטור, אימות, רישום תמונות, ניתוב, עדכוני גרסה) מנוהלים על ידי Cluster Operators. הפקודה `oc get clusteroperators` (בקיצור `oc get co`) מראה אם כל אחד זמין ותקין (`Available`), מתקדם (`Progressing`) או פגום (`Degraded`).
- **עדכוני גרסה מנוהלים.** Cluster Version Operator מעדכן את כל האשכול בשלבים מתוך ערוצי עדכון, ובכללם את מערכת ההפעלה של הצמתים.
- **מערכת הפעלה לצמתים.** צמתים רצים על Red Hat Enterprise Linux CoreOS (RHCOS), מערכת כמעט בלתי משתנה שהתצורה שלה מנוהלת באמצעות Machine Config Operator, ולכן לא משנים אותה בהתחברות ידנית לצומת.
- **ניהול תשתית.** ה־Machine API יכול ליצור צמתים (MachineSet) בפלטפורמות נתמכות.
- **רשת.** תוסף הרשת (CNI) שמוגדר כברירת מחדל הוא OVN-Kubernetes.
- **אימות והרשאות.** שרת OAuth מובנה שמתחבר לספקי זהות (LDAP, OIDC ועוד), ו־RBAC מורחב.
- **ניטור.** חבילת ניטור מבוססת Prometheus ו־Alertmanager מותקנת כברירת מחדל לרכיבי הפלטפורמה.

## Projects ו־Security Context Constraints

- **Project** הוא מרחב שמות (namespace) של Kubernetes עם מטא־נתונים נוספים ובקרת גישה.
- **SCC (Security Context Constraints)** קובעת מה Pod רשאי לעשות: באיזה משתמש לרוץ, אילו יכולות לינוקס יש לו, אילו כרכים יש לו. ברירת המחדל מחמירה: ה־Pod מקבל מזהה משתמש אקראי בטווח שהוקצה למרחב השמות, ולא root. קונטיינר שנבנה לרוץ כ־root יקרוס או לא יעלה, ולעיתים מופיעה שגיאה כמו `unable to validate against any security context constraint`. הפתרון הנכון הוא להתאים את התמונה (ולא להרחיב הרשאות בלי בדיקה).

## ניתוב חיצוני: Route ו־Ingress

- **Route** הוא אובייקט של OpenShift שחושף Service בשם מארח מחוץ לאשכול. הוא מוגש על ידי נתב מבוסס HAProxy שמנוהל על ידי Ingress Operator.
- ל־Route יש אפשרויות סיום TLS מובנות: edge (סיום בנתב), passthrough (הנתב מעביר את ה־TLS כמות שהוא) ו־re-encrypt (סיום והצפנה מחדש מול ה־backend).
- אובייקטי Ingress הרגילים של Kubernetes נתמכים: הפלטפורמה יוצרת עבורם Routes. הגרסאות העדכניות תומכות גם ב־Gateway API.
- **הגדלת קיבולת.** אפשר להגדיל את מספר ה־replicas של ה־IngressController או לפצל לכמה בקרים (sharding) לפי תוויות.
- **שגיאה נפוצה.** עמוד `Application is not available` מהנתב (קוד 503): אין Pod מוכן מאחורי ה־Service, או שה־Route מצביע על Service או פורט שגויים. תקלה בתעודה מתבטאת בשגיאת TLS ולא בעמוד הזה.

## תמונות ובנייה

- **רישום תמונות פנימי**, שבחלק מהפלטפורמות דורש הגדרת אחסון, ו־**ImageStreams** – אובייקט שעוקב אחרי תגיות תמונה ומאפשר להפעיל פריסה אוטומטית כשתמונה מתעדכנת.
- **Source-to-Image (S2I)** ובנייה בתוך האשכול דרך Builds; לצד שיטות מודרניות כמו Tekton (OpenShift Pipelines) ו־GitOps (Argo CD).
- משיכת תמונה מרישום חיצוני דורשת סוד משיכה (pull secret) תקין.

## כלים ואבחון

- `oc` – כלי שורת הפקודה (תואם ל־`kubectl` ועם הרחבות). `oc login`, `oc project`, `oc get pods`, `oc describe`, `oc logs`.
- `oc debug node/<שם>` פותח סביבת ניפוי על צומת; `oc adm must-gather` אוסף מידע אבחון לתמיכה; `oc adm top nodes` מציג שימוש במשאבים.
- בדיקות ראשונות באשכול לא תקין: `oc get co`, `oc get nodes`, `oc get mcp` (קבוצות תצורת מכונות – האם מתבצע עדכון), `oc get csr` (בקשות אישור תעודה ממתינות).
- **עדכון מערכת ההפעלה של צמתי worker** מתבצע בגלילה: כל צומת מתרוקן (drain), מקבל את התצורה החדשה ועולה מחדש. Pod בלי PodDisruptionBudget עלול להיפגע בזמן הריקון, ו־PodDisruptionBudget מחמיר מדי או Pod עם אחסון מקומי עלולים לעכב אותו.

## תקלות נפוצות

- **ImagePullBackOff** – pull secret שגוי, רישום לא נגיש או תמונה שנמחקה.
- **Pod נכשל בגלל SCC** – ראו לעיל.
- **Cluster Operator במצב `Degraded`** – סיבות נפוצות הן תעודות, רשת או משאבים בצומת; הלוגים של ה־operator מצביעים על הסיבה.
- **צומת `NotReady` אחרי עדכון** – בדקו את Machine Config Pool ואת ה־kubelet.
- **פריסה נכשלת** – בדקו אירועים ב־`oc describe`, מגבלות משאבים ו־probes.

## OpenShift ו־Kubernetes – מה אמירה נכונה

- "OpenShift היא Kubernetes" – נכון בליבה; היא מוסיפה ומגבילה.
- "כל קובץ YAML של Kubernetes יעבוד כמו שהוא" – לא תמיד: SCC, ניתוב ו־Operators שונים.
- "OpenShift היא מוצר חינמי" – OpenShift Container Platform היא מוצר מסחרי; הפרויקט הקהילתי נקרא OKD.

## מונחים באנגלית וכינויים

OpenShift, OpenShift Container Platform, OCP, OKD, oc, Route, Ingress Operator, IngressController, SCC, Security Context Constraints, Project, ImageStream, S2I, RHCOS, Machine Config Operator, Cluster Operator, OLM, OVN-Kubernetes, must-gather. בעברית: אופנשיפט, אופן שיפט, פלטפורמת קונטיינרים של רד האט, נתב, מדיניות אבטחה.

## מקורות לבדיקה

- תיעוד OpenShift Container Platform – https://docs.redhat.com/en/documentation/openshift_container_platform/
- Ingress ו־Routes – https://docs.redhat.com/en/documentation/openshift_container_platform/4.20/html/ingress_and_load_balancing/
- אבטחה והרשאות – https://docs.redhat.com/en/documentation/openshift_container_platform/4.20/html/authentication_and_authorization/
