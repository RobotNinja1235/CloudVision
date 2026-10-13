# Offline knowledge packs

`catalog.json` is the entry map for an offline operator or development agent:
each item declares its purpose, source, version, approval state, demo flag and
whether it is importable. Validate it from `backend/` with
`python -m app.jobs.validate_handoff_catalog`. The validator also reads the
technical pack manifest and refuses to classify demo/test material as
importable. The catalog is **not** a second knowledge importer: only
`cloud-technologies/manifest.json` is imported as general reference. Company
facts require their own verified company source, never the DEVELOPMENT demo.

## נקודת כניסה אחת להעברה לרשת הסגורה

כל חומר ההדרכה הנייד מרוכז תחת `knowledge-packs/`: מאמרי הטכנולוגיה
ב-`cloud-technologies/` וחבילת כללי המקור, דוגמאות השאלות־תשובות ותבנית הידע
הארגוני ב-[`assistant-handoff/`](assistant-handoff/README.md). התחילו ב-README של
החבילה השנייה לפני שמוסיפים ידע. דוגמאות Q&A הן מבחני התנהגות ואינן עובדות
ארגוניות או חומר שמוזרק כולו לכל בקשה. נתוני ServiceNow, Grafana ו-WhatsApp
בפיתוח הם דמו בלבד ואין להעתיקם למאמרי ידע אמיתי.

ל-Claude Code יש Skill מקומי אופציונלי `/cloudvision-knowledge` המשמש לתחזוקה
מבוקרת של החבילה. הוא מפנה לכאן, ואינו מלמד את מודל התשובות של CloudVision.

General technical reference material, prepared on a connected machine and
imported inside the closed network:

```bash
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --dry-run
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --confirm
```

A pack is a directory containing `manifest.json` and Markdown or plain-text
documents. The import reads local files and makes no network request; a
`source_reference` is a citation, never something CloudVision resolves.

**This is general knowledge — what is true of a technology anywhere.** It never
describes this company's cloud. Which team runs a service, which customers
depend on it and how it is configured here are company knowledge, they live in
the Phase 15.3 tables, and they win wherever the two disagree.

Only carry material you have the right to: internal notes, openly licensed or
public-domain references, or concise summaries written for this purpose. Record
the licence in the manifest. CloudVision does not mirror websites.

## מה בחבילה `cloud-technologies`

הפרוזה כאן מקורית ובעברית; מונחים טכניים, פקודות ופרמטרים נשארים באנגלית. 56 מאמרים ב-19 תיקיות,
תיקייה לכל טכנולוגיה או נושא:

| תיקייה | מאמרים |
|---|---|
| `redis/` | סקירה, התמדה (RDB ו-AOF), שכפול ו-Sentinel/Cluster, פינוי ו-TTL, הודעות (Pub/Sub, רשימות, Streams) |
| `postgresql/`, `mongodb/`, `data/` | מסדי נתונים, שכפול וגיבוי, מטמון, העברת הודעות, פלטפורמת Big Data, גיבוי ושחזור |
| `kafka/`, `kubernetes/`, `openshift/`, `containers/`, `api-gateway/` | הפלטפורמה: אירועים; Kubernetes (סקירה, רכיבי האשכול, עומסי עבודה, רשת, תצורה ו-Namespace, משאבים ותזמון) ו-Helm; Docker ומאגר תמונות |
| `networking/`, `security/`, `sso/` | DNS, חומת אש, איזון עומסים, ניתוב, Ingress, service mesh; TLS, OAuth2/OIDC, SAML, סודות |
| `devops/` | CI/CD, GitOps, Terraform ו-Ansible |
| `storage/`, `compute/`, `ai/` | אחסון בלוק, קבצים ואובייקטים; מכונות וירטואליות ו-GPU; שירותי AI ו-MLOps |
| `observability/`, `operations/` | ניטור והתראות, לוגים ו-tracing, Grafana; ניהול פעילויות, טיפול באירוע ו-RCA, אמינות והתאוששות |
| `cloudvision/` | מילון המונחים של המוצר: פעילות, טיקט, תקלה, בקשה |

`manifest.json` מצהיר לכל מאמר על `key`, `role` (`overview` או `detail`), כינויים ומקור לבדיקה.
הנוהל להוספה, עריכה, ייבוא, רענון אינדקס ובדיקה של מאמר נמצא ב-
[`docs/operations/OFFLINE_KNOWLEDGE.md`](../docs/operations/OFFLINE_KNOWLEDGE.md) §9.
