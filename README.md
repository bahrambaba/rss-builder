# فیدساز — RSS Feed Builder

ساخت لینک فید خبری برای منابع فارسی، بدون کلید API و بدون سرور.

**نسخه زنده:** https://bahrambaba.github.io/rss-builder/

- **Bing News** — برای هر کلمه یک فید جدا (`setmkt=fa-IR`، نتایج فارسی)
- **Google News** — همه کلمه‌ها در یک فید (`OR` / همه با هم / عبارت دقیق)

صفحه یک فایل است (`index.html`)؛ لوکال هم با دوبار کلیک کار می‌کند. تست داخلی: `index.html?test`

## ارسال روزانه به تلگرام (اختیاری)

`watch.py` هر روز فیدها را می‌خواند و **برای هر فید یک پیام خلاصه** می‌فرستد.

1. در `Settings → Secrets and variables → Actions` سه سکرت بساز:

| نام | مقدار |
|---|---|
| `FEEDS` | آدرس فیدها، با کاما جدا؛ می‌توانی `نام\|آدرس` بدهی |
| `TG_TOKEN` | توکن ربات از `@BotFather` |
| `TG_CHAT` | `chat.id` از `getUpdates` |

2. تب **Actions** → `daily-feed` → **Run workflow**.

زمان‌بندی: هر روز ۰۵:۰۰ UTC (۰۸:۳۰ تهران). `seen.json` خودکار کامیت می‌شود تا تکراری فرستاده نشود.

متغیر اختیاری: `MAX_ITEMS` (پیش‌فرض ۳۰ مورد در هر فید). تست: `python watch.py --test`
