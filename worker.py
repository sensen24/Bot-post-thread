"""Logika posting 1 akun: ambil berita, posting, lalu taruh link affiliate di komentar.
Penjadwalan dijalankan oleh pekerja di workers.py."""
import random
import threading
import time
from datetime import datetime, timedelta, timezone

import ai
import config
import settings
import db
import news
import threads_api

WIB = timezone(timedelta(hours=config.TZ_OFFSET_HOURS))
_busy = set()
_busy_lock = threading.Lock()
notify = lambda text: None  # diisi oleh telegram_bot saat start
send_report = lambda text: None  # kirim laporan.txt ke Telegram (diisi telegram_bot)


def _in_active_hours(acc):
    jam = datetime.now(WIB).hour
    mulai, selesai = acc["jam_mulai"], acc["jam_selesai"]
    if mulai == selesai:
        return True  # 24 jam
    if mulai < selesai:
        return mulai <= jam < selesai
    return jam >= mulai or jam < selesai  # contoh: 20 sampai 2 pagi


def _schedule_next(acc):
    base = max(10, int(acc["interval_menit"])) * 60
    jitter = random.randint(-base // 10, base // 10)  # acak ±10% biar tidak kaku seperti robot
    db.update_account(acc["id"], next_post_at=int(time.time()) + base + jitter)


def _retry_soon(acc, menit=5):
    """Kalau gagal / tidak ada berita, coba lagi sebentar lagi (bukan menunggu 1 jadwal penuh)."""
    nxt = int(time.time()) + menit * 60
    db.update_account(acc["id"], next_post_at=min(acc_next(acc["id"]), nxt))


def acc_next(acc_id):
    a = db.get_account(acc_id)
    return (a or {}).get("next_post_at") or 0


TAG_CERITA = {"romansa": "ceritacinta", "hobi": "hobi", "horor": "ceritahoror", "lucu": "ceritalucu",
              "inspirasi": "inspirasi", "misteri": "misteri"}


def _bersih_tag(t):
    return "".join(ch for ch in (t or "") if ch.isalnum())[:30].lower()


def tag_cerita(tema):
    return TAG_CERITA.get(tema, "cerita")


def tag_berita(keyword):
    kw = (keyword or "").strip()
    if not kw or kw.startswith("http"):
        return "beritaterkini"
    return _bersih_tag(kw.split(",")[0]) or "beritaterkini"


def tambah_tag(teks, tag):
    """# Topik Threads: 1 tagar di akhir posting (Threads menjadikannya topik, hanya 1 per posting)."""
    tag = _bersih_tag(tag)
    if not tag or "#" in teks:
        return teks[:500]
    akhir = f"\n\n#{tag}"
    if len(teks) + len(akhir) > 500:
        teks = teks[:500 - len(akhir) - 3].rstrip() + "..."
    return teks + akhir


def _pilih_berita(acc, manual):
    """Ambil 1 berita baru yang aman. Return (item, None) atau (None, pesan)."""
    sudah = db.posted_urls_since(3 * 86400)
    sudah_judul = db.posted_titles_since(3 * 86400)
    baru = lambda lst: [i for i in lst if i["link"] not in sudah and i["title"].lower() not in sudah_judul]
    items = baru(news.fetch_cached(acc["keyword"]))
    if len(items) < 3 and acc["keyword"]:
        # topik habis -> cari lebih luas (topik tanpa batas 1 hari, lalu berita umum Indonesia)
        items += baru(news.fetch_cached(acc["keyword"], wide=True))
        if len(items) < 3:
            items += baru(news.fetch_cached(""))
    # 🛡️ Penyaring Berita (AI): lewati berita duka / sensitif
    dilewati = 0
    for cand in items[:6]:
        if ai.aman(cand):
            return cand, None
        db.add_post(acc["id"], cand["link"], cand["title"], "", "", "skip", "dilewati penyaring")
        dilewati += 1
    if not manual:
        _retry_soon(acc)
    msg = f"[{acc['nama']}] Tidak ada berita baru yang aman" + (f" ({dilewati} dilewati)" if dilewati else "") + ", coba lagi 5 menit."
    db.log_error(f"Posting {acc['nama']}", msg)
    return None, msg


def run_account(acc_id, manual=False):
    """Posting 1 berita untuk 1 akun. Return pesan hasil."""
    with _busy_lock:
        if acc_id in _busy:
            return "Akun ini sedang memposting, tunggu sebentar."
        _busy.add(acc_id)
    try:
        acc = db.get_account(acc_id)
        if not acc:
            return "Akun tidak ditemukan."
        if not manual:
            _schedule_next(acc)
        batas = settings.get("max_post_per_hari")
        if db.count_posts_today(acc_id) >= batas:
            return f"Batas {batas} posting/hari untuk {acc['nama']} sudah tercapai."

        # 0) tentukan jenis konten: berita / cerita / campur (selang-seling)
        konten = (acc.get("konten") or "berita").lower()
        jenis = konten if konten in ("berita", "cerita") else \
            ("berita" if db.last_post_kind(acc_id) == "cerita" else "cerita")

        item, cap, teks_post, link_kartu = None, None, None, None
        if jenis == "cerita":
            # 📖 Penulis Cerita (AI)
            teks, tema = ai.cerita(acc.get("tema_cerita") or "", db.recent_cerita(acc_id))
            if teks:
                item = {"title": teks.split("\n")[0][:120], "link": f"cerita:{acc_id}:{int(time.time())}", "source": ""}
                teks_post = tambah_tag(teks, tag_cerita(tema))
            elif konten == "cerita":
                if not manual:
                    _retry_soon(acc)
                msg = f"[{acc['nama']}] AI gagal menulis cerita (cek API key Gemini/Groq), coba lagi 5 menit."
                db.log_error(f"Posting {acc['nama']}", msg)
                return msg
            # mode campur & AI gagal -> lanjut posting berita saja

        if not item:
            item, msg = _pilih_berita(acc, manual)
            if not item:
                return msg
            # ✍️ Penulis Caption (AI)
            cap = ai.caption(item, acc["keyword"])
            teks_post = tambah_tag(news.make_post_text(item, cap), tag_berita(acc["keyword"]))
            link_kartu = item["link"]

        # 2) posting ke Threads
        try:
            post_id = threads_api.publish_text(acc["token"], teks_post, link=link_kartu)
        except threads_api.ThreadsError as e:
            db.add_post(acc_id, item["link"], item["title"], "", "", "gagal", str(e))
            db.log_error(f"Threads {acc['nama']}", e)
            if not manual:
                _retry_soon(acc, 10)
            return f"❌ [{acc['nama']}] Gagal posting: {e}"

        # 3) 🎯 Pencocok Produk + 💬 Penulis Komentar (AI) di kolom komentar
        reply_id, info = "", ""
        link = None
        if acc["reply_affiliate"]:
            links = db.links_for(acc_id)
            link = ai.pilih_link(item, links) or db.pick_link(acc_id)
        if link:
            time.sleep(random.randint(20, 60))  # jeda wajar sebelum komentar
            try:
                reply_id = threads_api.publish_text(acc["token"], ai.komentar(item, link), reply_to_id=post_id)
                db.mark_link_used(link["id"])
                info = f"\n🛒 Komentar affiliate: {link['nama']}"
            except threads_api.ThreadsError as e:
                info = f"\n⚠️ Komentar affiliate gagal (akan dicoba lagi): {e}"
        if cap:
            info += "\n✍️ Caption ditulis AI"
        if jenis == "cerita" and item["link"].startswith("cerita:"):
            info += "\n📖 Cerita ditulis AI"

        db.add_post(acc_id, item["link"], item["title"], post_id, reply_id, "ok")
        return f"✅ [{acc['nama']}] Terposting: {item['title']}{info}"
    except Exception as e:  # jaga supaya pekerja tidak mati
        db.log_error(f"posting akun {acc_id}", e)
        return f"❌ Error akun {acc_id}: {e}"
    finally:
        with _busy_lock:
            _busy.discard(acc_id)


def notify_cat(cat, text):
    """Kirim notifikasi hanya kalau kategori ini dinyalakan di web panel (⚙️ Atur → Notifikasi)."""
    if settings.get("notif_" + cat):
        notify(text)


def post_now_async(acc_id):
    def job():
        notify(run_account(acc_id, manual=True))

    threading.Thread(target=job, daemon=True).start()
