# Reporter Assistant — Phase 1

دستیار گزارش‌ساز سازمانی، نسخه آزمایشی اتصال و شناسایی ساختار SQL Server.

## پیش‌نیازها
- Python 3.11+
- Microsoft ODBC Driver 18 for SQL Server
- SQL Server read-only account
- SQL Server TLS certificate trusted by application host

## راه‌اندازی در Windows PowerShell
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
python run.py
```

در `.env` مقادیر واقعی اتصال و یک APP_API_KEY تصادفی طولانی را وارد کنید. فایل `.env` را هرگز commit نکنید.

Swagger: http://127.0.0.1:8000/docs

برای endpointهای محافظت‌شده هدر `x-api-key` را ارسال کنید.

## Endpoints
- `GET /health`
- `GET /api/db/test`
- `GET /api/schema/tables?schema=SLS3`
- `GET /api/schema/columns?schema=SLS3&table=InvoiceItem`
- `GET /api/schema/relationships?schema=SLS3`

## Security
- نسخه فعلی فقط به localhost گوش می‌دهد؛ برای استفاده سازمانی پشت reverse proxy با HTTPS و احراز هویت قرار دهید.
- هیچ endpoint اجرای SQL دلخواه وجود ندارد.
- ApplicationIntent=ReadOnly جایگزین مجوزهای فقط خواندنی SQL Server نیست.
- مشاهده metadata تابع مجوزهای SQL Server است؛ VIEW DEFINITION را تنها در صورت نیاز اعطا کنید.
- پیش از تولید: rate limiting، audit logging، user authorization، secret management و محدودسازی schemaها لازم است.

## Roadmap
1. اتصال و metadata (این فاز)
2. Semantic layer و تعاریف شاخص‌های فروش
3. موتور پرسش فارسی به SQL کنترل‌شده
4. جدول، نمودار و خروجی Excel/PDF


## تاریخچه دائمی گزارش‌ها (مرحله ۵)

- پس از اجرای موفق هر گزارش در `/assistant`، سرور نسخه همان پاسخ را به‌صورت خودکار ذخیره می‌کند. سؤال ناموفق یا نیازمند توضیح ذخیره نمی‌شود. اگر ذخیره ناموفق باشد، نتیجه گزارش با هشدار نمایش داده می‌شود.
- در منوی «تاریخچه دائمی»، پس از وارد کردن کلید API روی «بارگذاری تاریخچه» کلیک کنید؛ گزارش‌های جدیدتر ابتدا نمایش داده می‌شوند. بازکردن گزارش به SQL Server یا سرویس AI نیاز ندارد. تاریخ، بازه، هشدارهای زمان تهیه و خروجی‌های موجود حفظ می‌شوند. اگر گزینه سؤال مرتبط فعال باشد، بازگشایی گزارش قدیمی آن گزارش را مبنای سؤال بعدی قرار می‌دهد و زمینه مکالمه قبلی را جایگزین می‌کند؛ برای مشاهده مستقل، ابتدا گزینه سؤال مرتبط را غیرفعال کنید. اگر گزارش قدیمی فاقد report_state باشد، برای ادامه دقیق باید گزارش اصلی مجدداً اجرا شود.
- «گفت‌وگوی جدید» فقط حافظه نشست را پاک می‌کند. حذف یک گزارش از آرشیو با تأیید کاربر انجام می‌شود؛ فایل‌های صادرشده یا نسخه‌های پشتیبان قبلی را حذف نمی‌کند.
- محل پیش‌فرض فایل مستقل SQLite: `data/report_history.sqlite3`. برای تغییر محل، متغیر اختیاری `REPORT_HISTORY_DB` را در `.env` با مسیر مطلق فایل تنظیم کنید. نیازی به تغییر SQL Server یا نصب بسته جدید نیست.
- آرشیو حاوی متن پرسش و اطلاعات تجاری گزارش است؛ رمزنگاری داخلی ندارد. پوشه را در سرور با مجوزهای سیستم‌عامل محدود کنید، در Git قرار ندهید و برای نگهداری نسخه پشتیبان، سرویس را متوقف کنید یا از روش سازگار با SQLite استفاده کنید. هر گزارش حداکثر ۲۰۰ ردیف و ۲ مگابایت ذخیره می‌شود؛ حذف خودکار دوره‌ای وجود ندارد. گزارش‌های قبلی که پیش از فعال‌شدن این قابلیت اجرا شده‌اند خودکار بازسازی نمی‌شوند.
- **نسخه آزمایشی تک‌کلیدی:** تمام دارندگان `APP_API_KEY` همان آرشیو مشترک را می‌بینند و می‌توانند حذف کنند. تفکیک واقعی کاربران و نقش‌ها هنوز مرحله بعدی نقشه راه است؛ این نسخه برای استقرار چندکاربره حساس آماده نیست.

APIهای محافظت‌شده (با هدر `x-api-key`):
- `GET /api/reports/history?limit=25&before_id=...` (صفحه‌بندی بر اساس آخرین شناسه)
- `GET /api/reports/history/{report_id}` (بازیابی snapshot)
- `DELETE /api/reports/history/{report_id}` (حذف آرشیو)

آزمون‌ها:
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
# اختیاری، در صورت نصب Node.js جدید:
node --test tests/ui/*.mjs
```
