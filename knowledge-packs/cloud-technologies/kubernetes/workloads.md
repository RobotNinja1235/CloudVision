# Kubernetes — עומסי עבודה: Deployment, StatefulSet, Job ו־probes

## תשובה קצרה בעברית

ב־Kubernetes מריצים אפליקציה דרך אובייקט שמנהל קבוצת Pods. Deployment מתאים לאפליקציות ללא מצב (stateless): הוא שומר מספר עותקים מבוקש ומעדכן גרסה בהדרגה (RollingUpdate) עם אפשרות חזרה לגרסה קודמת. StatefulSet מתאים לאפליקציות עם מצב: לכל Pod יש שם וזהות יציבים ואחסון משלו, והעלייה והעדכון מתבצעים בסדר. Job מריץ משימה עד סיומה ו־CronJob מריץ אותה לפי לוח זמנים. בדיקות תקינות (probes) קובעות מתי Pod מוכן לקבל תעבורה (readiness) ומתי יש להפעיל אותו מחדש (liveness).

## מבנה: Pod, ReplicaSet, Deployment

- **Pod** הוא היחידה שרצה בפועל. לא מריצים Pod בודד ישירות בסביבת ייצור, כי כשהצומת שלו נופל הוא אובד ואין מי שיחליף אותו.
- **ReplicaSet** שומר שמספר Pods תואמים יהיה כמבוקש.
- **Deployment** מנהל ReplicaSets: בכל עדכון של התבנית (למשל גרסת תמונה) הוא יוצר ReplicaSet חדש ומעביר אליו Pods בהדרגה. ה־ReplicaSets הישנים נשמרים (כברירת מחדל עשר גרסאות, `revisionHistoryLimit`) כדי לאפשר חזרה לאחור.

## אסטרטגיות פריסה

- **RollingUpdate** (ברירת המחדל). מחליפים Pods בהדרגה. `maxSurge` קובע כמה Pods נוספים מותר ליצור מעבר למספר הרצוי, ו־`maxUnavailable` קובע כמה מותר שלא יהיו זמינים. ערכי ברירת המחדל הם 25% לכל אחד. עדכון בלי השבתה דורש ש־readiness probe יוגדר נכון, כי בלעדיו Pod חדש נחשב מוכן ברגע שהקונטיינר עלה, גם אם האפליקציה עדיין לא מגיבה.
- **Recreate**. מורידים את כל הישנים ואז מעלים חדשים. כרוך בהשבתה, אך נחוץ כשאי אפשר להריץ שתי גרסאות במקביל.
- **Blue/Green**. שתי סביבות מלאות, מעבירים תעבורה בבת אחת על ידי עדכון ה־selector של ה־Service או ניתוב בשכבת ה־Ingress. אינו מובנה ב־Deployment ודורש כלים או סקריפטים.
- **Canary**. מעבירים אחוז קטן מהתעבורה לגרסה חדשה, מודדים ומרחיבים. מבוצע באמצעות משקלות בניתוב (Gateway API, Ingress או service mesh) או בכלי פריסה כמו Argo Rollouts.

## חזרה לאחור (rollback)

- `kubectl rollout status deployment/<שם>` – מצב העדכון.
- `kubectl rollout history deployment/<שם>` – גרסאות קיימות.
- `kubectl rollout undo deployment/<שם>` – חזרה לגרסה הקודמת (או `--to-revision`).
- עדכון תקוע ללא התקדמות מוכרז ככישלון אחרי `progressDeadlineSeconds` (ברירת מחדל 600 שניות), אך Kubernetes אינה חוזרת לאחור אוטומטית; מי שרוצה זאת צריך כלי פריסה שמבצע את זה.

## StatefulSet

- זהות יציבה: ה־Pods נקראים `name-0`, `name-1` וכן הלאה, והשם נשמר גם אחרי הפעלה מחדש.
- אחסון יציב: `volumeClaimTemplates` יוצר לכל Pod תביעת אחסון משלו שנשארת בין מחזורי חיים.
- סדר: ברירת המחדל היא עלייה בסדר עולה (`name-0` ראשון) וירידה בסדר יורד. אפשר לוותר על הסדר עם `podManagementPolicy: Parallel`. הסדר חשוב למסדי נתונים ולמערכות שבהן צמתים תלויים זה בזה.
- שירות "ללא ראש" (headless Service) נותן לכל Pod שם DNS יציב משלו.
- StatefulSet אינו פותר הכול: מסד נתונים ב־StatefulSet צריך שכפול, גיבוי ותפעול משלו.

## DaemonSet, Job ו־CronJob

- **DaemonSet** – עותק אחד על כל צומת (או על קבוצת צמתים): סוכני ניטור, איסוף לוגים, תוספי רשת.
- **Job** – יוצר Pods שמסיימים את עבודתם (מצב `Completed`). כשהם נכשלים הוא מנסה שוב, עד `backoffLimit` ניסיונות (ברירת מחדל 6).
- **CronJob** – יוצר Job לפי לוח זמנים. יש להגדיר מה קורה כשהריצה הקודמת עדיין פעילה (`concurrencyPolicy` עם הערכים `Allow`, `Forbid` או `Replace`).

## בדיקות תקינות (probes)

- **liveness** – אם נכשלת, kubelet מפעיל מחדש את הקונטיינר. מתאים לזיהוי תהליך תקוע, ולא לבדיקת תלות חיצונית: כשל של תלות חיצונית עלול לגרום להפעלה מחדש של כל העותקים בבת אחת.
- **readiness** – אם נכשלת, ה־Pod מוסר מנקודות הקצה של ה־Service ואינו מקבל תעבורה, אך אינו מופעל מחדש. כך מונעים תעבורה בזמן אתחול או עומס.
- **startup** – כל עוד היא לא עברה בהצלחה, בדיקות ה־liveness וה־readiness אינן פועלות. מתאימה לאפליקציות שעולות לאט.
- סוגי בדיקה: HTTP, TCP, פקודה (exec) ו־gRPC. מגדירים `initialDelaySeconds`, `periodSeconds`, `timeoutSeconds` ו־`failureThreshold`.
- **כיבוי מסודר.** בעת סיום, Pod מקבל SIGTERM וזמן `terminationGracePeriodSeconds` (30 שניות כברירת מחדל) לפני SIGKILL. קונטיינר שאינו מטפל ב־SIGTERM עלול לאבד בקשות בעת עדכון. hook מסוג `preStop` מאפשר להמתין או לנקז חיבורים לפני הכיבוי.
- **PodDisruptionBudget** מגביל כמה Pods ניתן להוריד בו־זמנית בהפרעות יזומות, כמו ניקוז צומת (drain) בזמן תחזוקה.

## כשלים נפוצים ואבחון

- `CrashLoopBackOff` – הקונטיינר קורס. `kubectl logs --previous` מציג את הלוג של ההרצה הקודמת של הקונטיינר, שנגמרה בקריסה.
- `ImagePullBackOff` / `ErrImagePull` – שם תמונה שגוי, תג שאינו קיים, סוד משיכה (pull secret) חסר או רישום שאינו נגיש.
- `Pending` – ה־Scheduler לא מצא צומת מתאים: חסרים משאבים, taints, אחסון או affinity.
- עדכון תקוע – readiness נכשלת בגרסה החדשה, או שאין מקום בצמתים ל־`maxSurge`.
- תעבורה נופלת בזמן עדכון – בדיקת readiness חסרה או לא מדויקת, אין טיפול ב־SIGTERM, או `maxUnavailable` גדול מדי.

## אמירות נפוצות – מתי נכון ומתי לא

- "Deployment מבטיח שאין השבתה" – רק אם readiness, כיבוי מסודר ו־maxUnavailable מוגדרים נכון.
- "StatefulSet הוא הדרך להריץ מסד נתונים" – הוא נותן זהות ואחסון, לא תפעול מסד נתונים.
- "liveness נכשלת – סימן שהשירות מת" – ייתכן שבדיקה אגרסיבית מדי היא שהורגת אותו.

## מונחים באנגלית וכינויים

Deployment, ReplicaSet, StatefulSet, DaemonSet, Job, CronJob, rolling update, Recreate, blue/green, canary, rollback, rollout undo, maxSurge, maxUnavailable, readiness probe, liveness probe, startup probe, terminationGracePeriodSeconds, PodDisruptionBudget, CrashLoopBackOff, ImagePullBackOff. בעברית: פריסה, עדכון מדורג, חזרה לאחור, בדיקת תקינות, בדיקת מוכנות.

## מקורות לבדיקה

- Workloads – https://kubernetes.io/docs/concepts/workloads/
- Deployments – https://kubernetes.io/docs/concepts/workloads/controllers/deployment/
- Probes – https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/
