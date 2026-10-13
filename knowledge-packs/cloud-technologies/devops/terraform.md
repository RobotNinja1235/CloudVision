# Terraform — תשתית כקוד

## תשובה קצרה בעברית

Terraform הוא כלי של HashiCorp לניהול תשתית כקוד (Infrastructure as Code): מתארים בקבצי HCL את המשאבים הרצויים, כמו רשתות, מכונות ומסדי נתונים אצל ספקי ענן, ו־Terraform מחשב את ההפרש בין התיאור למצב בפועל ומבצע רק אותו. הזרימה היא `terraform init`, אחריו `terraform plan` שמציג מה ישתנה בלי לשנות דבר, ואז `terraform apply` שמבצע. המצב הידוע נשמר בקובץ state, והמשאבים נוצרים באמצעות providers.

## מושגי יסוד

- **HCL.** שפת התיאור של Terraform. כל בלוק `resource` מתאר משאב אחד, למשל מכונה או רשת.
- **provider.** תוסף שיודע לדבר עם ספק מסוים (AWS, Azure, Google Cloud, Kubernetes ועוד) דרך ה־API שלו.
- **state.** קובץ שמתאר אילו משאבים אמיתיים מתאימים לאילו בלוקים בקוד. בלעדיו Terraform אינו יודע מה כבר נוצר.
- **plan.** חישוב ההפרש בין הקוד, ה־state והמצב בפועל. הוא מסמן יצירה (`+`), עדכון (`~`), מחיקה (`-`) והחלפה (`-/+`).
- **module.** קבוצת משאבים שנארזת ונקראת מחדש עם פרמטרים, כדי לא לחזור על אותו קוד.
- **variables ו־outputs.** משתנים הם הפרמטרים של התצורה, ו־outputs הם ערכים שהיא מחזירה, למשל כתובת של משאב שנוצר.

## הזרימה

1. `terraform init` מוריד providers ו־modules ומאתחל את מקום שמירת ה־state.
2. `terraform plan` מציג את הפעולות המתוכננות. קוראים אותו לפני כל ביצוע.
3. `terraform apply` מבצע את התוכנית. `terraform destroy` מוחק את כל מה שהתצורה יצרה.
4. `terraform import` מכניס משאב קיים שנוצר ידנית לניהול של Terraform.

## state

- **מקומי ומרוחק.** לעבודה בצוות שומרים את ה־state בשירות מרוחק (backend) כמו אחסון אובייקטים, ולא על המחשב של מפתח.
- **נעילה.** backend מרוחק נועל את ה־state בזמן ביצוע, כדי ששני אנשים לא ישנו אותו בו־זמנית.
- **מידע רגיש.** ה־state עלול להכיל סיסמאות וערכים סודיים בגלוי, ולכן מגבילים לו גישה ומצפינים אותו.
- **אובדן.** state שאבד מותיר משאבים אמיתיים שאין מי שמנהל אותם, ולכן מגבים אותו.

## סטייה (drift)

אם מישהו משנה משאב ידנית מחוץ ל־Terraform, המצב בפועל שונה מה־state. `terraform plan` מזהה זאת ומציע להחזיר את המשאב לתיאור שבקוד. `terraform plan -refresh-only` מעדכן את ה־state לפי המציאות בלי לשנות את המשאבים.

## שיטות טובות

- סוקרים את תוצאת `plan` כמו שסוקרים קוד, ובמיוחד שורות של מחיקה והחלפה.
- מריצים `apply` בצנרת מבוקרת ולא מהמחשב של מפתח.
- מגבילים משאבים קריטיים בעזרת `lifecycle { prevent_destroy = true }`.
- מקבעים גרסאות של providers ושל modules, כדי שתוצאה לא תשתנה בין הרצות.

## OpenTofu

OpenTofu הוא פיצול קוד פתוח של Terraform, ששומר על אותו רעיון ועל אותה שפה לצורכי עבודה שוטפים.

## Terraform ו־Ansible

Terraform מתאים בעיקר ליצירה וניהול של משאבי תשתית (רשת, שרתים, שירותים מנוהלים), והוא שומר מצב. Ansible מתאים בעיקר להגדרת התצורה בתוך השרתים (התקנות, קבצים, שירותים). בפועל משלבים: Terraform מקים את התשתית ו־Ansible מגדיר אותה.

## אמירות נפוצות – מתי נכון ומתי לא

- "`apply` בטוח כי עשיתי `plan`" – רק אם ה־plan שנסקר הוא שמבוצע, ושאיש לא שינה את המצב ביניהם.
- "Terraform מנהל גם את מה שיצרתי ידנית" – רק אחרי `import`, ועם קוד שמתאר אותו.
- "אפשר למחוק את קובץ ה־state, הכול נמצא בענן" – לא. בלי state Terraform אינו יודע אילו משאבים שלו, ועלול ליצור כפילויות.

## מונחים באנגלית וכינויים

Terraform, OpenTofu, Infrastructure as Code, IaC, HCL, provider, resource, module, state, tfstate, backend, plan, apply, destroy, import, workspace, drift, lifecycle. בעברית: טרפורם, תשתית כקוד, מצב, סטייה.

## מקורות לבדיקה

- מבוא ל־Terraform – https://developer.hashicorp.com/terraform/intro
- State – https://developer.hashicorp.com/terraform/language/state
- זרימת העבודה – https://developer.hashicorp.com/terraform/intro/core-workflow
