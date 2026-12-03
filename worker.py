"""Pekerja otomatis: cek jadwal tiap akun, ambil berita, posting, lalu taruh link affiliate di komentar."""
import random
import threading
import time
from datetime import datetime, timedelta, timezone

import config
import db
import news
import threads_api

WIB = timezone(timedelta(hours=config.TZ_OFFSET_HOURS))
_busy = set()
_busy_lock = threading.Lock()
notify = lambda text: None  # diisi oleh telegram_bot saat start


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
        if db.count_posts_today(acc_id) >= config.MAX_POST_PER_HARI:
            return f"Batas {config.MAX_POST_PER_HARI} posting/hari untuk {acc['nama']} sudah tercapai."

        # 1) ambil berita baru yang belum pernah diposting akun mana pun (3 hari terakhir)
        sudah = db.posted_urls_since(3 * 86400)
        items = [i for i in news.fetch(acc["keyword"]) if i["link"] not in sudah]
        if not items:
            return f"[{acc['nama']}] Tidak ada berita baru."
        item = items[0]

        # 2) posting berita
        try:
            post_id = threads_api.publish_text(acc["token"], news.make_post_text(item))
        except threads_api.ThreadsError as e:
            db.add_post(acc_id, item["link"], item["title"], "", "", "gagal", str(e))
            return f"❌ [{acc['nama']}] Gagal posting: {e}"

        # 3) link affiliate di kolom komentar
        reply_id, info = "", ""
        link = db.pick_link(acc_id) if acc["reply_affiliate"] else None
        if link:
            time.sleep(random.randint(20, 60))  # jeda wajar sebelum komentar
            try:
                reply_id = threads_api.publish_text(acc["token"], news.make_affiliate_text(link), reply_to_id=post_id)
                db.mark_link_used(link["id"])
                info = f"\n🛒 Komentar affiliate: {link['nama']}"
            except threads_api.ThreadsError as e:
                info = f"\n⚠️ Komentar affiliate gagal: {e}"

        db.add_post(acc_id, item["link"], item["title"], post_id, reply_id, "ok")
        return f"✅ [{acc['nama']}] Terposting: {item['title']}{info}"
    except Exception as e:  # jaga supaya pekerja tidak mati
        return f"❌ Error akun {acc_id}: {e}"
    finally:
        with _busy_lock:
            _busy.discard(acc_id)


def _refresh_tokens():
    """Perpanjang token tiap 7 hari (token Threads berlaku 60 hari)."""
    week_ago = int(time.time()) - 7 * 86400
    for acc in db.list_accounts(with_token=True):
        if acc["token_updated_at"] < week_ago:
            try:
                new = threads_api.refresh_token(acc["token"])
                db.update_account(acc["id"], token=new, token_updated_at=int(time.time()))
            except threads_api.ThreadsError as e:
                notify(f"⚠️ Token {acc['nama']} gagal diperpanjang: {e}\nGanti token lewat dashboard.")
                db.update_account(acc["id"], token_updated_at=int(time.time()) - 6 * 86400)  # coba lagi besok


def loop():
    last_refresh = 0
    while True:
        try:
            if time.time() - last_refresh > 3600:
                _refresh_tokens()
                last_refresh = time.time()
            if not db.is_paused():
                now = int(time.time())
                for acc in db.list_accounts():
                    if acc["aktif"] and acc["next_post_at"] <= now and _in_active_hours(acc):
                        msg = run_account(acc["id"])
                        print(msg, flush=True)
                        if msg.startswith(("✅", "❌")):
                            notify(msg)
                        time.sleep(random.randint(30, 90))  # jangan posting semua akun bersamaan
        except Exception as e:
            print("Worker error:", e, flush=True)
        time.sleep(30)


def start():
    threading.Thread(target=loop, daemon=True, name="worker").start()


def post_now_async(acc_id):
    def job():
        notify(run_account(acc_id, manual=True))

    threading.Thread(target=job, daemon=True).start()
