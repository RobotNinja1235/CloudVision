# Kubernetes — Namespace, ConfigMap, Secret ותוויות

## תשובה קצרה בעברית

Namespace הוא מרחב שמות שמפריד משאבים בין צוותים או סביבות באותו אשכול: שמות של אובייקטים צריכים להיות ייחודיים רק בתוכו, ואפשר להגדיר לו מכסות והרשאות משלו. ConfigMap מחזיק הגדרות שאינן סודיות (זוגות מפתח־ערך או קבצים) שמוזרקים לקונטיינר כמשתני סביבה או כקבצים. Secret מחזיק מידע רגיש כמו סיסמאות ואסימונים באותו מבנה, אך הערכים בו רק מקודדים ב־base64 ולא מוצפנים כברירת מחדל. תוויות (labels) הן זוגות מפתח־ערך על אובייקטים שבהן בוחרים אובייקטים אחרים, למשל ה־Pods שאליהם Service מפנה.

## Namespace

- **מה זה.** Namespace מחלק אשכול אחד למרחבים לוגיים. אותו שם אובייקט יכול להופיע בשני מרחבי שמות בלי התנגשות.
- **מרחבי שמות קיימים.** `default` לאובייקטים שנוצרו בלי לציין מרחב, `kube-system` לרכיבי המערכת של Kubernetes, `kube-public` לנתונים שנגישים לכולם, ו־`kube-node-lease` לאובייקטי Lease שבהם הצמתים מדווחים שהם חיים (heartbeat).
- **מה שייך למרחב ומה לא.** רוב האובייקטים (Pod, Deployment, Service, ConfigMap, Secret) שייכים למרחב שמות. Node, PersistentVolume, StorageClass ו־Namespace עצמו שייכים לאשכול כולו.
- **מה אפשר להגדיר לכל מרחב.** מכסות (ResourceQuota), ערכי ברירת מחדל (LimitRange), הרשאות (RBAC) ומדיניות רשת (NetworkPolicy).
- **שם מלא של שירות.** `<שירות>.<מרחב-שמות>.svc.cluster.local`, ולכן Pod במרחב אחר פונה לשירות בשם שכולל את מרחב השמות.
- **זהירות.** מחיקת Namespace מוחקת את כל מה שבתוכו. Namespace אינו גבול אבטחה בפני עצמו: בלי RBAC ו־NetworkPolicy, Pods ממרחבים שונים יכולים לדבר זה עם זה.

## ConfigMap

- **מה זה.** אובייקט שמחזיק הגדרות שאינן סודיות, כדי להפריד אותן מתמונת הקונטיינר. כך אותה תמונה רצה בסביבות שונות עם הגדרות שונות.
- **איך משתמשים.** מזריקים משתנה אחד (`valueFrom.configMapKeyRef`), את כל המפתחות כמשתני סביבה (`envFrom`), או מעלים כקבצים בתיקייה בעזרת volume.
- **עדכונים.** ConfigMap שמעלים כ־volume מתעדכן בקונטיינר אחרי זמן קצר, אבל משתנה סביבה לא מתעדכן עד שה־Pod מופעל מחדש. גם volume שמעלים עם `subPath` אינו מתעדכן.
- **`immutable: true`.** מונע עדכון של האובייקט בהמשך, ומקטין עומס על ה־API. כדי לשנות יוצרים ConfigMap חדש.
- **מגבלה.** הגודל המרבי הוא כמגה־בייט אחד.

## Secret

- **מה זה.** אובייקט שמחזיק מידע רגיש, כמו סיסמאות, אסימונים ומפתחות. משתמשים בו כמו ב־ConfigMap, כמשתני סביבה או כקבצים.
- **סוגים.** `Opaque` (כללי), `kubernetes.io/tls` (תעודה ומפתח), `kubernetes.io/dockerconfigjson` (פרטי כניסה למאגר תמונות) ו־`kubernetes.io/service-account-token`.
- **base64 אינו הצפנה.** הערכים ב־Secret מקודדים ב־base64, ומי שיכול לקרוא את האובייקט יכול לפענח אותם מיד. כדי להגן עליהם מפעילים הצפנה במנוחה (encryption at rest) ב־etcd ומגבילים את הגישה בעזרת RBAC.
- **שיטות טובות.** לא לשמור Secret בגלוי בקוד או ב־Git, לחשוף אותו לקונטיינר רק כשצריך, ולהשתמש במנהל סודות חיצוני (למשל Vault או שירות של ספק הענן) לסודות רגישים במיוחד.

## תוויות, בוררים והערות

- **תווית (label).** זוג מפתח־ערך על אובייקט, כמו `app: web`. תוויות משמשות לבחירה וליצירת קבוצות.
- **בורר (selector).** שאילתה לפי תוויות. כך Service מוצא את ה־Pods שלו, ו־Deployment מוצא את ה־Pods שהוא מנהל. בורר שאינו תואם לתוויות אינו מוצא דבר.
- **הערה (annotation).** זוג מפתח־ערך שאינו משמש לבחירה: מידע עזר לכלים, כמו הגדרות של בקר Ingress.
- **תוויות מומלצות.** `app.kubernetes.io/name`, `app.kubernetes.io/instance` ו־`app.kubernetes.io/version`, כדי שכלים שונים יזהו את האפליקציה באותו אופן.

## אמירות נפוצות – מתי נכון ומתי לא

- "Secret מוצפן" – לא כברירת מחדל. הוא מקודד ב־base64, וההצפנה נדרשת בנפרד.
- "Namespace מבודד לחלוטין" – לא. בלי RBAC ו־NetworkPolicy הוא רק הפרדה של שמות.
- "עדכון של ConfigMap מגיע מיד לאפליקציה" – לא תמיד. משתני סביבה נטענים בעת ההפעלה, וקבצים מתעדכנים באיחור.

## מונחים באנגלית וכינויים

Namespace, namespaces, ConfigMap, Secret, label, selector, annotation, kube-system, default namespace, envFrom, volumeMount, subPath, immutable ConfigMap, encryption at rest. בעברית: מרחב שמות, מפת הגדרות, סוד, תווית, בורר, הערה.

## מקורות לבדיקה

- Namespaces – https://kubernetes.io/docs/concepts/overview/working-with-objects/namespaces/
- ConfigMaps – https://kubernetes.io/docs/concepts/configuration/configmap/
- Secrets – https://kubernetes.io/docs/concepts/configuration/secret/
- תוויות ובוררים – https://kubernetes.io/docs/concepts/overview/working-with-objects/labels/
