# راهنمای مرحله ۱۱ — استقرار دستیار گزارش‌ساز در شبکه داخلی ویندوز

این راهنما برای یک گره مستقل Windows 10/11 یا Windows Server با Python
ماشین‌گسترده پشتیبانی‌شده، یک worker و TLS مستقیم در نظر گرفته شده است؛
این نسخه reverse proxy/IIS، AD/SSO، HA و مقیاس چندپردازشی را پیکربندی نمی‌کند.
هیچ اسکریپتی خودکار firewall، گواهی، کاربر Windows یا Task Scheduler را تغییر نمی‌دهد.
قبل از باز کردن پورت حتماً در محیط آزمایشی مراحل پذیرش زیر را انجام دهید.

## ۱. تهیه نسخه پشتیبان از سیستم فعلی (قبل از مهاجرت)

در PowerShell از ریشه پروژه روی سیستم فعلی:

```powershell
$Py = 'D:\Projects\.venv\Scripts\python.exe'
& $Py -m app.deployment backup --destination 'D:\ReporterBackups'
```

مسیر مقصد نمونه، خارج از مخزن و باید قبلاً با ACL محدود و فضای کافی آماده شود.
فرمان پوشه یکتای `reporter-YYYYMMDDTHHMMSSZ-xxxxxxxx` و manifest را می‌سازد.
مسیر کامل چاپ‌شده را جایگزین مقدار نمونه کنید:

```powershell
& $Py -m app.deployment verify 'D:\ReporterBackups\reporter-EXAMPLE'
```

سه فایل SQLite کاربران، تاریخچه، رویدادها با SQLite Backup API به‌صورت
مجزا و سازگار کپی و checksum/quick_check می‌شوند. در نسخه کپی نشست‌های
کاربران حذف می‌شوند، ولی نشست‌های فعال سیستم جاری تغییر نمی‌کنند. تاریخچه
و audit که هنوز ایجاد نشده باشند صریحاً در manifest مشخص می‌شوند؛ فایل
کاربران و حداقل یک مدیر فعال الزامی‌اند. ساخت snapshot ناقص منتشر نمی‌شود.
پشتیبان‌گیری در حین استفاده ممکن است؛ برای cutover کاملاً هماهنگ، سرویس را
متوقف کنید و نسخه نهایی را تهیه کنید. این سه فایل یک تراکنش مشترک ندارند.

پشتیبان شامل اطلاعات حساس و hash رمزها است و با رمزنگاری داخلی ذخیره نمی‌شود:
ACL محدود، BitLocker یا ذخیره‌سازی رمزنگاری‌شده و یک نسخه آفلاین خارج از سرور
در نظر بگیرید. `.env`، کلید خصوصی TLS و DWH عمداً در backup قرار نمی‌گیرند؛
تنظیمات/کلیدها به صورت جداگانه در محفظه امن IT پشتیبان‌گیری شوند. checksum
کنترل خرابی است نه امضای دیجیتال یا اثبات اصالت در برابر تغییر عمدی.

## ۲. آماده‌سازی سرور مقصد

- IP ثابت خصوصی، DNS داخلی و نامی مثل `reporter.company.local` انتخاب کنید
  (تمام مقادیر نمونه‌اند، از IP/دامنه واقعی سازمان استفاده کنید).
- Python مناسب برای حساب سرویس نصب کنید؛ Python مخصوص حساب Microsoft Store
  ممکن است در نشست غیرتعاملی حساب سرویس در دسترس نباشد. ODBC Driver 18
  و دسترسی شبکه خروجی به SQL Server و API مدل لازم است.
- از شاخه آزمایشی `fix/data-freshness-status` نسخه مشخص را روی سرور دریافت
  کنید. پیشنهاد مسیر کد `D:\Reporter-Assistant`، داده `D:\ReporterData`،
  پشتیبان `D:\ReporterBackups` و TLS `D:\ReporterTLS`.
- حساب Windows اختصاصی غیرادمین برای اجرا تعریف کنید. پوشه کد با دسترسی
  خواندن/اجرا برای آن حساب و نوشتن فقط برای مسئول انتشار؛ پوشه داده/لاگ/backup
  با دسترسی Modify برای حساب سرویس و دسترسی مدیریتی محدود به IT. دسترسی
  عمومی Users/Everyone را از پوشه‌های حساس بردارید. فایل `.env` و کلید TLS
  فقط برای حساب سرویس و مدیران مجاز قابل خواندن باشند. از GUI ACL یا سیاست
  سازمان استفاده و effective access را بررسی کنید. دستورات این راهنما ACL
  سیستم موجود را تغییر نمی‌دهند.
- در ریشه پروژه، در PowerShell:

```powershell
python -m venv .venv
$Py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $Py -m pip install -r requirements-test.txt
& $Py -m unittest discover -s tests -v
```

روی مقصد خالی برای مهاجرت، نسخه‌ای از backup را به مقصد منتقل کنید. با
دستور recover مسیر **جدید و غیرموجود** بسازید:

```powershell
& $Py -m app.deployment recover 'D:\ReporterBackups\reporter-EXAMPLE' --target 'D:\ReporterData-Recovered'
```

فایل‌های بازیابی‌شده به‌صورت جداگانه آماده‌اند؛ هیچ فایل فعال overwrite
نمی‌شود. اگر نصب کاملاً جدید و بدون backup است، پس از تنظیم مسیر کاربران
با `& $Py -m app.auth_store bootstrap --username admin` مدیر اولیه بسازید.

## ۲.۱. لایسنس امضاشده

قبل از bootstrap در نصب جدید یا اجرای production، مطابق [راهنمای مالک لایسنس](../LICENSE.fa.md)، فایل امضاشده و کلید عمومی مالک را نصب کنید. کلید خصوصی صادرکننده نباید روی سرور باشد.

## ۳. تنظیمات production و HTTPS

از `.env.example` الگو بگیرید؛ فایل موجود را بی‌دلیل جایگزین نکنید. مقادیر
DB و مدل معتبر خودتان را حفظ کنید. موارد زیر را **با مقادیر واقعی** تنظیم کنید:

```dotenv
APP_AUTH_MODE=users
APP_SESSION_SECURE=yes
REPORT_LICENSE_MODE=required
REPORT_LICENSE_FILE=D:/ReporterData-Recovered/company.license.json
DB_TRUST_SERVER_CERTIFICATE=no
APP_ALLOWED_HOSTS=reporter.company.local
REPORT_DEPLOY_HOSTNAME=reporter.company.local
REPORT_DEPLOY_BIND=192.168.10.20
REPORT_DEPLOY_PORT=8443
REPORT_DEPLOY_TLS_CERT=D:/ReporterTLS/fullchain.pem
REPORT_DEPLOY_TLS_KEY=D:/ReporterTLS/privatekey.pem
REPORT_DEPLOY_LOG_DIR=D:/ReporterData-Recovered/logs
REPORT_USERS_DB=D:/ReporterData-Recovered/users.sqlite3
REPORT_HISTORY_DB=D:/ReporterData-Recovered/report_history.sqlite3
REPORT_AUDIT_DB=D:/ReporterData-Recovered/audit.sqlite3
REPORT_SOURCES_DB=D:/ReporterData-Recovered/data_sources.sqlite3
REPORT_SOURCES_KEY_FILE=D:/ReporterData-Recovered/source_credentials.key
REPORT_SOURCE_ALLOW_UNTRUSTED_TLS=no
```

برای TLS وب از گواهی CA مورد اعتماد کلاینت‌ها استفاده کنید؛ SAN نام DNS
واقعی سامانه را پوشش دهد، تاریخ انقضا را در مانیتورینگ IT کنترل کنید. اگر
CA داخلی دارید ریشه CA باید از مسیر مدیریت مورد اعتماد ویندوز در کلاینت‌ها
نصب شود. fullchain در قالب PEM، کلید خصوصی PEM جدا، بدون passphrase برای
اجرای غیرتعاملی و دارای ACL محدود. این ابزار گواهی تولید یا اعتماد کلاینت
را نصب نمی‌کند و HTTP عمومی یا wildcard bind را نمی‌پذیرد. از گواهی وب
برای SQL Server به صورت خودکار استفاده نمی‌شود: SQL Server باید گواهی
سرور معتبر با نام DB_SERVER مورد اعتماد حساب سرویس داشته باشد؛ مقدار
`DB_TRUST_SERVER_CERTIFICATE=yes` در launcher production رد می‌شود.
با خواندن DWH فقط از login مجزا با مجوز SELECT لازم استفاده کنید؛
`ApplicationIntent=ReadOnly` به تنهایی جایگزین مجوز SQL نیست.

## ۴. preflight و اجرای آزمایشی

```powershell
& $Py -m app.deployment check
& $Py -m app.deployment serve
```

preflight لایسنس امضاشده، حالت حساب‌ها، cookie امن، hostname، IP خصوصی مشخص، جفت کلید و
گواهی، سه مسیر مجزای SQLite، مدیر فعال، دسترسی فایل‌ها، نصب وابستگی‌ها،
ODBC و `SELECT 1` با اتصال DWH رمز‌شده را کنترل می‌کند. اعتبار نام و زنجیره
گواهی وب در probe و مرورگر ارزیابی می‌شوند. وجود کلید/نام مدل بررسی می‌شود
ولی فراخوانی واقعی AI در preflight انجام نمی‌شود؛ مجوزهای واقعی SQL را
IT باید کنترل کند.

از یک PowerShell دیگر روی سرور و سپس کلاینت مجاز:

```powershell
& $Py -m app.deployment probe 'https://reporter.company.local:8443'
```

اگر CA داخلی در trust store Python نیست، `--ca-file D:\ReporterTLS\ca-root.pem`
را فقط با ریشه CA معتبر و تأییدشده سازمان اضافه کنید. بررسی TLS یا hostname
را غیرفعال نکنید. probe با HTTPS و بدون redirect، وضعیت liveness را بررسی
می‌کند؛ موفقیت آن به معنی صحت گزارش یا مجوزهای DWH نیست.
URL رابط: `https://reporter.company.local:8443/login`.
از Firewall فقط TCP پورت واقعی روی IP مشخص برای subnetهای مجاز سازمان
اجازه دهید، نه Any/اینترنت. نمونه IP/نام و subnet واقعی را IT تعیین کند.
از Port Forwarding عمومی استفاده نکنید.

launcher یک worker، عدم اعتماد به هدرهای proxy، عدم access log خام، سقف
هم‌زمانی ۳۲، keepalive پنج ثانیه و لاگ چرخشی محدود ۵ MiB × ۶ فایل دارد.
برای ظرفیت بیشتر ابتدا load test کنید؛ rate limiter بین پردازنده‌ها اشتراکی
نیست و این راه‌اندازی به صورت چند worker پشتیبانی نمی‌شود. stdout/لاگ خطا
همچنان می‌تواند اطلاعات عملیاتی حساس داشته باشد؛ دسترسی محدود بماند.

## ۵. اجرا پس از روشن‌شدن ویندوز (Task Scheduler)

پس از اجرای دستی و probe موفق، در Task Scheduler با Create Task دو کار
بسازید. حساب سرویس باید مجوز Log on as a batch job و دسترسی فایل‌ها را
داشته باشد. گزینه Run whether user is logged on or not و Run with highest
privileges خاموش. رمز Windows را فقط در GUI امن Task Scheduler وارد کنید.

| تنظیم | Reporter-Assistant | Reporter-Backup |
|---|---|---|
| Trigger | At startup (یک دقیقه تأخیر) | هر روز ساعت کم‌باری |
| Program/script | مسیر کامل `.venv\Scripts\python.exe` | همان مسیر Python |
| Arguments | `-m app.deployment serve` | `-m app.deployment backup --destination "D:\ReporterBackups"` |
| Start in | مسیر کامل ریشه پروژه | همان ریشه پروژه |
| If task is already running | Do not start a new instance | Do not start a new instance |
| Execution time limit | بدون محدودیت برای سرویس | به‌اندازه پنجره پشتیبان‌گیری |
| Failure retry | هر ۱ دقیقه تا ۳ بار | طبق سیاست IT |

در task سرویس گزینه stop if switches to battery را متناسب با سرور ثابت
بررسی کنید. برای اجرای دستی گزینه Run را استفاده کنید. در کار روزانه
پشتیبان‌های قدیمی را پس از آزمون صحت و طبق سیاست نگهداری سازمان پاک کنید؛
ابزار به‌صورت خودکار backup قبلی را حذف نمی‌کند. برای هشدار شکست Task
Scheduler Last Run Result/Event Log و مانیتورینگ HTTPS سازمان را فعال کنید.
راه‌اندازی خودکار و رفتار restart فقط بعد از آزمون real reboot تأیید می‌شوند.
دو wrapper اختیاری `Start-Reporter.ps1` و `Backup-Reporter.ps1` در همین
پوشه موجودند؛ Task Scheduler می‌تواند مستقیماً Python را اجرا کند.

## ۶. چک‌لیست پذیرش

- [ ] تمام تست‌های Python و Node موفق.
- [ ] preflight و probe معتبر تحت همان حساب سرویس؛ reboot و دسترسی مستقل از login ویندوز.
- [ ] ورود مدیر و کارشناس و مشاهده‌گر، رد API بدون مجوز، خروج و قفل حساب.
- [ ] گزارش واقعی DWH، داشبورد، فیلتر، Excel/PDF و سنجش عددی با مرجع SQL.
- [ ] ایجاد رویداد موفق/ناموفق؛ دسترسی فقط مدیر.
- [ ] چند کاربر هم‌زمان در ساعت کم‌باری؛ زمان پاسخ و بار SQL قابل قبول.
- [ ] بررسی دسترسی از subnet مجاز و عدم دسترسی از شبکه غیرمجاز.
- [ ] backup موفق، verify و recover آزمایشی روی مسیر جدید؛ ورود قبلی باید باطل باشد.
- [ ] پایش فضای دیسک، انقضای گواهی، log، backup و ETL.
- [ ] تأیید سیاست سازمان برای ارسال سؤال/schema به سرویس مدل خارجی؛
  اطلاعات محرمانه یا داده‌های غیرمجاز را در سؤال وارد نکنید.

## ۷. به‌روزرسانی و rollback

قبل از به‌روزرسانی نسخه commit فعلی و نسخه وابستگی‌های نصب‌شده را ثبت
کنید، backup نهایی بگیرید و Task سرویس را متوقف/غیرفعال کنید تا خودکار
در حین مهاجرت بالا نیاید. نسخه جدید را در پوشه staging و venv جدا تست کنید؛
فایل‌های .env/SQLite را تحت Git قرار ندهید. با preflight و probe سرویس جدید
را در پنجره نگهداری راه‌اندازی کنید. در rollback، سرویس را متوقف کنید،
از داده فعلی نیز backup بگیرید و snapshot سالم قبلی را در مسیر جدید
recover کنید. .env نسخه قبلی را به آن سه مسیر جدید اشاره دهید؛ فایل‌های
فعلی را حفظ کنید. فایل WAL/SHM زنده را دستی جابه‌جا نکنید. اگر checksum
نامعتبر است یا backup ناقص است از آن برای جایگزینی استفاده نکنید.
نسخه و داده قبلی را پس از بازگشت موفق با تست ورود و گزارش اعتبارسنجی کنید.

## منابع فنی

- Python 3.13 sqlite3 backup API: https://docs.python.org/3.13/library/sqlite3.html#sqlite3.Connection.backup
- Microsoft Task Scheduler: https://learn.microsoft.com/windows/win32/taskschd/about-the-task-scheduler
- Uvicorn settings: https://www.uvicorn.org/settings/

مرحله ۱۲: فایل کلید رمزگذاری منابع را با ACL محدود به حساب سرویس و مدیر نصب در مسیر داده قرار دهید. برای نصب تازه، با حساب سرویس یک‌بار `python -m app.data_sources init-key` اجرا کنید؛ پس از بازیابی SQLite، کلید قبلی را از نسخه پشتیبان امن جداگانه بازیابی کنید.

مرحله ۱۸.۲: پشتیبان نسخه ۳ علاوه بر کاربران، تاریخچه قدیمی، رویدادها و
منابع، فایل `report_history.sqlite3.learned.sqlite3` را نیز در صورت وجود
کپی می‌کند. مسیر زنده آن از `REPORT_HISTORY_DB` با افزودن پسوند
`.learned.sqlite3` به نام فایل تعیین می‌شود. هنگام بازیابی نام استاندارد
فایل تاریخچه و فایل همراه را حفظ کنید. نسخه‌های پشتیبان ۱ و ۲ همچنان
قابل بازیابی‌اند و تاریخچه منابع تازه پس از اولین اجرا ایجاد می‌شود.
