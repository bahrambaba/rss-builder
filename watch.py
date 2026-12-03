"""فیدهای خبری را می‌خواند و برای هر فید یک پیام خلاصه در تلگرام می‌فرستد.

سکرت‌ها: TG_TOKEN، TG_CHAT
فهرست فیدها: فایل feeds.txt (هر خط یک فید).
اختیاری: MAX_ITEMS (پیش‌فرض ۳۰ مورد در هر فید)

قالب هر خط: «آدرس» یا «نام|آدرس». خطوط شروع‌شده با # نادیده گرفته می‌شوند.
هر دو فرمت RSS 2.0 (Bing) و Atom (Google Alerts) پشتیبانی می‌شود.
"""
import hashlib
import html
import json
import os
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


def items(raw):
    """(title, link) از هر دو فرمت RSS 2.0 و Atom."""
    root = ET.fromstring(raw)
    if root.tag.endswith("rss"):
        for it in root.iter("item"):
            yield (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
    else:
        for e in root.iter(ATOM + "entry"):
            link = e.find(ATOM + "link")
            yield (e.findtext(ATOM + "title") or "").strip(), (link.get("href") if link is not None else "")


def feed_specs(path=Path("feeds.txt")):
    """فیدها از feeds.txt."""
    if not path.exists():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def parse_feed(spec):
    """«نام|آدرس» یا فقط آدرس → (نام, آدرس). نام پیش‌فرض از کوئری فید."""
    name, _, url = spec.partition("|")
    if url:
        return name.strip(), url.strip()
    q = parse_qs(urlsplit(spec).query).get("q", [""])[0]
    return (q or urlsplit(spec).netloc), spec.strip()


def line(title, link):
    t = html.escape(title or "(بدون عنوان)")
    return f'• <a href="{html.escape(link, quote=True)}">{t}</a>' if link else f"• {t}"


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


def main():
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()
    token, chat = os.environ["TG_TOKEN"], os.environ["TG_CHAT"]
    limit = int(os.environ.get("MAX_ITEMS", "30"))

    for spec in feed_specs():
        name, url = parse_feed(spec)
        raw = b""
        try:
            raw = fetch(url)
            rows = list(items(raw))
        except Exception as exc:  # یک فید خراب نباید بقیه را بخواباند
            print(f"skip feed {name}: {exc} | body: {raw[:90]!r}")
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

        print(f"{name}: {len(rows)} آیتم، {len(fresh)} جدید")
        if not fresh:
            continue

        header = f"🗞 <b>{html.escape(name)}</b> — {len(fresh)} مورد"
        if all([send(c, token, chat) for c in chunks(header, fresh)]):
            seen.update(keys)  # فقط بعد از ارسال موفق
            save(seen)
        else:
            print("not marking as seen:", name)

    save(seen)


def test():
    rss = """<rss version="2.0"><channel><item><title>خبر یک</title><link>https://a/1</link></item>
             </channel></rss>""".encode()
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>خبر دو</title>
              <link href="https://b/2"/></entry></feed>""".encode()
    assert list(items(rss)) == [("خبر یک", "https://a/1")]
    assert list(items(atom)) == [("خبر دو", "https://b/2")]
    assert parse_feed("توچال|https://x/y") == ("توچال", "https://x/y")
    assert parse_feed("https://b/search?q=%D8%AA&format=RSS")[0] == "ت"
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
    test() if "--test" in sys.argv else main()
