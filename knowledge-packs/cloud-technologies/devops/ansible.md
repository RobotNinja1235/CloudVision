# Ansible — אוטומציה והגדרת שרתים

## תשובה קצרה בעברית

Ansible הוא כלי אוטומציה והגדרה (configuration management) של Red Hat: מתארים ב־playbook, קובץ YAML, את המצב הרצוי של שרתים או רכיבי רשת, ו־Ansible מתחבר אליהם ומריץ משימות (tasks) כדי להגיע אליו. הוא "ללא סוכן" (agentless): הוא מתחבר ב־SSH, או ב־WinRM ל־Windows, ואינו דורש להתקין רכיב על היעד. המודולים שלו בנויים להיות אידמפוטנטיים, כלומר הרצה חוזרת משנה רק את מה שחורג מהמצב הרצוי.

## מושגי יסוד

- **inventory.** רשימת היעדים (שרתים, קבוצות), כקובץ או כמקור דינמי מענן.
- **playbook ו־play.** playbook הוא קובץ YAML שמכיל פעולות על קבוצת יעדים. כל play מתאים קבוצת יעדים לרצף משימות.
- **task ו־module.** משימה קוראת למודול, יחידת עבודה מוכנה כמו `package` להתקנת חבילה, `copy` להעתקת קובץ או `service` לניהול שירות.
- **role.** חבילה של משימות, קבצים, תבניות ומשתנים שאפשר להשתמש בה מחדש בכמה playbooks.
- **variables ו־facts.** משתנים הם ערכים שאתם מגדירים, ו־facts הם ערכים ש־Ansible אוסף על היעד בזמן ההרצה, כמו מערכת ההפעלה והכתובות.
- **template.** קובץ בשפת Jinja2 שמוצבים בו משתנים לפני שהוא מועתק ליעד.
- **handler.** משימה שרצה רק אם משימה אחרת שינתה משהו, למשל הפעלה מחדש של שירות אחרי עדכון של קובץ הגדרות.
- **vault.** הצפנה של קבצי משתנים שמכילים סודות (`ansible-vault`).

## אידמפוטנטיות

מודול כמו `package` או `copy` בודק את המצב הקיים ופועל רק אם צריך, ולכן אפשר להריץ את אותו playbook שוב ושוב. הפקודות `command` ו־`shell` אינן אידמפוטנטיות מעצמן: הן מריצות בכל פעם, אלא אם מוסיפים תנאי כמו `creates` או `changed_when`. מצב ריצה לבדיקה, `--check --diff`, מראה מה היה משתנה בלי לשנות.

## איך מריצים

- `ansible all -m ping` בודק חיבור ליעדים.
- `ansible-playbook -i inventory site.yml` מריץ playbook. `--limit` מגביל ליעדים מסוימים, ו־`--check` מריץ בלי לשנות.
- `become` מעלה הרשאות (sudo) למשימות שדורשות זאת.
- AWX וה־Ansible Automation Platform מוסיפים ממשק, הרשאות, תזמון ויומן הרצות מעל Ansible.

## Ansible ו־Terraform

Ansible מתאים בעיקר להגדרת התצורה בתוך השרתים: התקנות, קבצים, משתמשים ושירותים. Terraform מתאים בעיקר ליצירת משאבי התשתית עצמם ושומר מצב. יש חפיפה, ובפועל משלבים: Terraform מקים את התשתית ו־Ansible מגדיר אותה.

## כשלים נפוצים

- **שגיאות YAML.** הזחה שגויה היא הסיבה הנפוצה ביותר לכשל כבר בהתחלה.
- **חיבור נכשל.** בעיית SSH, מפתח, `host key checking` או משתמש שגוי. בודקים עם `ansible all -m ping -vvv`.
- **הרשאות.** משימה שנכשלת בלי `become`, או משתמש ללא הרשאת sudo.
- **ריצה איטית.** הרבה יעדים עם מעט תהליכים מקביליים. מגדילים את `forks` ומפעילים `pipelining`.
- **סודות בגלוי.** משתנים עם סיסמאות בקובץ רגיל נחשפים בקוד, ולכן משתמשים ב־vault.

## אמירות נפוצות – מתי נכון ומתי לא

- "Ansible דורש סוכן על כל שרת" – לא. הוא מתחבר לפי דרישה, ובדרך כלל דרך SSH.
- "כל playbook אידמפוטנטי" – לא. רק מה שנכתב ממודולים שהם כאלה, ובלי פקודות חופשיות שאינן מוגנות בתנאי.
- "Ansible מחליף את Terraform" – לא. הם משלימים: יצירת תשתית לעומת הגדרה שלה.

## מונחים באנגלית וכינויים

Ansible, playbook, play, task, module, inventory, role, handler, facts, Jinja2, template, vault, ansible-vault, ansible-playbook, agentless, become, AWX, Ansible Galaxy, configuration management. בעברית: אנסיבל, אוטומציה, ניהול תצורה.

## מקורות לבדיקה

- מבוא ל־Ansible – https://docs.ansible.com/ansible/latest/getting_started/introduction.html
- Playbooks – https://docs.ansible.com/ansible/latest/playbook_guide/playbooks_intro.html
- Roles – https://docs.ansible.com/ansible/latest/playbook_guide/playbooks_reuse_roles.html
