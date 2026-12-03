"""فیدهای خبری را می‌خواند و آیتم‌های جدید را در تلگرام می‌فرستد.

سکرت‌ها: FEEDS (با کاما جدا)، TG_TOKEN، TG_CHAT
هر دو فرمت RSS 2.0 (Bing) و Atom (Google Alerts) پشتیبانی می‌شود.
"""
import hashlib
import json
import os
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ATOM = "{http://www.w3.org/2005/Atom}"
SEEN = Path("seen.json")


def items(raw):
    """(title, link) از هر دو فرمت."""
    root = ET.fromstring(raw)
    if root.tag.endswith("rss"):
        for it in root.iter("item"):
            yield it.findtext("title") or "", it.findtext("link") or ""
    else:
        for e in root.iter(ATOM + "entry"):
            link = e.find(ATOM + "link")
            yield e.findtext(ATOM + "title") or "", (link.get("href") if link is not None else "")


def send(text):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{os.environ['TG_TOKEN']}/sendMessage",
        json.dumps({"chat_id": os.environ["TG_CHAT"], "text": text}).encode(),
        {"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=30)


def main():
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()
    for feed in [f.strip() for f in os.environ["FEEDS"].split(",") if f.strip()]:
        try:
            raw = urllib.request.urlopen(feed, timeout=30).read()
        except Exception as exc:  # یک فید خراب نباید بقیه را بخواباند
            print("skip", feed, exc)
            continue
        for title, link in items(raw):
            key = hashlib.sha1((link or title).encode()).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            send(f"{title}\n{link}")
    SEEN.write_text(json.dumps(sorted(seen)))  # ponytail: dedupe در ریپو؛ برای حجم بالا SQLite


if __name__ == "__main__":
    main()
