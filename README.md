# فیدساز — RSS Feed Builder

ساخت لینک فید خبری برای منابع فارسی، بدون کلید API و بدون سرور.

**نسخه زنده:** https://bahrambaba.github.io/rss-builder/

- **Bing News** — برای هر کلمه یک فید جدا (`setmkt=fa-IR`، نتایج فارسی)
- **Google News** — همه کلمه‌ها در یک فید (`OR` / همه با هم / عبارت دقیق)

صفحه یک فایل است (`index.html`)؛ لوکال هم با دوبار کلیک کار می‌کند. تست داخلی: `index.html?test`

## لیست فیدها: `feeds.txt`

هر خط یک فید، به شکل `آدرس` یا `نام|آدرس`. خطوط `#` نادیده گرفته می‌شوند.

می‌توانی دستی ویرایش کنی، یا از دکمه **＋ لیست** در صفحه وب استفاده کنی: صفحه با یک
fine-grained token (فقط `Contents: Read and write` روی همین ریپو) فید را در `feeds.txt` کامیت می‌کند.
توکن فقط در `localStorage` مرورگر می‌ماند.

## ارسال روزانه به تلگرام (اختیاری)

`watch.py` هر روز فیدها را می‌خواند و **برای هر خبر یک عکس با کپشن** می‌فرستد: تصویر صفحه خبر، تیتر، خلاصه، «منبع» لینک‌دار و امضای کانال.

1. در `Settings → Secrets and variables → Actions` این سکرت‌ها را بساز:

| نام | مقدار |
|---|---|
| `TG_TOKEN` | توکن ربات از `@BotFather` |
| `TG_CHAT` | `chat.id` از `getUpdates` |
| `GEMINI_API_KEY` | کلید رایگان از `aistudio.google.com` (اختیاری — بدون آن خلاصه از توضیح فید ساخته می‌شود) |

2. تب **Actions** → `daily-feed` → **Run workflow**.

زمان‌بندی: هر روز ۰۵:۱۷ UTC (۰۸:۴۷ تهران). `seen.json` خودکار کامیت می‌شود تا تکراری فرستاده نشود.

اختیاری (در `Settings → Variables`): `MAX_ITEMS` (پیش‌فرض ۳۰ در هر فید)، `MAX_AGE_DAYS` (پیش‌فرض ۳)، `GEMINI_MODEL` (پیش‌فرض `gemini-2.5-flash`).
تست: `python watch.py --test`
