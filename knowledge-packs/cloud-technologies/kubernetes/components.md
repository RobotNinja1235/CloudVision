# Kubernetes — רכיבי האשכול ותפקידיהם

## תשובה קצרה בעברית

אשכול Kubernetes מורכב ממישור בקרה (control plane) שמנהל את האשכול, ומצמתי עבודה (nodes) שמריצים את ה־Pods. במישור הבקרה: `kube-apiserver` הוא השער היחיד ל־API ומאמת כל בקשה, `etcd` שומר את מצב האשכול, `kube-scheduler` בוחר צומת לכל Pod חדש, ו־`kube-controller-manager` מריץ את הבקרים שמקרבים את המצב בפועל למצב הרצוי. בכל צומת רצים `kubelet` שמפעיל את ה־Pods שהוקצו לצומת, רכיב רשת (`kube-proxy` או תחליף שלו) וסביבת הרצה לקונטיינרים כמו containerd.

## מישור הבקרה (control plane)

- **kube-apiserver (שרת ה־API).** הוא השער היחיד ל־API של Kubernetes: `kubectl`, ה־kubelet והבקרים פונים אליו, ורק הוא כותב ל־etcd. כל בקשה עוברת בו אימות (authentication), הרשאה (authorization, למשל RBAC) ובדיקות קבלה (admission controllers) לפני שהיא נשמרת.
- **etcd.** הוא מאגר מפתח־ערך מבוזר ועקבי ששומר את כל מצב האשכול: אובייקטים, תצורה וסודות. ברוב ההתקנות רצים בו שלושה או חמישה עותקים שחייבים רוב (quorum) כדי לכתוב, ואובדן שלו ללא גיבוי הוא אובדן האשכול.
- **kube-scheduler (המתזמן).** הוא מחליט על איזה צומת ירוץ כל Pod שעדיין לא שובץ. הוא מסנן צמתים שאינם מתאימים (חסרים משאבים, taints, אילוצי affinity) ומדרג את הנותרים. ה־scheduler רק כותב את ההחלטה ב־API; ה־kubelet הוא שמריץ את ה־Pod בפועל.
- **kube-controller-manager.** הוא מריץ בקרים (controllers) רבים בלולאות: בקר Deployment, ReplicaSet, Node, Job ועוד. כל בקר משווה את המצב בפועל למצב הרצוי ופועל כדי להשוות ביניהם.
- **cloud-controller-manager.** הוא מחבר את האשכול לספק ענן: מאזני עומסים, דיסקים וצמתים. באשכול שאינו רץ אצל ספק ענן הוא לא קיים.

## הצמתים (nodes)

- **צומת (node).** הוא מכונה, פיזית או וירטואלית, שמריצה Pods. מישור הבקרה מנהל את הצמתים, ובכל צומת רצים kubelet, סביבת הרצה לקונטיינרים ורכיב רשת.
- **kubelet.** הוא סוכן שרץ על כל צומת. הוא קורא מה־API אילו Pods הוקצו לצומת, מורה לסביבת ההרצה להפעיל את הקונטיינרים, מריץ בדיקות תקינות (probes) ומדווח על המצב בחזרה.
- **סביבת הרצה לקונטיינרים (container runtime).** היא הרכיב שמריץ את הקונטיינרים בפועל, למשל containerd או CRI-O. ה־kubelet מדבר איתה דרך ממשק ה־CRI.
- **kube-proxy.** הוא מתרגם פנייה לכתובת של Service לאחד מה־Pods שלו. חלק מתוספי הרשת (CNI) מחליפים אותו.
- **תוספים (add-ons).** CoreDNS לשמות פנימיים, תוסף רשת (CNI) ו־Metrics Server לנתוני משאבים הם דוגמאות. הם רצים כ־Pods רגילים, בדרך כלל במרחב השמות `kube-system`.

## מה קורה כש־`kubectl apply` מגיע לאשכול

1. `kubectl` שולח את הבקשה ל־`kube-apiserver`, שמאמת, מאשר ושומר את האובייקט ב־`etcd`.
2. בקר ה־Deployment רואה אובייקט חדש ויוצר ReplicaSet, והוא יוצר Pods שעדיין אין להם צומת.
3. `kube-scheduler` רואה Pods שלא שובצו ובוחר לכל אחד צומת.
4. ה־`kubelet` של הצומת רואה Pod שהוקצה לו, מפעיל את הקונטיינרים דרך סביבת ההרצה ומדווח את המצב.
5. הרכיבים לומדים על עדכונים בעזרת watch על ה־API ולא בבדיקה חוזרת, ורק ה־API server מדבר עם etcd.

## מה קורה כשרכיב נופל

- **kube-apiserver לא זמין.** אי אפשר לשנות דבר באשכול ו־`kubectl` נכשל, אבל Pods שכבר רצים ממשיכים לרוץ.
- **etcd לא זמין או בלי quorum.** ה־API מפסיק לקבל כתיבות ולעיתים גם קריאות. זה הכשל החמור ביותר.
- **kube-scheduler לא זמין.** Pods חדשים נשארים ב־`Pending`, ו־Pods קיימים לא מושפעים.
- **kube-controller-manager לא זמין.** אין החלפה אוטומטית של Pods שנפלו ואין עדכוני Deployment, עד שהוא חוזר.
- **kubelet לא מגיב.** הצומת עובר ל־`NotReady`, ואחרי פרק זמן ה־Pods שלו מוחלפים בצמתים אחרים.

## אמירות נפוצות – מתי נכון ומתי לא

- "אם מישור הבקרה נופל, האפליקציות נופלות" – לא בהכרח. Pods שכבר רצים ממשיכים לשרת עד שיידרש עדכון או שצומת יתקלקל.
- "ה־scheduler מפעיל את ה־Pods" – לא. הוא רק בוחר צומת, וההפעלה נעשית על ידי ה־kubelet.
- "הצמתים מדברים ישירות עם etcd" – לא. רק ה־API server כותב ל־etcd וקורא ממנו.

## איך בודקים

- `kubectl get nodes` מראה את מצב הצמתים, ו־`kubectl -n kube-system get pods` את מצב רכיבי המערכת שרצים כ־Pods.
- `kubectl get --raw='/readyz?verbose'` מציג את בדיקות המוכנות של ה־API server.
- באשכול שמנוהל על ידי ספק, מישור הבקרה אינו נגיש כצמתים, והספק אחראי עליו.

## מונחים באנגלית וכינויים

control plane, API server, kube-apiserver, etcd, scheduler, kube-scheduler, controller manager, kube-controller-manager, cloud-controller-manager, kubelet, kube-proxy, container runtime, containerd, CRI-O, CRI, worker node, admission controller, add-on, watch, reconciliation. בעברית: מישור בקרה, שרת API, מתזמן, בקר, צומת עבודה, סביבת הרצה, תוסף.

## מקורות לבדיקה

- רכיבי Kubernetes – https://kubernetes.io/docs/concepts/overview/components/
- ארכיטקטורת האשכול – https://kubernetes.io/docs/concepts/architecture/
