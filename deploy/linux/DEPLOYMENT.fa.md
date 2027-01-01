# استقرار روی Linux (سرور مستقل یا رایانه عادی)

همان کد و همان لایسنس Windows روی Linux قابل اجرا هستند. IP، پورت، مسیر
دیتابیس‌ها، لاگ و TLS از .env تنظیم می‌شوند. طراحی launcher تک worker و
TLS مستقیم است. برای نصب Linux دارای systemd نمونه unitهای همین پوشه را
استفاده کنید؛ بدون systemd اجرای foreground کافی است.

## پیش‌نیازها و تنظیم

- Python 3.12/3.13 دارای venv و ODBC Driver 18 مخصوص توزیع Linux را با
  راهنمای رسمی Microsoft نصب کنید؛ اتصال به همان SQL Server موجود است.
- نسخه مشخص پروژه با مسیر نمونه `/opt/reporter-assistant`، و حساب سرویس
  اختصاصی بدون root به نام `reporter` آماده شود. مثال unitها با این نام‌ها
  هماهنگ است؛ هنگام استفاده از مسیر دیگر هر سه فایل unit را تطبیق دهید.
- مالک کد/venv و .env حساب انتشار IT یا root؛ حساب reporter فقط خواندن
  و اجرای آن‌ها. داده‌ها/لاگ `/var/lib/reporter-assistant` و backup
  `/var/backups/reporter-assistant` باید از قبل با مالک reporter و
  دسترسی محدود 0700 ایجاد شوند؛ TLS و .env با دسترسی خواندن محدود
  reporter (مثلاً root:reporter و 0640 برای فایل)، بدون مجوز نوشتن.
  License عمومی و فایل امضاشده نیز read-only برای سرویس باشند.
- [راهنمای مالک لایسنس](../LICENSE.fa.md) و مراحل backup/verify/recover
  مستقل از سیستم‌عامل هستند. استفاده از نام‌های ثابت SQLite برای انتقال
  بین Windows و Linux امکان‌پذیر است؛ .env و TLS جداگانه مدیریت شوند.

در ریشه پروژه روی checkout توسعه قبل از نصب anchor:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m unittest discover -s tests -v
```

بعد از انتقال لایسنس امضاشده و عمومی، نمونه تنظیمات production را با IP
خصوصی و DNS واقعی خود جایگزین کنید؛ مسیرهای نمونه فقط جهت راهنما هستند:

```dotenv
APP_AUTH_MODE=users
APP_SESSION_SECURE=yes
DB_TRUST_SERVER_CERTIFICATE=no
APP_ALLOWED_HOSTS=reporter.company.local
REPORT_DEPLOY_HOSTNAME=reporter.company.local
REPORT_DEPLOY_BIND=192.168.10.20
REPORT_DEPLOY_PORT=8443
REPORT_LICENSE_MODE=required
REPORT_LICENSE_FILE=/etc/reporter-assistant/company.license.json
REPORT_USERS_DB=/var/lib/reporter-assistant/users.sqlite3
REPORT_HISTORY_DB=/var/lib/reporter-assistant/report_history.sqlite3
REPORT_AUDIT_DB=/var/lib/reporter-assistant/audit.sqlite3
REPORT_SOURCES_DB=/var/lib/reporter-assistant/data_sources.sqlite3
REPORT_SOURCES_KEY_FILE=/var/lib/reporter-assistant/source_credentials.key
REPORT_SOURCE_ALLOW_UNTRUSTED_TLS=no
REPORT_DEPLOY_LOG_DIR=/var/lib/reporter-assistant/logs
REPORT_DEPLOY_TLS_CERT=/etc/reporter-assistant/tls/fullchain.pem
REPORT_DEPLOY_TLS_KEY=/etc/reporter-assistant/tls/privatekey.pem
```

گواهی معتبر CA و SAN نام واقعی، و SQL Server certificate معتبر الزامی‌اند.
مقادیر DB و مدل را با گزینه‌های واقعی خود تکمیل کنید. مرورگر کاربر نیاز
به Python یا سیستم‌عامل مشابه ندارد. برای رایانه محلی IP loopback، نام
localhost و گواهی مناسب همان نام را انتخاب کنید. اگر لایسنس معتبر،
مدیر فعال و تنظیمات صحیح وجود دارند:

```bash
.venv/bin/python -m app.deployment check
.venv/bin/python -m app.deployment serve
```

در ترمینال دیگر و روی کلاینت مجاز، با URL واقعی و CA مورد اعتماد:

```bash
.venv/bin/python -m app.deployment probe https://reporter.company.local:8443
```

## راه‌اندازی خودکار در Linux دارای systemd

فقط بعد از اجرای دستی موفق و پس از بررسی مسیرها/حساب/سیاست IT، واحدهای
نمونه را نصب کنید (این دستورات باید توسط مسئول سرور با sudo اجرا شوند):

```bash
sudo install -m 0644 deploy/linux/reporter.service /etc/systemd/system/reporter.service
sudo install -m 0644 deploy/linux/reporter-backup.service /etc/systemd/system/reporter-backup.service
sudo install -m 0644 deploy/linux/reporter-backup.timer /etc/systemd/system/reporter-backup.timer
sudo systemctl daemon-reload
sudo systemctl enable --now reporter.service
sudo systemctl enable --now reporter-backup.timer
sudo systemctl status reporter.service
sudo systemctl list-timers reporter-backup.timer
```

فایل‌های unit فقط به مسیر داده/backup لازم مجوز نوشتن می‌دهند. بر اساس
مسیرهای واقعی آن‌ها را تنظیم کنید. TCP پورت را فقط برای subnet مجاز
سازمان در firewall باز کنید. فعال‌کردن سرویس و timer خودکار به معنی
تأیید شروع پس از reboot نیست؛ این مورد را عملاً تست کنید.

```bash
sudo systemctl start reporter-backup.service
sudo systemctl status reporter-backup.service
sudo journalctl -u reporter.service -n 50 --no-pager
```

محتوای backup حساس است؛ ذخیره رمزنگاری‌شده، دسترسی محدود و نگهداری
خارج سرور با سیاست سازمان ضروری است. برای migration/rollback مراحل
[راهنمای Windows](../windows/DEPLOYMENT.fa.md) را با معادل Linux اجرا کنید:
سرویس و timer را در پنجره نگهداری متوقف کنید، snapshot بررسی‌شده را در
مسیر تازه recover کنید، .env را به آن اشاره دهید و فایل‌های فعال قبلی
را حفظ کنید. برای تنظیمات واحدهای systemd به مستندات رسمی
https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html
مراجعه کنید.

مرحله ۱۲: مسیرهای منابع داده و کلید را در تنظیمات سرویس تعیین کنید؛ با حساب سرویس یک‌بار `python -m app.data_sources init-key` اجرا کنید. در بازیابی، کلید قبلی را از پشتیبان امن جداگانه بازیابی کنید، نه با تولید کلید جدید. مجوز فایل کلید فقط برای حساب سرویس و مدیر نصب باشد.

مرحله ۱۸.۲: پشتیبان نسخه ۳ فایل مستقل
`report_history.sqlite3.learned.sqlite3` را نیز در صورت وجود ثبت می‌کند.
مسیر آن با افزودن پسوند `.learned.sqlite3` به `REPORT_HISTORY_DB`
تعیین می‌شود. در بازیابی نام استاندارد فایل تاریخچه و فایل همراه را
حفظ کنید. پشتیبان‌های نسخه ۱ و ۲ همچنان قابل بازیابی‌اند؛ تاریخچه جدید
در اولین اجرای گزارش ساخته می‌شود.
