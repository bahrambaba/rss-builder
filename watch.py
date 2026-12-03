"""فیدهای خبری را می‌خواند و برای هر خبر یک پیام در تلگرام می‌فرستد.

سکرت‌ها: TG_TOKEN، TG_CHAT
فهرست فیدها: فایل feeds.txt (هر خط یک فید).
اختیاری: MAX_ITEMS (پیش‌فرض ۳۰ مورد در هر فید)، MAX_AGE_DAYS (پیش‌فرض ۷ روز؛ قدیمی‌ترها فرستاده نمی‌شوند)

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
from urllib.parse import parse_qs, urlsplit

if hasattr(sys.stdout, "reconfigure"):  # کنسول ویندوز cp1252 است و چاپ فارسی را می‌شکند
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ATOM = "{http://www.w3.org/2005/Atom}"
SEEN = Path("seen.json")
GAP = 1.2  # تلگرام حدود یک پیام در ثانیه برای هر چت قبول می‌کند


def fetch(url, attempts=3):
    """فید را می‌گیرد؛ روی 429/503 و صفحه بلاک HTML صبر و تلاش دوباره می‌کند."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    for i in range(attempts):
        last = i == attempts - 1
        try:
            body = urllib.request.urlopen(req, timeout=30).read()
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
    """(عنوان فید, [(title, link, date), ...]) برای RSS 2.0 و Atom."""
    root = ET.fromstring(raw)
    if root.tag.endswith("rss"):
        ch = root.find("channel")
        title = (ch.findtext("title") if ch is not None else "") or ""
        rows = [((it.findtext("title") or "").strip(),
                 (it.findtext("link") or "").strip(),
                 (it.findtext("pubDate") or "").strip())
                for it in root.iter("item")]
    else:
        t = root.find(ATOM + "title")
        title = (t.text if t is not None else "") or ""
        rows = []
        for e in root.iter(ATOM + "entry"):
            link = e.find(ATOM + "link")
            rows.append(((e.findtext(ATOM + "title") or "").strip(),
                         link.get("href") if link is not None else "",
                         (e.findtext(ATOM + "published") or e.findtext(ATOM + "updated") or "").strip()))
    return clean(title), rows


TAG = re.compile(r"<[^>]+>")
CTRL = re.compile(r"[\u200b-\u200f\u2066-\u2069]")
DATE = re.compile(r"\s+·\s+\w+ \d{1,2}, \d{4}")


def clean(name):
    """«Google Alert - site:instagram.com "توچال"» → «توچال»."""
    name = re.sub(r"\s*-\s*Bing.*$", "", name.replace("Google Alert - ", ""))
    name = re.sub(r"site:\S+", "", name)
    return name.strip().strip('"').strip()


def clean_title(title):
    """تگ HTML، کاراکترهای کنترلی، تاریخ و «- Instagram» را از تیتر پاک می‌کند."""
    t = html.unescape(title or "")
    t = CTRL.sub("", TAG.sub("", t))
    t = DATE.sub("", t)
    t = re.sub(r"\s+-\s+(Instagram|Facebook)$", "", t)
    t = re.sub(r"\s+", " ", t).strip() or "(بدون عنوان)"
    return t[:110] + "…" if len(t) > 110 else t


def real_link(url):
    """ریدایرکت google.com/url و bing.com/apiclick را به آدرس مستقیم تبدیل می‌کند."""
    if "google.com/url?" in url or "bing.com/news/apiclick" in url:
        return parse_qs(urlsplit(url).query).get("url", [url])[0] or url
    return url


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


def message(title, link):
    """یک خبر: تیتر و لینک؛ پیش‌نمایش تلگرام از لینک ساخته می‌شود."""
    t = html.escape(clean_title(title))
    href = real_link(link or "")
    return f"<b>{t}</b>\n{html.escape(href, quote=True)}" if href else t


def send(text, token, chat):
    """True اگر تلگرام قبول کرد. روی 429 و خطای شبکه دوباره تلاش می‌کند."""
    body = json.dumps({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
    api = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
    for attempt in range(4):
        req = urllib.request.Request(f"{api}/bot{token}/sendMessage",
                                     body, {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=30)
            return True
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == 3:
                print("send failed:", exc)
                return False
            time.sleep(int(exc.headers.get("Retry-After") or 5))
        except Exception as exc:
            if attempt == 3:
                print("send failed:", exc)
                return False
            time.sleep(5 * (attempt + 1))
    return False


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
    """MAX_AGE_DAYS از متغیر ریپو؛ خالی یا خراب → ۷ روز."""
    try:
        return float(os.environ.get("MAX_AGE_DAYS") or 7)
    except ValueError:
        return 7.0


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
        for title, link, _ in new[:max_items]:
            if not send(message(title, link), token, chat):
                print("stop feed after failed send:", label)
                break
            seen.add(hashlib.sha1((link or title).encode()).hexdigest())
            save(seen)  # حتی اگر اجرا وسط کار بمیرد، دوباره فرستاده نمی‌شود
            time.sleep(GAP)


def test():
    rss = """<rss version="2.0"><channel><title>"توچال" - Bing</title>
             <item><title>خبر یک</title><link>https://a/1</link>
                   <pubDate>Thu, 03 Dec 2026 01:28:00 GMT</pubDate></item></channel></rss>""".encode()
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><title>Google Alert - دماوند</title>
              <entry><title>خبر دو</title><link href="https://b/2"/>
              <updated>2026-12-03T06:30:35Z</updated></entry></feed>""".encode()
    assert parse(rss) == ("توچال", [("خبر یک", "https://a/1", "Thu, 03 Dec 2026 01:28:00 GMT")])
    assert parse(atom) == ("دماوند", [("خبر دو", "https://b/2", "2026-12-03T06:30:35Z")])
    assert when("Thu, 03 Dec 2026 01:28:00 GMT").year == 2026
    assert when("2026-12-03T06:30:35Z").hour == 6
    assert when("") is None and when("garbage") is None
    cutoff = cutoff_for(3)
    assert fresh_enough("", cutoff) is True            # بی‌تاریخ = نگه می‌داریم
    assert fresh_enough("Sun, 04 Sep 2022 06:58:00 GMT", cutoff) is False
    assert fresh_enough(datetime.now(timezone.utc).isoformat(), cutoff) is True
    rows = [("old", "u1", "Sun, 04 Sep 2022 06:58:00 GMT"),
            ("new", "u2", "Thu, 03 Dec 2026 01:28:00 GMT"),
            ("none", "u3", "")]
    assert [r[0] for r in newest_first(rows)][:2] == ["new", "old"]
    assert clean('Google Alert - قله دماوند') == "قله دماوند"
    assert clean('Google Alert - site:instagram.com "توچال"') == "توچال"
    assert clean_title("#اسکی #<b>توچال</b> #ski - Instagram") == "#اسکی #توچال #ski"
    assert clean_title("خبر · December 3, 2026 - Instagram") == "خبر"
    assert clean_title("\u2068بارش برف\u2069  ") == "بارش برف"
    assert clean_title("x" * 200).endswith("…") and len(clean_title("x" * 200)) == 111
    assert real_link("https://www.google.com/url?rct=j&url=https://www.instagram.com/reel/1/&usg=x") == "https://www.instagram.com/reel/1/"
    assert real_link("https://a/b") == "https://a/b"
    assert real_link("http://www.bing.com/news/apiclick.aspx?ref=x&url=https%3a%2f%2fwww.irib.ir%2fn%2f1&c=2") == "https://www.irib.ir/n/1"
    assert parse_feed("توچال|https://x/y") == ("توچال", "https://x/y")
    assert parse_feed("https://x/y") == (None, "https://x/y")
    assert message("a & b", "https://l?x=1&y=2") == '<b>a &amp; b</b>\nhttps://l?x=1&amp;y=2'
    assert message("", "") == "(بدون عنوان)"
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
