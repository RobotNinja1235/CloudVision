# PostgreSQL — שכפול, פיגור, גיבוי ושחזור לנקודת זמן (PITR)

## תשובה קצרה בעברית

שכפול זרם (streaming replication) ב־PostgreSQL מעביר את יומן ה־WAL מהשרת הראשי (primary) לשרתי המתנה (standby), שמריצים אותו וממשיכים להיות עותק עדכני. כברירת מחדל השכפול אסינכרוני: הראשי מאשר commit לפני שההמתנה קיבלה, ולכן אפשר לאבד עסקאות אחרונות במעבר בכשל. שכפול סינכרוני (`synchronous_commit` יחד עם `synchronous_standby_names`) ממתין לאישור של המתנה, במחיר השהיה. פיגור שכפול (replication lag) הוא הזמן או מספר הבתים של ה־WAL שההמתנה עוד לא כתבה, שטפה או הריצה. גיבוי בסיס יחד עם ארכיון WAL מאפשר שחזור לנקודת זמן (PITR).

## שכפול זרם (physical)

- **איך זה עובד.** השרת הראשי משדר רשומות WAL דרך תהליך `walsender`; ההמתנה מקבלת בתהליך `walreceiver`, כותבת ל־WAL המקומי שלה ומריצה (replay) אותו. המתנה במצב `hot_standby` מאפשרת גם שאילתות קריאה בלבד.
- **הקמה.** `pg_basebackup` מעתיק את הראשי להמתנה; לאחר מכן ההמתנה מתחברת ומדביקה.
- **Replication slots.** מבטיחים שהראשי ישמור WAL שההמתנה עדיין צריכה. הצד השני: המתנה שנעצרה לזמן ארוך גורמת לדיסק ה־WAL של הראשי להתמלא. יש לנטר slot שאינו פעיל.
- **שכפול לוגי.** מעביר פעולות על שורות (INSERT/UPDATE/DELETE) לפי פרסום ומנוי, בין גרסאות שונות או רק לטבלאות נבחרות. אינו מעתיק את כל המסד כמות שהוא (למשל סכמה ורצפים דורשים טיפול).

## אסינכרוני מול סינכרוני

- **אסינכרוני (ברירת מחדל).** מהיר, ללא תלות בהמתנה. מחיר: במעבר בכשל, עסקאות שאושרו ללקוח אך לא הגיעו להמתנה יאבדו.
- **סינכרוני.** `synchronous_standby_names` מגדיר אילו המתנות נדרשות, ו־`synchronous_commit` קובע מה הרמה הנדרשת: `remote_write` (ההמתנה קיבלה וכתבה), `on` (ההמתנה שטפה לדיסק – הרמה הרגילה), `remote_apply` (ההמתנה גם הריצה, כך שקריאה בה תראה את העדכון). כל רמה מוסיפה השהיה. אם המתנה סינכרונית יחידה נופלת, הכתיבות נתקעות – ולכן מגדירים כמה המתנות או מצב קוורום (`ANY`).
- **פשרה.** עמידות נתונים אל מול השהיה וזמינות של הראשי.

## פיגור שכפול

- **איך מודדים.** בראשי: `pg_stat_replication` מציג לכל המתנה `sent_lsn`, `write_lsn`, `flush_lsn`, `replay_lsn` ובנוסף `write_lag`, `flush_lag` ו־`replay_lag` (זמן), וגם `sync_state` (`async`, `sync`, `potential`, `quorum`). בהמתנה: `pg_last_wal_replay_lsn()` ו־`pg_last_xact_replay_timestamp()`.
- **סיבות נפוצות.** רשת איטית או עמוסה; דיסק איטי בהמתנה; עסקה כבדה בראשי (עדכון המוני); שאילתה ארוכה בהמתנה שמתנגשת עם ההרצה מחדש של ה־WAL (`max_standby_streaming_delay`); המתנה שאין לה מספיק CPU.
- **מה לבדוק קודם.** מצב הרשת בין השרתים, I/O בהמתנה, עסקאות ארוכות, ושקיים slot שמחזיק WAL.
- **השפעות.** קריאות מההמתנה ישנות; במעבר בכשל יש לחכות שההמתנה תדביק, או לקבל אובדן.

## מעבר בכשל (failover)

- הקידום של המתנה לראשי נעשה בפקודה (`pg_ctl promote` או `pg_promote()`), וכלי ניהול כמו Patroni, repmgr או מפעיל (Operator) באשכול מבצעים אוטומטית עם בחירת מנהיג.
- יש לוודא שהראשי הישן כבוי (fencing) לפני קידום, כדי למנוע שני ראשיים שמקבלים כתיבות (split brain). הראשי הישן אינו חוזר ישירות כהמתנה; לעיתים נדרש `pg_rewind` או הקמה מחדש.
- אפליקציות צריכות להתחבר דרך כתובת שמתעדכנת (VIP, DNS או שירות) ולנסות שוב.

## גיבוי ושחזור לנקודת זמן (PITR)

- **גיבוי פיזי.** `pg_basebackup` (או כלים כמו pgBackRest ו־Barman) שומר עותק של קבצי הנתונים.
- **ארכיון WAL.** `archive_mode` ו־`archive_command` שומרים כל קובץ WAL בנפרד, במקום בטוח.
- **שחזור.** משחזרים את גיבוי הבסיס, מגדירים `restore_command` ו־`recovery_target_time` (או `recovery_target_lsn`/`recovery_target_name`), וה־WAL מורץ עד הנקודה המבוקשת. כך מחזירים את המסד למצב לפני טעות כמו `DROP TABLE`.
- **גיבוי לוגי.** `pg_dump` מתאים לטבלאות בודדות ולהעברה בין גרסאות, אך איטי לשחזור מסד גדול ואינו נותן PITR.
- **בדיקת שחזור.** גיבוי שלא נבדק בשחזור בפועל הוא השערה. נהלי שחזור מומלץ לתרגל ולמדוד (RTO) ולבדוק את נקודת הזמן האחרונה הניתנת לשחזור (RPO).

## אמירות נפוצות – מתי נכון ומתי לא

- "שכפול מחליף גיבוי" – לא נכון; מחיקה משוכפלת.
- "שכפול סינכרוני אינו מאבד נתונים" – רק כל עוד ההמתנה הסינכרונית קיימת; אם מתירים לוותר עליה בכשל, יש חלון.
- "פיגור שכפול בשניות הוא תמיד בעיה" – תלוי בדרישות; הוא עולה בעומס ויורד אחריו.

## מונחים באנגלית וכינויים

streaming replication, physical replication, logical replication, primary, standby, hot_standby, WAL, walsender, walreceiver, replication slot, replication lag, pg_stat_replication, write_lag, flush_lag, replay_lag, synchronous_commit, synchronous_standby_names, failover, promote, Patroni, repmgr, pg_rewind, pg_basebackup, PITR, point-in-time recovery, archive_command, restore_command, pgBackRest, Barman. בעברית: שכפול, שרת המתנה, פיגור שכפול, מעבר בכשל, גיבוי, שחזור לנקודת זמן.

## מקורות לבדיקה

- שרתי High Availability ושכפול – https://www.postgresql.org/docs/current/high-availability.html
- מעקב סטטיסטיקות שכפול – https://www.postgresql.org/docs/current/monitoring-stats.html
- גיבוי ו־PITR – https://www.postgresql.org/docs/current/continuous-archiving.html
