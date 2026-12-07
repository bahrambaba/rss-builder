"""فیدهای خبری را می‌خواند و برای هر خبر یک عکس با کپشن در تلگرام می‌فرستد.

سکرت‌ها: TG_TOKEN، TG_CHAT، GEMINI_API_KEY (اختیاری؛ بدون آن خلاصه از توضیح فید ساخته می‌شود)
فهرست فیدها: فایل feeds.txt (هر خط یک فید).
اختیاری: MAX_ITEMS (پیش‌فرض ۳۰ در هر فید)، MAX_AGE_DAYS (پیش‌فرض ۳ روز)، GEMINI_MODEL

قالب هر خط: «آدرس» یا «نام|آدرس». خطوط شروع‌شده با # نادیده گرفته می‌شوند.
هر دو فرمت RSS 2.0 (Bing) و Atom (Google Alerts) پشتیبانی می‌شود.
اجرا با --probe: فقط تعداد آیتم‌ها را چاپ می‌کند، چیزی نمی‌فرستد.
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

if hasattr(sys.stdout, "reconfigure"):  # کنسول ویندوز cp1252 است و چاپ فارسی را می‌شکند
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ATOM = "{http://www.w3.org/2005/Atom}"
SEEN = Path("seen.json")
GAP = 3  # فاصله بین پیام‌ها تا تلگرام محدود نکند
CAPTION_MAX = 1024  # سقف کپشن عکس در تلگرام
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
NO_META = ("instagram.com", "facebook.com", "google.com")  # صفحه‌شان بی‌فایده یا بسته است

FOOTER = ("---------\n"
          "🏔️ کوهنامه | اخبار کوهنوردی\n"
          '🌐 <a href="https://www.koohnameh.ir/">www.koohnameh.ir</a>\n'
          '✈️ <a href="https://t.me/koohnameh">@koohnameh</a>\n'
          '📸 <a href="https://instagram.com/koohnameh">instagram.com/koohnameh</a>')


def fetch(url, attempts=3, timeout=30):
    """فید را می‌گیرد؛ روی 429/503 و صفحه بلاک HTML صبر و تلاش دوباره می‌کند."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for i in range(attempts):
        last = i == attempts - 1
        try:
            body = urllib.request.urlopen(req, timeout=timeout).read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503) or last:
                raise
        else:
            if not body.lstrip()[:120].lower().startswith(b"<!doctype html"):
                return body
            if last:  # Bing گاهی به جای RSS صفحه محافظت می‌فرستد
                raise ValueError("صفحه HTML به جای فید (بلاک موقت)")
        time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def parse(raw):
    """(عنوان فید, [(title, link, date, description), ...]) برای RSS 2.0 و Atom."""
    root = ET.fromstring(raw)
    if root.tag.endswith("rss"):
        ch = root.find("channel")
        title = (ch.findtext("title") if ch is not None else "") or ""
        rows = [((it.findtext("title") or "").strip(),
                 (it.findtext("link") or "").strip(),
                 (it.findtext("pubDate") or "").strip(),
                 (it.findtext("description") or "").strip())
                for it in root.iter("item")]
    else:
        t = root.find(ATOM + "title")
        title = (t.text if t is not None else "") or ""
        rows = []
        for e in root.iter(ATOM + "entry"):
            link = e.find(ATOM + "link")
            rows.append(((e.findtext(ATOM + "title") or "").strip(),
                         link.get("href") if link is not None else "",
                         (e.findtext(ATOM + "published") or e.findtext(ATOM + "updated") or "").strip(),
                         (e.findtext(ATOM + "summary") or e.findtext(ATOM + "content") or "").strip()))
    return clean(title), rows


TAG = re.compile(r"<[^>]+>")
CTRL = re.compile(r"[\u200b-\u200f\u2066-\u2069]")
DATE = re.compile(r"\s+·\s+\w+ \d{1,2}, \d{4}")


def clean(name):
    """«Google Alert - site:instagram.com "توچال"» → «توچال»."""
    name = re.sub(r"\s*-\s*Bing.*$", "", name.replace("Google Alert - ", ""))
    name = re.sub(r"site:\S+", "", name)
    return name.strip().strip('"').strip()


BLOCK = re.compile(r"<(?:br|/p|/div|/li|/h[1-6]|/tr)\b[^>]*>", re.I)


def clean_text(text, limit=0):
    """تگ‌ها و کاراکترهای کنترلی را پاک و فاصله‌ها را یکی می‌کند."""
    t = html.unescape(text or "")
    t = TAG.sub("", BLOCK.sub(" ", CTRL.sub("", t)))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit].rstrip() + "…" if limit and len(t) > limit else t


def clean_title(title):
    """تگ HTML، کاراکترهای کنترلی، تاریخ و «- Instagram» را از تیتر پاک می‌کند."""
    t = clean_text(title)
    t = DATE.sub("", t)
    t = re.sub(r"\s+-\s+(Instagram|Facebook)$", "", t)
    t = re.sub(r"\s+", " ", t).strip() or "(بدون عنوان)"
    return t[:110] + "…" if len(t) > 110 else t


def ascii_url(url):
    """آدرس‌های دارای حروف فارسی را درصدی می‌کند تا urllib و تلگرام قبول کنند."""
    return urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")


def real_link(url):
    """ریدایرکت google.com/url و bing.com/apiclick را به آدرس مستقیم تبدیل می‌کند."""
    if "google.com/url?" in url or "bing.com/news/apiclick" in url:
        url = parse_qs(urlsplit(url).query).get("url", [url])[0] or url
    return ascii_url(url)


def feed_specs(path=Path("feeds.txt")):
    """فیدها از feeds.txt."""
    if not path.exists():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def parse_feed(spec):
    """«نام|آدرس» یا فقط آدرس → (نام یا None, آدرس)."""
    name, sep, url = spec.partition("|")
    return (name.strip() or None, url.strip()) if sep else (None, spec.strip())


def when(text):
    """تاریخ آیتم به datetime UTC؛ None اگر نبود یا ناخوانا بود."""
    try:
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        try:
            d = parsedate_to_datetime(text)
        except Exception:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def fresh_enough(text, cutoff):
    """True اگر تاریخ آیتم بعد از cutoff باشد. بی‌تاریخ‌ها رد نمی‌شوند."""
    d = when(text)
    return d is None or d >= cutoff


META = re.compile(r"<meta\b[^>]*>", re.I)
ATTR = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")


def extract_meta(markup, base=""):
    """(og:image, توضیح) از تگ‌های متای صفحه خبر."""
    image = desc = ""
    for tag in META.findall(markup):
        attrs = {k.lower(): (a or b or c) for k, a, b, c in ATTR.findall(tag)}
        name = (attrs.get("property") or attrs.get("name") or "").lower()
        content = attrs.get("content") or ""
        if name in ("og:image", "og:image:url", "twitter:image", "twitter:image:src"):
            image = image or content
        elif name in ("og:description", "description", "twitter:description"):
            desc = desc or content
    if image:
        image = urljoin(base, html.unescape(image))
    return image, clean_text(desc)


def page_meta(url):
    """(image, متن) از صفحه خبر؛ خطا → خالی. اینستاگرام و گوگل اصلاً گرفته نمی‌شوند."""
    host = urlsplit(url).netloc.lower()
    if not url or any(h in host for h in NO_META):
        return "", ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fa-IR,fa;q=0.9"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            markup = resp.read(500_000).decode(charset, "replace")
    except Exception as exc:
        print("  meta failed:", exc)
        return "", ""
    return extract_meta(markup, url)


def summary_prompt(title, text):
    """پرامپت سخت‌گیر: فقط بازگویی همان متن، بدون خبر تازه."""
    return ("تو ویرایشگر یک کانال خبری کوهنوردی فارسی هستی. از متن زیر یک خلاصهٔ روان و خبری "
            "در یک تا دو جمله (حداکثر ۳۰۰ کاراکتر) بنویس. فقط از اطلاعات همین متن استفاده کن و "
            "هیچ نام، عدد، تاریخ یا خبر تازه‌ای اضافه نکن. اگر متن کم است، همان تیتر را کوتاه بازگو کن. "
            "خروجی فقط خلاصه باشد: بدون مقدمه، بدون گیومه، بدون هشتگ و بدون تکرار تیتر.\n\n"
            f"تیتر: {clean_title(title)}\nمتن: {clean_text(text)[:1500]}")


def gemini_text(data):
    """متن اولین پاسخ Gemini از JSON خام."""
    try:
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError, TypeError):
        return ""


def gemini(prompt):
    """خلاصه از Gemini؛ بدون کلید یا با خطا رشته خالی برمی‌گرداند."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key or not prompt:
        return ""
    api = os.environ.get("GEMINI_API", "https://generativelanguage.googleapis.com").rstrip("/")
    models = [os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"temperature": 0.2, "maxOutputTokens": 300}}).encode()
    for model in dict.fromkeys(models):
        for attempt in range(2):
            req = urllib.request.Request(f"{api}/v1beta/models/{model}:generateContent?key={key}",
                                         body, {"Content-Type": "application/json"})
            try:
                data = json.loads(urllib.request.urlopen(req, timeout=40).read())
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt == 0:  # سهمیه دقیقه‌ای؛ یک بار صبر
                    time.sleep(8)
                    continue
                if exc.code == 404:  # مدل در دسترس نیست؛ مدل بعدی
                    break
                print("  gemini failed:", exc)
                return ""
            except Exception as exc:
                print("  gemini failed:", exc)
                return ""
            return clean_text(gemini_text(data), 400)
    return ""


def caption(title, summary, link):
    """کپشن عکس: تیتر، خلاصه، «منبع» لینک‌دار و امضای کانال (زیر ۱۰۲۴ کاراکتر)."""
    head = f"<b>{html.escape(clean_title(title))}</b>"
    src = f'<a href="{html.escape(link, quote=True)}">منبع</a>' if link else "منبع"
    body = head + (f"\n\n{html.escape(summary)}" if summary else "") + f"\n\n{src}\n{FOOTER}"
    room = CAPTION_MAX - len(head) - len(src) - len(FOOTER) - 6
    if len(body) > CAPTION_MAX and summary:
        body = head + f"\n\n{html.escape(summary[:max(0, room - 1)])}…\n\n{src}\n{FOOTER}"
    return body


def request(method, payload, token, attempts=4):
    """POST به Bot API با تلاش دوباره؛ True اگر تلگرام قبول کرد."""
    body = json.dumps(payload).encode()
    api = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
    for attempt in range(attempts):
        req = urllib.request.Request(f"{api}/bot{token}/{method}", body,
                                     {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=60)
            return True
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == attempts - 1:
                print("send failed:", method, exc)
                return False
            time.sleep(int(exc.headers.get("Retry-After") or 5))
        except Exception as exc:
            if attempt == attempts - 1:
                print("send failed:", method, exc)
                return False
            time.sleep(5 * (attempt + 1))
    return False


def send_text(text, token, chat):
    return request("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML"}, token)


def send_photo(photo, text, token, chat):
    return request("sendPhoto", {"chat_id": chat, "photo": photo, "caption": text,
                                 "parse_mode": "HTML"}, token)


def deliver(cap, image, token, chat):
    """عکس با کپشن؛ اگر عکس نبود یا تلگرام نپذیرفت، همان کپشن به‌صورت متن."""
    if image and send_photo(image, cap, token, chat):
        return True
    return send_text(cap, token, chat)


def save(seen):
    tmp = SEEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(seen)))
    tmp.replace(SEEN)


def load_feed(spec):
    """(label, rows) یا (label, None) اگر فید خراب بود."""
    name, url = parse_feed(spec)
    raw = b""
    try:
        raw = fetch(url)
        title, rows = parse(raw)
        return (name or title or urlsplit(url).netloc), rows
    except Exception as exc:  # یک فید خراب نباید بقیه را بخواباند
        return (name or urlsplit(url).netloc), f"ERROR {exc} | body: {raw[:90]!r}"


def newest_first(rows):
    """جدیدترین خبر اول؛ بی‌تاریخ‌ها آخر."""
    floor = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(rows, key=lambda r: when(r[2]) or floor, reverse=True)


def max_age():
    """MAX_AGE_DAYS از متغیر ریپو؛ خالی یا خراب → ۳ روز."""
    try:
        return float(os.environ.get("MAX_AGE_DAYS") or 3)
    except ValueError:
        return 3.0


def cutoff_for(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


def probe():
    urls = [u.strip() for u in os.environ.get("PROBE_URLS", "").split(",") if u.strip()]
    cutoff = cutoff_for(max_age())
    for spec in (urls or feed_specs()):
        label, rows = load_feed(spec)
        if isinstance(rows, str):
            print(f"{label}: {rows}")
        else:
            keep = [r for r in rows if fresh_enough(r[2], cutoff)]
            print(f"{label}: {len(rows)} آیتم، {len(keep)} تازه | {keep[0][0][:60] if keep else '-'}")


def main():
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()
    token, chat = os.environ["TG_TOKEN"], os.environ["TG_CHAT"]
    max_items = int(os.environ.get("MAX_ITEMS", "30"))
    cutoff = cutoff_for(max_age())

    for spec in feed_specs():
        label, rows = load_feed(spec)
        if isinstance(rows, str):
            print(f"skip feed {label}: {rows}")
            continue

        new = [r for r in newest_first(rows)
               if fresh_enough(r[2], cutoff)
               and hashlib.sha1((r[1] or r[0]).encode()).hexdigest() not in seen]
        print(f"{label}: {len(rows)} آیتم، {len(new)} تازه")
        for title, link, _, desc in new[:max_items]:
            url = real_link(link or "")
            image, page_text = page_meta(url)
            summary = gemini(summary_prompt(title, page_text or desc)) or clean_text(desc, 280)
            if not deliver(caption(title, summary, url), image, token, chat):
                print("stop feed after failed send:", label)
                break
            seen.add(hashlib.sha1((link or title).encode()).hexdigest())
            save(seen)  # حتی اگر اجرا وسط کار بمیرد، دوباره فرستاده نمی‌شود
            print(f"  sent: {clean_title(title)[:60]} | image={'yes' if image else 'no'}")
            time.sleep(GAP)


def test():
    rss = """<rss version="2.0"><channel><title>"توچال" - Bing</title>
             <item><title>خبر یک</title><link>https://a/1</link>
                   <pubDate>Thu, 03 Dec 2026 01:28:00 GMT</pubDate>
                   <description>&lt;b&gt;خلاصه&lt;/b&gt; خبر</description></item></channel></rss>""".encode()
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><title>Google Alert - دماوند</title>
              <entry><title>خبر دو</title><link href="https://b/2"/>
              <updated>2026-12-03T06:30:35Z</updated><summary>توضیح</summary></entry></feed>""".encode()
    assert parse(rss) == ("توچال", [("خبر یک", "https://a/1", "Thu, 03 Dec 2026 01:28:00 GMT", "<b>خلاصه</b> خبر")])
    assert parse(atom) == ("دماوند", [("خبر دو", "https://b/2", "2026-12-03T06:30:35Z", "توضیح")])
    assert when("Thu, 03 Dec 2026 01:28:00 GMT").year == 2026
    assert when("2026-12-03T06:30:35Z").hour == 6
    assert when("") is None and when("garbage") is None
    cutoff = cutoff_for(3)
    assert fresh_enough("", cutoff) is True            # بی‌تاریخ = نگه می‌داریم
    assert fresh_enough("Sun, 04 Sep 2022 06:58:00 GMT", cutoff) is False
    assert fresh_enough(datetime.now(timezone.utc).isoformat(), cutoff) is True
    rows = [("old", "u1", "Sun, 04 Sep 2022 06:58:00 GMT", ""),
            ("new", "u2", "Thu, 03 Dec 2026 01:28:00 GMT", ""),
            ("none", "u3", "", "")]
    assert [r[0] for r in newest_first(rows)][:2] == ["new", "old"]
    assert clean('Google Alert - قله دماوند') == "قله دماوند"
    assert clean('Google Alert - site:instagram.com "توچال"') == "توچال"
    assert clean_title("#اسکی #<b>توچال</b> #ski - Instagram") == "#اسکی #توچال #ski"
    assert clean_title("خبر · December 3, 2026 - Instagram") == "خبر"
    assert clean_title("\u2068بارش برف\u2069  ") == "بارش برف"
    assert len(clean_title("x" * 200)) == 111
    assert real_link("https://www.google.com/url?rct=j&url=https://www.instagram.com/reel/1/&usg=x") == "https://www.instagram.com/reel/1/"
    assert real_link("https://a/b") == "https://a/b"
    assert real_link("http://www.bing.com/news/apiclick.aspx?ref=x&url=https%3a%2f%2fwww.irib.ir%2fn%2f1&c=2") == "https://www.irib.ir/n/1"
    assert parse_feed("توچال|https://x/y") == ("توچال", "https://x/y")
    assert parse_feed("https://x/y") == (None, "https://x/y")

    markup = """<html><head>
        <meta name="description" content="توضیح صفحه &amp; بیشتر">
        <meta property="og:image" content="/img/a.jpg">
        <meta name="twitter:image" content="https://t/img.jpg"></head></html>"""
    image, desc = extract_meta(markup, "https://site.ir/news/1")
    assert image == "https://site.ir/img/a.jpg"
    assert desc == "توضیح صفحه & بیشتر"
    assert extract_meta('<meta property="og:image" content="//cdn.ir/x.png">', "https://s/")[0] == "https://cdn.ir/x.png"
    assert extract_meta("<html></html>") == ("", "")

    cap = caption("تیتر & خبر", "خلاصه‌ی کوتاه", "https://news.ir/a?x=1&y=2")
    assert cap.startswith("<b>تیتر &amp; خبر</b>\n\nخلاصه‌ی کوتاه\n\n")
    assert '<a href="https://news.ir/a?x=1&amp;y=2">منبع</a>' in cap
    assert cap.endswith(FOOTER) and "کوهنامه" in cap and "@koohnameh" in cap
    assert len(cap) <= CAPTION_MAX
    long_cap = caption("تیتر", "ی" * 2000, "https://news.ir/a")
    assert len(long_cap) <= CAPTION_MAX and long_cap.endswith(FOOTER)
    assert caption("تیتر", "", "https://news.ir/a").count("\n\n") == 1

    assert gemini_text({"candidates": [{"content": {"parts": [{"text": " خلاصه "}]}}]}) == "خلاصه"
    assert gemini_text({}) == "" and gemini_text({"candidates": []}) == ""
    assert "تیتر" in summary_prompt("عنوان", "متن") and clean_title("عنوان") in summary_prompt("عنوان", "متن")

    tmp = Path("_feeds_test.txt")
    tmp.write_text("# comment\n\nتوچال|https://x/1\nhttps://x/2\n", encoding="utf-8")
    assert feed_specs(tmp) == ["توچال|https://x/1", "https://x/2"]
    tmp.unlink()
    assert feed_specs(Path("_missing.txt")) == []
    print("PASS")


if __name__ == "__main__":
    if "--test" in sys.argv:
        test()
    elif "--probe" in sys.argv:
        probe()
    else:
        main()
