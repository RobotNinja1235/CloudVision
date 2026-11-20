# ידע כללי שהוצא מהחבילה הפעילה

**תאריך:** 2026-10-16 · **גרסת החבילה אחרי ההוצאה:** `2026.10.16` · **מקור ההחלטה:** בעל המוצר (בקשת הכנה לרשת סגורה, USER_CONFIRMED).

## מה הוצא ולמה

ברשת הסגורה פועל מודל בעל ידע כללי רחב. 55 מאמרי העיון על טכנולוגיות כלליות (Redis, Kubernetes, PostgreSQL ועוד) לימדו אותו מה זה שירות טכנולוגי, ואינם מוסיפים מידע ייחודי על החברה. הם הוצאו מ־retrieval הפעיל, מהאינדקס, מה־prompts ומהחבילה עצמה.

**זה אינו נוגע בידע המובנה במשקולות המודל.** הוצא רק מה ש־CloudVision היה מזריק או משלוף. המודל ממשיך לדעת מהו Redis; CloudVision פשוט כבר אינו מציג לו מאמר על כך כאילו היה עובדה על החברה.

## מה נשאר

- `cloudvision/terminology` — מילון המונחים של המוצר (פעילות, טיקט, תקלה, בקשה, סטטוסים ומועדים). זה ידע ארגוני: הוא נשאר ומתעדכן עם ה־registry.
- עובדות החברה מהקטלוג וממראת ServiceNow (שירותים, צוותים, פעילויות, טיקטים, תקלות, בקשות) — הן נשלפות מה־DB ואינן חלק מחבילה זו.
- שדות וקודי חברה, כללי סינון ותצוגה, כללי אמון והפרדת דמו — ב־`knowledge-packs/ai_knowledge/` וב־`config/servicenow_schema.toml`.

## איך ההוצאה נאכפת

1. **ה־manifest.** המפתחות למטה רשומים ב־`retired` של `cloud-technologies/manifest.json`. ייבוא של החבילה (`python -m app.jobs.knowledge_import ... --confirm`) מסמן כל מסמך כזה שאינו עוד current; אף גרסה שלו אינה נשלפת.
2. **האינדקס.** `retrieval_adapter` מקבל תוצאת ידע כללי רק אם יש לה שורה current בספרייה ואם גיבוב המסמך באינדקס זהה למה שה־builder היה מפיק ממנה היום. chunks ישנים של מסמך שהוצא נשארים פיזית באינדקס עד הבנייה הבאה, אך אינם נשלפים. ההסרה הפיזית נעשית על ידי `reconcile_search_index --confirm` (המעבר ההפוך: רק הוא מבטל ייצוג שאינו כשיר עוד; רענון רגיל רק מוסיף) או על ידי בניית דור חדש (`build_search_index --confirm`).
3. **ייבוא ישן.** מניעת החזרה: `read_pack` דוחה חבילה שבה אותו מפתח מופיע גם ב־`documents` וגם ב־`retired`, ובדיקה (`tests/services/knowledge/test_retired_library.py`) מוודאת שהחבילה בעץ זה אינה מחזיקה אף אחד מהמפתחות האלה ושרשימה זו זהה ל־`retired`.
4. **היסטוריה.** גרסאות המסמכים שיובאו בעבר נשארות בטבלת `knowledge_documents` (עם `retired_at`), כדי שאפשר יהיה לבדוק מה נענה בעבר. הקבצים עצמם נשארים ב־git בהיסטוריה של ה־commit שקדם להוצאה.

## להחזיר מאמר

רק בהחלטה מפורשת של בעל המוצר, ורק אם המאמר מוסיף מידע ארגוני ייחודי. אז: מוסיפים את הקובץ וערך ב־`documents`, מסירים את המפתח מ־`retired` ומרשימה זו, מעדכנים גרסה, מייבאים ומרעננים אינדקס. מאמר שמסביר טכנולוגיה כללית אינו מוחזר.

## המפתחות שהוצאו (55)

- **redis/** — `redis/overview`, `redis/persistence`, `redis/eviction-and-ttl`, `redis/replication-and-ha`, `redis/messaging`
- **postgresql/** — `postgresql/overview`, `postgresql/replication-and-backup`
- **kafka/** — `kafka/overview`, `kafka/reliability`
- **mongodb/** — `mongodb/overview`
- **kubernetes/** — `kubernetes/overview`, `kubernetes/workloads`, `kubernetes/networking`, `kubernetes/scaling-and-scheduling`, `kubernetes/components`, `kubernetes/configuration`, `kubernetes/helm`
- **openshift/** — `openshift/overview`
- **containers/** — `containers/registries-and-images`, `containers/docker`
- **data/** — `data/relational-databases`, `data/caching-patterns`, `data/messaging-and-event-streaming`, `data/backup-recovery-and-durability`, `data/big-data-platform`
- **networking/** — `networking/dns`, `networking/load-balancing`, `networking/ingress-nginx`, `networking/service-mesh`, `networking/firewall`, `networking/routing-and-connectivity`
- **api-gateway/** — `api-gateway/overview`
- **sso/** — `sso/overview`
- **security/** — `security/saml`, `security/oauth2-and-oidc`, `security/tls-and-certificates`, `security/secrets-and-authorization`
- **observability/** — `observability/overview`, `observability/metrics-and-alerting`, `observability/logging-and-tracing`, `observability/grafana`
- **storage/** — `storage/object-storage`, `storage/block-storage`, `storage/file-storage`
- **compute/** — `compute/virtual-machines`, `compute/gpu`
- **ai/** — `ai/ai-services`, `ai/mlops`
- **operations/** — `operations/incident-response-and-rca`, `operations/change-management`, `operations/reliability-and-dr`
- **devops/** — `devops/ci-cd`, `devops/gitops`, `devops/terraform`, `devops/ansible`
