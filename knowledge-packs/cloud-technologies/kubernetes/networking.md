# Kubernetes — רשת: Service, DNS פנימי, Ingress ו־Gateway API

## תשובה קצרה בעברית

ב־Kubernetes לכל Pod יש כתובת IP משלו, אבל Pods נוצרים ונמחקים ולכן הכתובת אינה יציבה. Service נותן שם וכתובת יציבים לקבוצת Pods שנבחרת לפי תוויות (labels) ומפזר ביניהם תעבורה: ClusterIP נגיש רק בתוך האשכול, NodePort פותח פורט בכל צומת, ו־LoadBalancer מבקש מאזן עומסים מהתשתית. DNS פנימי (CoreDNS) מתרגם שמות כמו `name.namespace.svc.cluster.local` לכתובת ה־Service. לחשיפת HTTP/S החוצה משתמשים ב־Ingress (בקר ניתוב ברמת אפליקציה) או ב־Gateway API שהוא היורש המומלץ.

## מודל הרשת

- כל Pod מקבל כתובת IP, וכל Pod יכול לפנות לכל Pod אחר בלי NAT. את זה מממש תוסף רשת (CNI) כמו Calico, Cilium או הרשת של פלטפורמה מנוהלת.
- Pods אינם יציבים. לכן מתקשרים עם **Service** ולא עם כתובת של Pod.

## Service

- **ClusterIP** (ברירת מחדל) – כתובת וירטואלית פנימית. נגיש רק מתוך האשכול.
- **NodePort** – פותח פורט (בטווח 30000–32767 כברירת מחדל) בכל צומת, ומעביר ל־Service. שימושי לבדיקות או כשיש מאזן עומסים חיצוני משלכם.
- **LoadBalancer** – מבקש מספק התשתית מאזן עומסים חיצוני עם כתובת ציבורית או פנימית. תלוי ביכולות הסביבה.
- **ExternalName** – כינוי DNS לשם חיצוני.
- **Headless** (`clusterIP: None`) – אין כתובת וירטואלית; ה־DNS מחזיר את כתובות ה־Pods ישירות. משמש ל־StatefulSet.
- **איך זה עובד.** ה־Service בוחר Pods לפי `selector`, ו־EndpointSlices מחזיקים את כתובות ה־Pods ואת מצב המוכנות (readiness) של כל אחד. הרכיב `kube-proxy` (או ה־CNI) מתרגם פנייה לכתובת ה־Service לאחד מה־Pods המוכנים. Pod שאינו מוכן אינו מקבל תעבורה.
- **שגיאה נפוצה.** Service ללא נקודות קצה (`Endpoints` ריק): ה־selector אינו תואם לתוויות ה־Pods, או שאף Pod אינו מוכן.

## DNS וגילוי שירותים (service discovery)

- **CoreDNS** רץ באשכול כשירות, ומתרגם שמות. שם מלא של Service: `<שירות>.<מרחב-שמות>.svc.cluster.local`. Pod באותו מרחב שמות יכול לפנות בשם קצר `<שירות>`; הרזולוציה נעשית לפי רשימת `search` בקובץ `/etc/resolv.conf` של הקונטיינר.
- ברירת המחדל `ndots:5` גורמת לכך שפנייה לשם חיצוני כמו `example.com` (שיש בו פחות מחמש נקודות) מנסה קודם כמה שמות מרשימת ה־`search`, ולכן עלולה להאט את הפנייה ולהעמיס על CoreDNS.
- תקלות DNS נפוצות: CoreDNS נופל או מוגבל במשאבים, NetworkPolicy חוסמת את פורט 53, או `ndots` שמייצר המון שאילתות.
- בדיקה: להריץ מתוך Pod (עם `kubectl exec`) את `nslookup` או `dig` על השם הפנימי, ולעיין בלוגים של CoreDNS.

## Ingress

- **מה זה.** אובייקט שמגדיר כללי ניתוב HTTP/HTTPS לפי שם מארח (host) ונתיב (path) אל Services, וכולל סיום TLS. כדי שיעבוד, חייב לרוץ באשכול **בקר Ingress** (למשל NGINX, HAProxy או Traefik). יצירת אובייקט Ingress בלי בקר אינה עושה דבר.
- **IngressClass** קובע איזה בקר מטפל באובייקט (`ingressClassName`).
- **סוגי נתיב.** `Prefix`, `Exact` ו־`ImplementationSpecific` (תלוי בבקר).
- **מגבלות.** מטפל ב־HTTP/S בלבד; ההרחבות (rewrite, timeouts, הגבלת קצב) נעשות באמצעות annotations ייחודיים לכל בקר, ולכן ההגדרות אינן ניידות בין בקרים.
- **סטטוס.** ה־API של Ingress יציב (GA מגרסה 1.19) ונתמך, אך מוקפא: יכולות חדשות מתווספות ל־Gateway API, שהוא הכיוון המומלץ לפיתוח חדש.

## Gateway API

- ממשק חדש בעל תפקידים נפרדים: **GatewayClass** (סוג מימוש), **Gateway** (נקודת כניסה: מאזינים ופורטים, בבעלות צוות התשתית) ו־**HTTPRoute** ומשאבי ניתוב נוספים (כללי הניתוב, בבעלות צוות האפליקציה). תומך ביכולות שחסרות ב־Ingress הסטנדרטי: משקלות לפריסת canary, שכתוב כותרות, ניתוב לפי כותרות ופרוטוקולים נוספים מעבר ל־HTTP.
- מבנה התפקידים מאפשר הפרדה בין מי שמפעיל את התשתית לבין מי שמגדיר את הניתוב. במערכות חדשות מומלץ לבחור בו, בכפוף לכך שבקר ה־Gateway שבשימוש תומך ביכולות הנדרשות.

## NetworkPolicy

כברירת מחדל כל Pod יכול לדבר עם כל Pod. NetworkPolicy מגביל תעבורה נכנסת ויוצאת לפי תוויות ומרחבי שמות, אך נאכף רק אם תוסף הרשת תומך בכך. כשמגדירים מדיניות "דחה הכול", חובה לאפשר במפורש DNS, ניטור ושירותים נדרשים.

## כשלים נפוצים ואבחון

- **אין תגובה מה־Service**: `kubectl get endpoints <שירות>` (או EndpointSlices). ריק – בדקו selector וה־readiness של ה־Pods.
- **פנייה בשם נכשלת**: בדקו DNS (`nslookup`), CoreDNS ו־NetworkPolicy.
- **שגיאות 502/503/504 ב־Ingress**: ה־Pod לא מוכן, ה־backend איטי מעבר ל־timeout, או שה־Service מצביע לפורט שגוי. בדקו את לוגי בקר ה־Ingress ואת ה־Pods.
- **חיבורים נופלים אחרי זמן קצר**: timeouts של בקר או של מאזן עומסים, או בעיית MTU ברשת.

## מונחים באנגלית וכינויים

Service, ClusterIP, NodePort, LoadBalancer, ExternalName, headless Service, EndpointSlice, kube-proxy, CNI, CoreDNS, ndots, service discovery, Ingress, Ingress Controller, IngressClass, Gateway API, GatewayClass, Gateway, HTTPRoute, NetworkPolicy. בעברית: שירות, גילוי שירותים, DNS פנימי, כניסה, בקר כניסה, מדיניות רשת.

## מקורות לבדיקה

- Services – https://kubernetes.io/docs/concepts/services-networking/service/
- DNS לשירותים ול־Pods – https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/
- Ingress – https://kubernetes.io/docs/concepts/services-networking/ingress/
- Gateway API – https://gateway-api.sigs.k8s.io/
