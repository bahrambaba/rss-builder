"""فیدهای خبری را می‌خواند و برای هر فید یک پیام خلاصه در تلگرام می‌فرستد.

سکرت‌ها: TG_TOKEN، TG_CHAT
فهرست فیدها: فایل feeds.txt (هر خط یک فید).
اختیاری: MAX_ITEMS (پیش‌فرض ۳۰ مورد در هر فید)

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
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if hasattr(sys.stdout, "reconfigure"):  # کنسول ویندوز cp1252 است و چاپ فارسی را می‌شکند
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ATOM = "{http://www.w3.org/2005/Atom}"
SEEN = Path("seen.json")
LIMIT = 3800  # زیر سقف ۴۰۹۶ کاراکتر تلگرام


def fetch(url, attempts=3):
    """فید را می‌گیرد؛ روی 429/503 صبر می‌کند. UA مرورگر لازم است وگرنه Bing صفحه بلاک می‌دهد."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    for i in range(attempts):
        try:
            return urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and i < attempts - 1:
                time.sleep(5 * (i + 1))
                continue
            raise
    raise RuntimeError("unreachable")


def parse(raw):
    """(عنوان فید, [(title, link), ...]) برای RSS 2.0 و Atom."""
    root = ET.fromstring(raw)
    if root.tag.endswith("rss"):
        ch = root.find("channel")
        title = (ch.findtext("title") if ch is not None else "") or ""
        rows = [((it.findtext("title") or "").strip(), (it.findtext("link") or "").strip())
                for it in root.iter("item")]
    else:
        t = root.find(ATOM + "title")
        title = (t.text if t is not None else "") or ""
        rows = []
        for e in root.iter(ATOM + "entry"):
            link = e.find(ATOM + "link")
            rows.append(((e.findtext(ATOM + "title") or "").strip(),
                         link.get("href") if link is not None else ""))
    return clean(title), rows


TAG = re.compile(r"<[^>]+>")
CTRL = re.compile(r"[\u200b-\u200f\u2066-\u2069]")
DATE = re.compile(r"\s+·\s+\w+ \d{1,2}, \d{4}")


def clean(name):
    """«Google Alert - site:instagram.com "توچال"» → «توچال»."""
    name = name.replace("Google Alert - ", "").removesuffix(" - Bing")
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


def line(title, link):
    t = html.escape(clean_title(title))
    href = real_link(link or "")
    return f'• <a href="{html.escape(href, quote=True)}">{t}</a>' if href else f"• {t}"


def chunks(header, lines, limit=LIMIT):
    """پیام را به تکه‌های مجاز تلگرام می‌شکند."""
    out, cur = [], header
    for ln in lines:
        if len(cur) + len(ln) + 1 > limit:
            out.append(cur)
            cur = header + " (ادامه)"
        cur += "\n" + ln
    if cur != header:
        out.append(cur)
    return out


def send(text, token, chat):
    """True اگر تلگرام قبول کرد. روی 429 صبر می‌کند، روی خطا کرش نمی‌کند."""
    body = json.dumps({"chat_id": chat, "text": text, "parse_mode": "HTML",
                       "disable_web_page_preview": True}).encode()
    api = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
    for attempt in range(4):
        req = urllib.request.Request(f"{api}/bot{token}/sendMessage",
                                     body, {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=30)
            return True
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < 3:
                time.sleep(int(exc.headers.get("Retry-After") or 5))
                continue
            print("send failed:", exc)
            return False
        except Exception as exc:
            print("send failed:", exc)
            return False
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


def probe():
    urls = [u.strip() for u in os.environ.get("PROBE_URLS", "").split(",") if u.strip()]
    for spec in (urls or feed_specs()):
        label, rows = load_feed(spec)
        if isinstance(rows, str):
            print(f"{label}: {rows}")
        else:
            print(f"{label}: {len(rows)} آیتم | {rows[0][0][:70] if rows else '-'}")


def main():
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()
    token, chat = os.environ["TG_TOKEN"], os.environ["TG_CHAT"]
    limit = int(os.environ.get("MAX_ITEMS", "30"))

    for spec in feed_specs():
        label, rows = load_feed(spec)
        if isinstance(rows, str):
            print(f"skip feed {label}: {rows}")
            continue

        fresh, keys = [], []
        for title, link in rows:
            key = hashlib.sha1((link or title).encode()).hexdigest()
            if key in seen:
                continue
            fresh.append(line(title, link))
            keys.append(key)
            if len(fresh) >= limit:
                break

        print(f"{label}: {len(rows)} آیتم، {len(fresh)} جدید")
        if not fresh:
            continue

        header = f"🗞 <b>{html.escape(label)}</b> — {len(fresh)} مورد"
        if all([send(c, token, chat) for c in chunks(header, fresh)]):
            seen.update(keys)  # فقط بعد از ارسال موفق
            save(seen)
        else:
            print("not marking as seen:", label)

    save(seen)


def test():
    rss = """<rss version="2.0"><channel><title>"توچال" - Bing</title>
             <item><title>خبر یک</title><link>https://a/1</link></item></channel></rss>""".encode()
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><title>Google Alert - دماوند</title>
              <entry><title>خبر دو</title><link href="https://b/2"/></entry></feed>""".encode()
    assert parse(rss) == ("توچال", [("خبر یک", "https://a/1")])
    assert parse(atom) == ("دماوند", [("خبر دو", "https://b/2")])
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
    assert line("a & b", "https://l") == '• <a href="https://l">a &amp; b</a>'
    assert line("", "") == "• (بدون عنوان)"
    body = chunks("H", ["x" * 100] * 3, limit=150)
    assert len(body) == 3 and all(len(c) <= 150 for c in body)
    assert chunks("H", []) == []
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
