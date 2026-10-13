# Kubernetes — משאבים, תזמון והתאמת קיבולת אוטומטית

## תשובה קצרה בעברית

ב־Kubernetes כל קונטיינר מגדיר `requests` (כמה משאבים ה־Scheduler מבטיח לו ומשריין בצומת) ו־`limits` (התקרה שמותר לו לחצות). חריגה מתקרת CPU מביאה להאטה (throttling), וחריגה מתקרת זיכרון מביאה להרג הקונטיינר (OOMKilled). ה־Scheduler משבץ כל Pod לצומת שמתאים לו לפי המשאבים המבוקשים וכללי שיבוץ. HPA מגדיל ומקטין את מספר ה־Pods לפי מדד (למשל ניצול CPU ביחס ל־requests), ו־Cluster Autoscaler מוסיף או מסיר צמתים כשחסר מקום או כשיש עודף.

## requests, limits ומחלקות שירות (QoS)

- **request** – הכמות שה־Scheduler משתמש בה לשיבוץ. אם בצומת נשאר פחות מה־request, ה־Pod לא ישובץ אליו.
- **limit** – תקרה. מעבר ל־limit של CPU ה־Pod מוגבל (throttling) ואינו נהרג. מעבר ל־limit של זיכרון הקונטיינר מופסק על ידי הליבה של מערכת ההפעלה וזה נראה כ־`OOMKilled` (קוד יציאה 137). לאחר מכן הוא מופעל מחדש בהתאם ל־`restartPolicy`.
- **מחלקת QoS** נגזרת אוטומטית: `Guaranteed` (בכל קונטיינר requests שווה ל־limits, גם ב־CPU וגם בזיכרון), `Burstable` (יש requests או limits, בלי שוויון מלא), `BestEffort` (בלי הגדרות). כשהצומת במצוקת זיכרון, Pods מסוג BestEffort מפונים ראשונים.
- **טעויות נפוצות.** requests נמוכים מדי גורמים לדחיסה מוגזמת של Pods בצומת ולהאטה; limits נמוכים מדי גורמים ל־OOMKilled (זיכרון) או להאטה (CPU); חוסר requests שובר את החישוב של HPA.
- **LimitRange ו־ResourceQuota** מגדירים ערכי ברירת מחדל ומכסות למרחב שמות.

## תזמון (scheduling)

תהליך השיבוץ הוא שני שלבים: סינון (אילו צמתים מתאימים) ודירוג (איזה מהם הטוב ביותר). כלים לשליטה:
- `nodeSelector` ו־`nodeAffinity` – לבחור צמתים לפי תוויות.
- `podAffinity` ו־`podAntiAffinity` – לשבץ קרוב או רחוק מ־Pods אחרים (למשל פיזור עותקים בין צמתים).
- `topologySpreadConstraints` – פיזור שווה בין אזורי זמינות או צמתים.
- **taints ו־tolerations** – צומת שהוגדר לו taint דוחה Pods, אלא אם ל־Pod יש toleration מתאים. משמש לצמתי GPU או לצמתים ייעודיים.
- **עדיפות והפקעה (priority, preemption)** – Pod בעדיפות גבוהה יכול לדחוק החוצה Pods בעדיפות נמוכה.

אבחון `Pending`: `kubectl describe pod` מציג אירוע כמו `0/5 nodes are available: ...` עם הסיבות (חוסר CPU או זיכרון, taint שלא נסבל, affinity שלא מתקיים, אחסון שלא נמצא).

## HPA – התאמה אופקית אוטומטית

- **הנוסחה.** מספר העותקים הרצוי = `ceil[ עותקים נוכחיים × (מדד נוכחי ÷ מדד יעד) ]`. אם היעד הוא 50% CPU והמדד הנוכחי 100%, מספר העותקים מוכפל.
- **סטייה מותרת.** כברירת מחדל HPA אינו משנה את מספר העותקים כשהמדד סוטה מהיעד בפחות מ־10%. בהקטנה יש חלון ייצוב של 5 דקות כדי למנוע תנודות (flapping).
- **תנאים.** מדדי CPU וזיכרון מבוססים על ניצול ביחס ל־requests, ולכן חייבים להגדיר אותם; נדרש Metrics Server באשכול. אפשר להשתמש גם במדדים מותאמים (למשל אורך תור) ובמדדים חיצוניים.
- **מגבלות.** HPA לא ממציא קיבולת: אם אין צמתים, ה־Pods החדשים יישארו `Pending`. הוא גם איטי יחסית לעומסי שיא חדים, ולכן מגדירים מינימום סביר.

## VPA וצמתים

- **VPA** (התאמה אנכית) הוא רכיב נוסף שמותקן באשכול. הוא ממליץ על requests לפי שימוש בפועל או מגדיר אותם מחדש, ואינו מתאים לשימוש יחד עם HPA על אותו מדד.
- **Cluster Autoscaler** (או כלי כמו Karpenter) מוסיף צמתים כשיש Pods ב־Pending מחוסר משאבים, ומסיר צמתים לא מנוצלים. הוא תלוי ביכולות הספק ובהגדרת קבוצות צמתים; הורדת צומת מפנה Pods ולכן חשובים PodDisruptionBudget וכיבוי מסודר.

## לחץ משאבים בצומת

כשזיכרון או דיסק של צומת עומדים להיגמר, ה־kubelet מפנה Pods לפי מחלקת QoS וצריכה (node-pressure eviction). זה שונה מ־OOMKilled של קונטיינר בודד שחצה את ה־limit שלו, ושונה מפינוי מפתחות במסד נתונים.

## כשלים נפוצים

- **OOMKilled חוזר** – limit זיכרון נמוך מדי או דליפת זיכרון; בדקו שימוש בפועל לפני הגדלה.
- **האטה בלי קריסה** – CPU throttling מ־limit נמוך; בדקו מדדי throttling.
- **HPA לא מגיב** – חסרים requests, Metrics Server לא עובד או שה־Deployment הגיע ל־`maxReplicas`.
- **ה־Pods ב־Pending אחרי הגדלה** – אין צמתים פנויים, וה־Cluster Autoscaler לא הוסיף צמתים (למשל כי קבוצת הצמתים הגיעה למקסימום שהוגדר לה).

## מונחים באנגלית וכינויים

requests, limits, QoS, Guaranteed, Burstable, BestEffort, OOMKilled, CPU throttling, Scheduler, nodeSelector, affinity, anti-affinity, taint, toleration, topology spread, priority, preemption, HPA, Horizontal Pod Autoscaler, VPA, Cluster Autoscaler, Karpenter, Metrics Server, ResourceQuota, LimitRange. בעברית: מגבלות משאבים, תזמון, התאמה אוטומטית, הגדלה אופקית.

## מקורות לבדיקה

- ניהול משאבים לקונטיינרים – https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/
- HPA – https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/
- Scheduler – https://kubernetes.io/docs/concepts/scheduling-eviction/
