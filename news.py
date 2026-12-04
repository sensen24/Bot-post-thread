"""Ambil berita terbaru dari RSS (default: Google News Indonesia)."""
import re
import urllib.parse
import urllib.request
import time
import xml.etree.ElementTree as ET

UA = {"User-Agent": "Mozilla/5.0 (ThreadsAutoPost)"}


def feed_url(keyword, wide=False):
    keyword = (keyword or "").strip()
    if keyword.startswith("http"):
        return keyword  # pengguna mengisi link RSS sendiri
    if keyword:
        # wide=True: tanpa batas "1 hari terakhir" (dipakai kalau berita topik ini sudah habis)
        return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": keyword + ("" if wide else " when:1d"), "hl": "id", "gl": "ID", "ceid": "ID:id"}
        )
    return "https://news.google.com/rss?hl=id&gl=ID&ceid=ID:id"


def fetch(keyword="", limit=20, wide=False):
    req = urllib.request.Request(feed_url(keyword, wide), headers=UA)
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


_cache = {}  # keyword -> (waktu, daftar berita)


def fetch_cached(keyword="", force=False, ttl=600, wide=False):
    """Ambil berita dari cache (maks 10 menit) supaya tidak bolak-balik ke server berita."""
    key = (keyword, wide)
    hit = _cache.get(key)
    if hit and not force and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        items = fetch(keyword, wide=wide)
    except Exception:
        if hit:
            return hit[1]  # server berita error -> pakai daftar lama dulu
        raise
    _cache[key] = (time.time(), items)
    return items


def _clean(s):
    return re.sub(r"\s+", " ", s).strip()


def make_post_text(item, caption=None):
    """Teks posting: caption AI (atau judul) + sumber. Link berita dikirim terpisah sebagai kartu preview."""
    tail = f"\n\nSumber: {item['source']}" if item["source"] else ""
    room = 490 - len(tail) - 3  # batas Threads 500 karakter (sisakan ruang aman)
    head = caption or f"📰 {item['title']}"
    head = head if len(head) <= room else head[:room].rstrip() + "..."
    return f"{head}{tail}"


def make_affiliate_text(link):
    return f"🛒 Rekomendasi hari ini: {link['nama']}\n👉 {link['url']}\n\n#affiliate"
