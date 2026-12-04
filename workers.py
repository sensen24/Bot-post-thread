"""Penjadwal bot.

⚙️ MESIN OTOMATIS (konten, jalan sendiri):
   posting berita + komentar susulan · ikut tren viral · produk laris Shopee · laporan harian + cadangan + bersih-bersih

🐞 10 PEKERJA PEMANTAU BUG (khusus mencari & memperbaiki masalah):
   1 Penjaga Token · 2 Satpam Posting · 3 Pemeriksa AI · 4 Pemeriksa Sumber Berita · 5 Pemeriksa Telegram
   6 Pemeriksa Website · 7 Pemeriksa Link Affiliate · 8 Penjaga Data · 9 Pemeriksa Jadwal · 10 Pencatat Error

Pekerja hanya mengirim notifikasi kalau menemukan masalah (masalah yang sama diingatkan ulang paling cepat 6 jam).
"""
import glob
import hashlib
import json
import os
import random
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import ai
import config
import db
import news
import settings
import shopee
import threads_api
import worker

JOBS = {}  # key -> info
_running = set()
_lock = threading.Lock()


def job(key, emoji, nama, tugas, kind, every=None, at_hour=None):
    """kind = 'mesin' (konten otomatis) atau 'pekerja' (pemantau bug)."""
    def deco(fn):
        JOBS[key] = {"key": key, "emoji": emoji, "nama": nama, "tugas": tugas, "kind": kind,
                     "every": every, "at_hour": at_hour, "fn": fn}
        return fn
    return deco


# ---------- status ----------
def get_state(key):
    try:
        return json.loads(db.get_setting("w_" + key, "{}"))
    except ValueError:
        return {}


def _save_state(key, ok, msg):
    db.set_setting("w_" + key, json.dumps({"last": int(time.time()), "ok": ok, "msg": msg[:300]}))


def status_list(kind=None):
    out = []
    for k, j in JOBS.items():
        if kind and j["kind"] != kind:
            continue
        st = get_state(k)
        out.append({"key": k, "emoji": j["emoji"], "nama": j["nama"], "tugas": j["tugas"], "kind": j["kind"],
                    "ai": False, "jadwal": _jadwal_text(j), "last": st.get("last", 0), "ok": st.get("ok"),
                    "msg": st.get("msg", "Belum pernah jalan"), "running": k in _running})
    return out


def _hour(j):
    return j["at_hour"]() if callable(j["at_hour"]) else j["at_hour"]


def _jadwal_text(j):
    if j["at_hour"] is not None:
        return f"tiap hari jam {_hour(j):02d}.00"
    s = j["every"]
    return f"tiap {s // 3600} jam" if s >= 3600 else (f"tiap {s // 60} menit" if s >= 60 else f"tiap {s} detik")


_boot = set()  # pekerja pemantau dijalankan ulang sekali setiap server baru nyala (hasil lama tidak menempel)


def _due(j):
    if j["kind"] == "pekerja" and j["key"] not in _boot:
        _boot.add(j["key"])
        return True
    last = get_state(j["key"]).get("last", 0)
    if j["at_hour"] is not None:
        now = datetime.now(worker.WIB)
        last_day = datetime.fromtimestamp(last, worker.WIB).date() if last else None
        return now.hour >= _hour(j) and last_day != now.date()
    return time.time() - last >= j["every"]


class Masalah(Exception):
    """Dilempar pekerja kalau menemukan bug/masalah (status jadi 🔴)."""


def run(key, manual=False):
    j = JOBS.get(key)
    if not j:
        return False
    with _lock:
        if key in _running:
            return False
        _running.add(key)

    def go():
        try:
            msg = j["fn"]() or "Selesai"
            _save_state(key, True, msg)
            if manual:
                worker.notify(f"{j['emoji']} {j['nama']}: {msg}")
        except Masalah as e:
            _save_state(key, False, str(e))
            alarm(key, f"🐞 {j['emoji']} {j['nama']} menemukan masalah:\n{e}", force=manual)
        except Exception as e:
            db.log_error(j["nama"], e)
            _save_state(key, False, f"Error: {e}")
            alarm(key, f"⚠️ {j['emoji']} {j['nama']} error: {e}", force=manual)
        finally:
            with _lock:
                _running.discard(key)

    threading.Thread(target=go, daemon=True, name="w-" + key).start()
    return True


def alarm(key, text, force=False, every=6 * 3600):
    """Kirim notifikasi masalah, tapi jangan spam: masalah yang sama paling cepat diulang tiap 6 jam."""
    h = hashlib.md5(text.encode()).hexdigest()[:10]
    last = db.get_setting("alarm_" + key, "")
    old_h, _, old_t = last.partition(":")
    if force or old_h != h or time.time() - float(old_t or 0) > every:
        db.set_setting("alarm_" + key, f"{h}:{time.time()}")
        if force:
            worker.notify(text)
        else:
            worker.notify_cat("bug", text)


def loop():
    time.sleep(5)
    while True:
        db.set_setting("heartbeat", int(time.time()))
        for j in JOBS.values():
            try:
                if _due(j):
                    run(j["key"])
            except Exception as e:
                db.log_error("penjadwal", e)
        time.sleep(20)


def start():
    threading.Thread(target=loop, daemon=True, name="workers").start()


def _fmt(ts):
    return datetime.fromtimestamp(ts, worker.WIB).strftime("%d/%m %H:%M") if ts else "-"


# =====================================================================
#   ⚙️ MESIN OTOMATIS (konten)
# =====================================================================

@job("pemosting", "🚀", "Posting Berita", "Posting berita (pakai AI) + mengulang komentar affiliate yang gagal", "mesin", every=30)
def m_pemosting():
    if db.is_paused():
        return "Dijeda"
    susulan = _komentar_susulan()
    now, n = int(time.time()), 0
    for acc in db.list_accounts():
        if acc["aktif"] and acc["next_post_at"] <= now and worker._in_active_hours(acc):
            msg = worker.run_account(acc["id"])
            print(msg, flush=True)
            if msg.startswith("✅"):
                worker.notify_cat("sukses", msg)
            elif msg.startswith("❌"):
                worker.notify_cat("gagal", msg)
            n += 1
            time.sleep(random.randint(30, 90))
    teks = f"{n} akun diproses" if n else "Menunggu jadwal posting"
    return teks + (f", {susulan} komentar susulan" if susulan else "")


def _komentar_susulan():
    now = int(time.time())
    rows = db.q("""SELECT * FROM posts WHERE status='ok' AND (reply_id='' OR reply_id IS NULL)
                   AND post_id != '' AND created_at BETWEEN ? AND ?""", (now - 3 * 3600, now - 120))
    ok = 0
    for p in rows:
        acc = db.get_account(p["account_id"])
        link = db.pick_link(p["account_id"]) if acc and acc["reply_affiliate"] else None
        if not link:
            continue
        try:
            rid = threads_api.publish_text(acc["token"], ai.komentar({"title": p["judul"]}, link), reply_to_id=p["post_id"])
            db.mark_link_used(link["id"])
            db.run("UPDATE posts SET reply_id=? WHERE id=?", (rid, p["id"]))
            ok += 1
        except threads_api.ThreadsError:
            db.run("UPDATE posts SET reply_id='gagal' WHERE id=?", (p["id"],))
    return ok


@job("tren", "🔥", "Ikut Tren Viral", "Mencari posting Threads yang sedang ramai lalu mengutipnya dengan komentar AI", "mesin", every=15 * 60)
def m_tren():
    if db.is_paused():
        return "Dijeda"
    hasil, catatan = [], []
    now = time.time()
    for acc in db.list_accounts(with_token=True):
        if not (acc["aktif"] and acc.get("ikut_tren", 1) and worker._in_active_hours(acc)):
            continue
        if (db.count_tren_today(acc["id"]) >= settings.get("tren_per_hari")
                or now - db.last_tren_at(acc["id"]) < settings.get("tren_jeda_menit") * 60
                or db.count_posts_today(acc["id"]) >= settings.get("max_post_per_hari")):
            continue
        kw = acc["keyword"] or "viral"
        try:
            data = threads_api.search(acc["token"], kw, "TOP")
        except threads_api.ThreadsError as e:
            if "permission" in str(e).lower() or "(#10)" in str(e) or "(#200)" in str(e):
                raise RuntimeError("Izin threads_keyword_search belum aktif. Tambahkan izin itu di Meta Developer, "
                                   "lalu buat ulang token akun.") from None
            raise
        orang_lain = [d for d in data if d.get("username") and d["username"] != acc["username"]]
        if data and not orang_lain:
            catatan.append(f"{acc['nama']}: pencarian publik perlu persetujuan App Review Meta")
            continue
        sudah = db.posted_urls_since(3 * 86400)
        kandidat = None
        for d in orang_lain:
            try:
                umur = now - datetime.strptime(d.get("timestamp", ""), "%Y-%m-%dT%H:%M:%S%z").timestamp()
            except ValueError:
                continue
            if umur > settings.get("tren_umur_jam") * 3600 or d.get("is_reply") or not (d.get("text") or "").strip():
                continue
            if "threads:" + d["id"] in sudah:
                continue
            if not ai.aman({"title": d["text"][:300]}):
                db.add_post(acc["id"], "threads:" + d["id"], "🔥 " + d["text"][:80], "", "", "skip", "tren dilewati penyaring")
                continue
            kandidat = d
            break
        if not kandidat:
            continue
        teks = ai.komentar_tren(kandidat["text"], kw) or f"🔥 Lagi ramai dibahas soal {kw}. Kalian setuju nggak?"
        judul = "🔥 Tren @" + kandidat["username"] + ": " + kandidat["text"][:70]
        try:
            pid = threads_api.publish_text(acc["token"], teks, quote_id=kandidat["id"])
        except threads_api.ThreadsError as e:
            db.add_post(acc["id"], "threads:" + kandidat["id"], judul, "", "", "gagal", str(e))
            db.log_error(f"Tren {acc['nama']}", e)
            worker.notify_cat("gagal", f"❌ [{acc['nama']}] Gagal ikut tren: {e}")
            continue
        rid, link = "", None
        if acc["reply_affiliate"]:
            link = ai.pilih_link({"title": kandidat["text"][:200]}, db.links_for(acc["id"])) or db.pick_link(acc["id"])
        if link:
            time.sleep(random.randint(20, 60))
            try:
                rid = threads_api.publish_text(acc["token"], ai.komentar({"title": kandidat["text"][:200]}, link), reply_to_id=pid)
                db.mark_link_used(link["id"])
            except threads_api.ThreadsError:
                rid = ""
        db.add_post(acc["id"], "threads:" + kandidat["id"], judul, pid, rid, "ok")
        worker.notify_cat("tren", f"🔥 [{acc['nama']}] Ikut tren: mengutip @{kandidat['username']}\n{kandidat.get('permalink', '')}"
                      + (f"\n🛒 Komentar affiliate: {link['nama']}" if rid else ""))
        hasil.append(acc["nama"])
        time.sleep(random.randint(30, 90))
    teks = f"Ikut tren di {len(hasil)} akun" if hasil else "Belum ada tren baru yang cocok"
    return teks + ("; " + "; ".join(catatan) if catatan else "")


@job("shopee", "🛍️", "Produk Laris Shopee", "Mencari produk Shopee terlaris sesuai topik akun & menambah link affiliate otomatis", "mesin", every=6 * 3600)
def m_shopee():
    if not settings.get("shopee_aktif"):
        return "Dimatikan di ⚙️ Atur"
    if not shopee.available():
        return "Belum ada SHOPEE_APP_ID / SHOPEE_APP_SECRET"
    per_akun, min_kom = settings.get("shopee_per_akun"), settings.get("shopee_min_komisi")
    urut = shopee.SORT_KOMISI if settings.get("shopee_urut_komisi") else shopee.SORT_SALES
    total, ringkas, cache = 0, [], {}
    for acc in db.list_accounts():
        if not acc["aktif"]:
            continue
        kw = acc["keyword"] if acc["keyword"] and not acc["keyword"].startswith("http") else ""
        if kw not in cache:
            cache[kw] = shopee.cari_produk(kw, urut, limit=40)
        sudah = db.shopee_item_ids(acc["id"])
        baru = [p for p in cache[kw] if p["item_id"] not in sudah and p["komisi"] >= min_kom and p["offer_link"]][:per_akun]
        for p in baru:
            link = shopee.short_link(p["offer_link"], f"akun{acc['id']}")
            nama = p["nama"][:80]
            db.add_link(nama, link, acc["id"], "shopee", p["item_id"], p["sales"], p["komisi"], str(p["harga"]))
        lama = db.rapikan_shopee(acc["id"], settings.get("shopee_max_link"))
        if baru:
            total += len(baru)
            ringkas.append(f"• {acc['nama']} ({kw or 'terlaris'}): +{len(baru)} produk"
                           + (f", {lama} link lama dinonaktifkan" if lama else "")
                           + "".join(f"\n   🛍️ {p['nama'][:45]} · terjual {p['sales']} · komisi {p['komisi']}%" for p in baru[:3]))
    if total:
        worker.notify_cat("tren", "🛍️ Produk laris Shopee ditambahkan:\n" + "\n".join(ringkas))
    return f"{total} produk laris baru ditambahkan" if total else "Tidak ada produk baru yang memenuhi syarat"


@job("harian", "📊", "Laporan & Perawatan Harian", "Laporan harian ke Telegram, cadangan data, bersih-bersih riwayat lama", "mesin", at_hour=lambda: settings.get("jam_laporan"))
def m_harian():
    hasil = [_cadangan(), _bersih()]
    since = int(time.time()) - 86400
    cnt = lambda st: db.q("SELECT COUNT(*) n FROM posts WHERE status=? AND created_at > ?", (st, since), one=True)["n"]
    kom = db.q("""SELECT COUNT(*) n FROM posts WHERE status='ok' AND reply_id NOT IN ('', 'gagal')
                  AND reply_id IS NOT NULL AND created_at > ?""", (since,), one=True)["n"]
    tren = db.q("SELECT COUNT(*) n FROM posts WHERE status='ok' AND berita_url LIKE 'threads:%' AND created_at > ?", (since,), one=True)["n"]
    bug = [w for w in status_list("pekerja") if w["ok"] is False]
    per_akun = "\n".join(f"• {a['nama']}: {db.count_posts_today(a['id'])} post" for a in db.list_accounts())
    worker.notify_cat("harian", f"📊 Laporan 24 jam terakhir\n\n✅ Berhasil: {cnt('ok')} (🔥 tren: {tren})\n❌ Gagal: {cnt('gagal')}\n"
                  f"🛡️ Dilewati penyaring: {cnt('skip')}\n🛒 Komentar affiliate: {kom}\n"
                  f"🐞 Pekerja menemukan masalah: {len(bug)}" + ("".join(f"\n   • {w['nama']}" for w in bug)) +
                  f"\n\n{per_akun or 'Belum ada akun.'}\n\n" + "\n".join(hasil))
    return "Laporan terkirim · " + " · ".join(hasil)


def _backup_folder():
    return os.path.join(os.path.dirname(os.path.abspath(config.DB_PATH)), "backups")


def _cadangan():
    folder = _backup_folder()
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"bot-{datetime.now(worker.WIB):%Y%m%d}.db")
    src, out = sqlite3.connect(config.DB_PATH), sqlite3.connect(dest)
    with out:
        src.backup(out)
    src.close()
    out.close()
    for f in sorted(glob.glob(os.path.join(folder, "bot-*.db")))[:-7]:
        os.remove(f)
    return "💾 cadangan data dibuat"


def _bersih():
    before = db.q("SELECT COUNT(*) n FROM posts", one=True)["n"]
    db.run("DELETE FROM posts WHERE created_at < ?", (int(time.time()) - 30 * 86400,))
    after = db.q("SELECT COUNT(*) n FROM posts", one=True)["n"]
    with db._lock:
        c = sqlite3.connect(config.DB_PATH)
        c.execute("VACUUM")
        c.close()
    return f"🧹 {before - after} riwayat lama dihapus"


# =====================================================================
#   🐞 10 PEKERJA PEMANTAU BUG
# =====================================================================

@job("b_token", "🔑", "Penjaga Token", "Mengecek token tiap akun masih hidup & memperpanjangnya sebelum kedaluwarsa", "pekerja", every=6 * 3600)
def b_token():
    week_ago = int(time.time()) - 7 * 86400
    sehat, diperpanjang, sakit = 0, 0, []
    for acc in db.list_accounts(with_token=True):
        try:
            me = threads_api.get_me(acc["token"])
            if me.get("username") and me["username"] != acc["username"]:
                db.update_account(acc["id"], username=me["username"])
            if acc["token_updated_at"] < week_ago:
                db.update_account(acc["id"], token=threads_api.refresh_token(acc["token"]), token_updated_at=int(time.time()))
                diperpanjang += 1
            sehat += 1
        except threads_api.ThreadsError as e:
            sakit.append(f"{acc['nama']}: {e}")
    if sakit:
        raise Masalah("Token bermasalah → ganti token di Dashboard → Akun → ✏️ Ubah:\n" + "\n".join(sakit))
    return f"{sehat} token sehat, {diperpanjang} diperpanjang"


@job("b_satpam", "🚨", "Satpam Posting", "Mematikan sementara akun yang gagal posting 3x berturut-turut", "pekerja", every=5 * 60)
def b_satpam():
    dimatikan = []
    for acc in db.list_accounts():
        if not acc["aktif"]:
            continue
        since = int(db.get_setting(f"satpam_{acc['id']}", "0"))
        last = db.q("""SELECT status, error FROM posts WHERE account_id=? AND status IN ('ok','gagal') AND created_at > ?
                       ORDER BY id DESC LIMIT 3""", (acc["id"], since))
        if len(last) == 3 and all(p["status"] == "gagal" for p in last):
            db.update_account(acc["id"], aktif=0)
            db.set_setting(f"satpam_{acc['id']}", int(time.time()))
            dimatikan.append(f"{acc['nama']} (error: {last[0]['error'][:120]})")
    if dimatikan:
        raise Masalah("Akun gagal 3x berturut-turut, dimatikan sementara:\n" + "\n".join(dimatikan)
                      + "\nPerbaiki penyebabnya, lalu nyalakan lagi lewat ⚙️ Akun On/Off.")
    return "Semua akun posting normal"


@job("b_ai", "🤖", "Pemeriksa AI", "Mengetes API key Gemini & Groq masih bisa dipakai", "pekerja", every=6 * 3600)
def b_ai():
    hasil, rusak = [], []
    for p, info in ai.PROVIDERS.items():
        if not ai.available(p):
            hasil.append(f"{info['nama']}: belum ada API key")
            continue
        try:
            ok = ai._call(p, "Jawab hanya: OK", "tes", 10).strip()
            hasil.append(f"{info['nama']}: {'✅' if ok else 'jawaban kosong'}")
            if not ok:
                rusak.append(f"{info['nama']} menjawab kosong")
        except Exception as e:
            rusak.append(f"{info['nama']}: {e}")
    if rusak:
        raise Masalah("AI bermasalah (bot pakai AI cadangan / mode biasa):\n" + "\n".join(rusak)
                      + "\nCek API key di Railway → Variables, atau kuota gratis sedang habis.")
    if not any(ai.available(p) for p in ai.PROVIDERS):
        return "Belum ada API key AI (bot jalan mode biasa)"
    return " · ".join(hasil)


@job("b_berita", "📰", "Pemeriksa Sumber Berita", "Mengecek Google News bisa dibaca untuk tiap topik akun", "pekerja", every=30 * 60)
def b_berita():
    topik = {a["keyword"] for a in db.list_accounts() if a["aktif"]} or {""}
    total, kosong, gagal = 0, [], []
    for kw in topik:
        try:
            n = len(news.fetch_cached(kw, force=True))
            total += n
            if n == 0:
                kosong.append(kw or "umum")
        except Exception as e:
            gagal.append(f"{kw or 'umum'}: {e}")
    if gagal:
        raise Masalah("Sumber berita tidak bisa dibaca:\n" + "\n".join(gagal))
    if kosong:
        raise Masalah(f"Topik tanpa berita: {', '.join(kosong)} → ganti topik akun yang lebih umum.")
    return f"{total} berita terbaca dari {len(topik)} topik"


@job("b_telegram", "💬", "Pemeriksa Telegram", "Mengecek bot Telegram tetap tersambung & admin terdaftar", "pekerja", every=5 * 60)
def b_telegram():
    import telegram_bot
    if not config.TELEGRAM_TOKEN:
        raise Masalah("TELEGRAM_TOKEN kosong → isi di Railway → Variables.")
    if not config.TELEGRAM_ADMIN_IDS:
        raise Masalah("TELEGRAM_ADMIN_ID kosong → kirim /start ke bot, salin ID ke Railway → Variables.")
    lp = telegram_bot.LAST_POLL[0]
    if time.time() - db.START_TIME > 300 and time.time() - lp > 300:
        raise Masalah(f"Bot Telegram tidak tersambung sejak {_fmt(lp)}. Cek TELEGRAM_TOKEN, atau ada 2 server "
                      "yang menjalankan bot yang sama (Railway → Replicas harus 1).")
    return f"Tersambung, terakhir cek {_fmt(lp)}"


@job("b_website", "🌐", "Pemeriksa Website", "Mengecek website jualan & dashboard bisa dibuka", "pekerja", every=30 * 60)
def b_website():
    hasil, rusak = [], []
    for nama, url in (("Website jualan", config.WEBSITE_URL),
                      ("Dashboard", f"http://127.0.0.1:{config.PORT}/health")):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                hasil.append(f"{nama} ✅")
        except urllib.error.HTTPError as e:
            rusak.append(f"{nama} ({url}): HTTP {e.code}")
        except Exception as e:
            rusak.append(f"{nama} ({url}): {e}")
    if rusak:
        raise Masalah("Tidak bisa dibuka:\n" + "\n".join(rusak))
    return " · ".join(hasil)


@job("b_link", "🔗", "Pemeriksa Link Affiliate", "Mematikan link yang produknya hilang (404) & mengecek API Shopee", "pekerja", every=12 * 3600)
def b_link():
    rusak = []
    links = [l for l in db.list_links() if l["aktif"]]
    for l in links:
        try:
            req = urllib.request.Request(l["url"], headers={"User-Agent": "Mozilla/5.0"})
            urllib.request.urlopen(req, timeout=20).close()
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                rusak.append(l)
        except Exception:
            pass  # lambat / diblok -> jangan dianggap rusak
    for l in rusak:
        db.run("UPDATE links SET aktif=0 WHERE id=?", (l["id"],))
    if shopee.available():
        try:
            shopee.tes()
        except shopee.ShopeeError as e:
            raise Masalah(f"API Shopee Affiliate error: {e}\nCek SHOPEE_APP_ID / SHOPEE_APP_SECRET di Railway → Variables.")
    if rusak:
        raise Masalah("Link tidak bisa dibuka lagi (dinonaktifkan):\n" + "\n".join(f"• {l['nama']}" for l in rusak)
                      + "\nGanti dengan link produk baru di 🛒 Link Affiliate.")
    if not links:
        raise Masalah("Belum ada link affiliate aktif → kolom komentar kosong. Tambah di 🛒 Link Affiliate.")
    return f"{len(links)} link aktif, semua bisa dibuka"


@job("b_data", "💾", "Penjaga Data", "Mengecek database utuh, tersimpan di Volume, dan cadangan tersedia", "pekerja", every=6 * 3600)
def b_data():
    masalah = []
    with db._lock:
        c = sqlite3.connect(config.DB_PATH)
        cek = c.execute("PRAGMA integrity_check").fetchone()[0]
        c.close()
    if cek != "ok":
        masalah.append(f"Database rusak ({cek}) → pulihkan dari cadangan di folder backups.")
    if not os.path.abspath(config.DB_PATH).startswith("/data"):
        masalah.append("Database tidak di Volume /data → data hilang saat restart. Pasang Volume di Railway (mount path /data).")
    backups = sorted(glob.glob(os.path.join(_backup_folder(), "bot-*.db")))
    if not backups:
        _cadangan()  # perbaiki otomatis: langsung buat cadangan pertama
        backups = sorted(glob.glob(os.path.join(_backup_folder(), "bot-*.db")))
    elif time.time() - os.path.getmtime(backups[-1]) > 2 * 86400:
        masalah.append("Cadangan terakhir lebih dari 2 hari lalu → Laporan & Perawatan Harian tidak jalan.")
    if masalah:
        raise Masalah("\n".join(masalah))
    return f"Database utuh ({os.path.getsize(config.DB_PATH) // 1024} KB), {len(backups)} cadangan"


@job("b_jadwal", "⏱️", "Pemeriksa Jadwal", "Mendeteksi mesin posting macet atau akun yang terlambat posting", "pekerja", every=10 * 60)
def b_jadwal():
    masalah = []
    if time.time() - db.START_TIME > 600:
        last_post = get_state("pemosting").get("last", 0)
        if time.time() - last_post > 10 * 60 and "pemosting" not in _running:
            masalah.append(f"Mesin Posting Berita tidak jalan sejak {_fmt(last_post)}.")
    if not db.is_paused():
        for a in db.list_accounts():
            if a["aktif"] and worker._in_active_hours(a):
                telat = time.time() - a["next_post_at"]
                if telat > max(3600, a["interval_menit"] * 60 * 2):
                    masalah.append(f"{a['nama']} terlambat posting {int(telat // 60)} menit.")
    since = int(time.time()) - 86400
    tot = db.q("SELECT COUNT(*) n FROM posts WHERE status='ok' AND created_at > ?", (since,), one=True)["n"]
    gagal_kom = db.q("SELECT COUNT(*) n FROM posts WHERE status='ok' AND reply_id='gagal' AND created_at > ?", (since,), one=True)["n"]
    if tot >= 4 and gagal_kom / tot > 0.5:
        masalah.append(f"{gagal_kom} dari {tot} komentar affiliate gagal → cek izin threads_manage_replies di Meta Developer.")
    if masalah:
        raise Masalah("\n".join(masalah) + "\nCoba Restart di Railway kalau mesin macet.")
    return "Jadwal posting normal"


@job("b_error", "🐞", "Pencatat Error", "Mengumpulkan error baru dari seluruh sistem & mendeteksi server restart", "pekerja", every=10 * 60)
def b_error():
    dilihat = float(db.get_setting("error_dilihat", "0"))
    baru = [(t, s, m) for t, s, m in db.ERRORS if t > dilihat]
    db.set_setting("error_dilihat", time.time())
    restart = ""
    last_start = float(db.get_setting("start_dicatat", "0"))
    if abs(last_start - db.START_TIME) > 1:
        db.set_setting("start_dicatat", db.START_TIME)
        if last_start:
            restart = f"Server menyala ulang pada {_fmt(db.START_TIME)} (update file atau crash)."
    if len(baru) >= 3:
        ringkas = {}
        for _, s, m in baru:
            ringkas.setdefault(f"[{s}] {m[:100]}", 0)
            ringkas[f"[{s}] {m[:100]}"] += 1
        raise Masalah(f"{len(baru)} error baru:\n" + "\n".join(f"• {k} ×{v}" for k, v in list(ringkas.items())[:6])
                      + (f"\n{restart}" if restart else "") + "\nKalau bingung: 📋 Laporan Claude → tempel ke Claude.")
    return (restart + " " if restart else "") + (f"{len(baru)} error baru (wajar)" if baru else "Tidak ada error baru")


# =====================================================================
#   📋 LAPORAN UNTUK CLAUDE (tombol manual, bukan pekerja)
# =====================================================================

def buat_laporan():
    teks = ai.PROMPT_LAPORAN + "\n" + konteks_laporan()
    db.set_setting("laporan_claude", json.dumps({"time": int(time.time()), "text": teks}))
    return teks


def kirim_laporan():
    worker.send_report(buat_laporan())


def konteks_laporan():
    """Kumpulkan kondisi bot (tanpa token / API key) untuk dibaca Claude."""
    now = time.time()
    L = [f"Waktu sekarang: {_fmt(now)} WIB", f"Status bot: {'DIJEDA' if db.is_paused() else 'berjalan'}",
         f"Server menyala sejak {_fmt(db.START_TIME)}", ""]
    akun = db.list_accounts(with_token=True)
    L.append(f"AKUN THREADS ({len(akun)}):")
    for a in akun:
        L.append(f"- {a['nama']} (@{a['username']}): {'aktif' if a['aktif'] else 'MATI'}, topik '{a['keyword'] or 'umum'}', "
                 f"konten {a.get('konten') or 'berita'}{(' (' + a['tema_cerita'] + ')') if a.get('tema_cerita') else ''}, tiap {a['interval_menit']} menit, jam {a['jam_mulai']}-{a['jam_selesai']}, "
                 f"{db.count_posts_today(a['id'])} post 24 jam, posting berikutnya {_fmt(a['next_post_at'])}, "
                 f"komentar affiliate {'ON' if a['reply_affiliate'] else 'OFF'}, ikut tren {'ON' if a.get('ikut_tren', 1) else 'OFF'} "
                 f"({db.count_tren_today(a['id'])} tren 24 jam), umur token {int((now - a['token_updated_at']) / 86400)} hari")
    links = db.list_links()
    L += ["", f"LINK AFFILIATE: {sum(1 for l in links if l['aktif'])} aktif, {sum(1 for l in links if not l['aktif'])} nonaktif"]
    for l in links[:15]:
        L.append(f"- {l['nama']}: {'aktif' if l['aktif'] else 'NONAKTIF'}, dipakai {l['dipakai']}x")
    L += ["", f"SHOPEE AFFILIATE API: {'ada' if shopee.available() else 'KOSONG'}, "
               f"link Shopee aktif {sum(1 for l in links if l.get('sumber') == 'shopee' and l['aktif'])}"]
    L += ["", "API KEY AI: " + ", ".join(f"{v['nama']} {'ada' if ai.available(k) else 'KOSONG'}" for k, v in ai.PROVIDERS.items())]
    for t in ai.TUGAS:
        st = json.loads(db.get_setting("w_ai_" + t, "{}") or "{}")
        if st:
            L.append(f"- AI {t}: {'OK' if st.get('ok') else 'ERROR'} {_fmt(st.get('last', 0))}: {st.get('msg', '')[:150]}")
    for judul, kind in (("MESIN OTOMATIS", "mesin"), ("10 PEKERJA PEMANTAU BUG", "pekerja")):
        L += ["", judul + ":"]
        for w in status_list(kind):
            st = "OK" if w["ok"] else ("MASALAH" if w["ok"] is False else "belum jalan")
            L.append(f"- {w['nama']} [{w['jadwal']}]: {st}, terakhir {_fmt(w['last'])}, pesan: {w['msg']}")
    since = int(now) - 86400
    cnt = lambda st: db.q("SELECT COUNT(*) n FROM posts WHERE status=? AND created_at > ?", (st, since), one=True)["n"]
    L += ["", f"24 JAM TERAKHIR: {cnt('ok')} berhasil, {cnt('gagal')} gagal, {cnt('skip')} dilewati penyaring", "",
          "30 RIWAYAT TERAKHIR:"]
    for p in db.recent_posts(30):
        komen = "komentar OK" if p["reply_id"] not in ("", "gagal", None) else ("komentar GAGAL" if p["reply_id"] == "gagal" else "tanpa komentar")
        L.append(f"- {_fmt(p['created_at'])} {p['akun']}: {p['status']}" + (f", {komen}" if p["status"] == "ok" else "")
                 + (f", error: {p['error']}" if p["error"] else "") + f" | {p['judul'][:60]}")
    L += ["", "KEAMANAN & PENGATURAN:"]
    if config.ADMIN_PASSWORD in ("ganti-password-ini", "") or len(config.ADMIN_PASSWORD) < 8:
        L.append("- password dashboard masih bawaan / terlalu pendek")
    if not os.environ.get("SECRET_KEY"):
        L.append("- SECRET_KEY belum diisi")
    L.append("- pengaturan web panel: " + ", ".join(f"{n}={settings.get(n)}" for n in settings.SPEC))
    errs = db.ERRORS[-15:]
    L += ["", f"CATATAN ERROR TERAKHIR ({len(errs)}):"] + ([f"- {_fmt(t)} [{s}] {m}" for t, s, m in errs] or ["- tidak ada"])
    return "\n".join(L)
