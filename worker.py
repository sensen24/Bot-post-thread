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

        # 1) ambil berita baru yang belum pernah diposting akun mana pun (3 hari terakhir)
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
        item, dilewati = None, 0
        for cand in items[:6]:
            if ai.aman(cand):
                item = cand
                break
            db.add_post(acc_id, cand["link"], cand["title"], "", "", "skip", "dilewati penyaring")
            dilewati += 1
        if not item:
            if not manual:
                _retry_soon(acc)
            msg = f"[{acc['nama']}] Tidak ada berita baru yang aman" + (f" ({dilewati} dilewati)" if dilewati else "") + ", coba lagi 5 menit."
            db.log_error(f"Posting {acc['nama']}", msg)
            return msg

        # 2) ✍️ Penulis Caption (AI) lalu posting
        cap = ai.caption(item, acc["keyword"])
        try:
            post_id = threads_api.publish_text(acc["token"], news.make_post_text(item, cap), link=item["link"])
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
