"""Ambil berita terbaru dari RSS (default: Google News Indonesia)."""
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = {"User-Agent": "Mozilla/5.0 (ThreadsAutoPost)"}


def feed_url(keyword):
    keyword = (keyword or "").strip()
    if keyword.startswith("http"):
        return keyword  # pengguna mengisi link RSS sendiri
    if keyword:
        return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": keyword + " when:1d", "hl": "id", "gl": "ID", "ceid": "ID:id"}
        )
    return "https://news.google.com/rss?hl=id&gl=ID&ceid=ID:id"


def fetch(keyword="", limit=20):
    req = urllib.request.Request(feed_url(keyword), headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        source = (it.findtext("source") or "").strip()
        if not title or not link:
            continue
        # Google News menulis "Judul - Nama Media" -> pisahkan
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        elif not source and " - " in title:
            title, source = title.rsplit(" - ", 1)
        items.append({"title": _clean(title), "link": link, "source": source})
        if len(items) >= limit:
            break
    return items


def _clean(s):
    return re.sub(r"\s+", " ", s).strip()


def make_post_text(item):
    """Teks posting: judul + sumber + link (Threads otomatis menampilkan preview link)."""
    tail = f"\n\nSumber: {item['source']}\n{item['link']}" if item["source"] else f"\n\n{item['link']}"
    room = 490 - len(tail) - 3 - 2  # batas Threads 500 karakter (sisakan ruang aman)
    title = item["title"] if len(item["title"]) <= room else item["title"][:room].rstrip() + "..."
    return f"📰 {title}{tail}"


def make_affiliate_text(link):
    return f"🛒 Rekomendasi hari ini: {link['nama']}\n👉 {link['url']}\n\n#affiliate"
