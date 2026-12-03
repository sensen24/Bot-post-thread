"""10 pekerja otomatis. Masing-masing punya satu tugas, berjalan sendiri sesuai jadwal,
dan statusnya bisa dilihat dari Telegram (👷 Pekerja) maupun dashboard."""
import glob
import json
import os
import random
import shutil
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
import threads_api
import worker

JOBS = {}  # key -> info pekerja
_running = set()
_lock = threading.Lock()


def job(key, emoji, nama, tugas, every=None, at_hour=None, ai_task=None, manual=False):
    """Daftarkan pekerja. every = jalan tiap N detik; at_hour = sekali sehari pada jam itu (WIB);
    ai_task = pekerja AI yang dipanggil saat posting (tombol ▶️ = tes AI-nya)."""
    def deco(fn):
        JOBS[key] = {"key": key, "emoji": emoji, "nama": nama, "tugas": tugas,
                     "every": every, "at_hour": at_hour, "ai_task": ai_task, "manual": manual, "fn": fn}
        return fn
    return deco


# ---------- status pekerja disimpan di database ----------
def get_state(key):
    try:
        return json.loads(db.get_setting("w_" + key, "{}"))
    except ValueError:
        return {}


def _save_state(key, ok, msg):
    db.set_setting("w_" + key, json.dumps({"last": int(time.time()), "ok": ok, "msg": msg[:300]}))


def status_list():
    out = []
    for k, j in JOBS.items():
        st = get_state(k)
        out.append({"key": k, "emoji": j["emoji"], "nama": j["nama"], "tugas": j["tugas"], "ai": bool(j["ai_task"] or j["manual"]), "manual": j["manual"],
                    "jadwal": _jadwal_text(j), "last": st.get("last", 0), "ok": st.get("ok"),
                    "msg": st.get("msg", "Belum pernah jalan"), "running": k in _running})
    return out


def _jadwal_text(j):
    if j["manual"]:
        return "manual · gratis, tanpa API"
    if j["ai_task"]:
        return ai.chain_text(j["ai_task"]) + " · saat posting"
    if j["at_hour"] is not None:
        return f"tiap hari jam {j['at_hour']:02d}.00"
    s = j["every"]
    return f"tiap {s // 3600} jam" if s >= 3600 else (f"tiap {s // 60} menit" if s >= 60 else f"tiap {s} detik")


def _due(j):
    if j["ai_task"] or j["manual"]:
        return False  # pekerja AI dipanggil oleh Pemosting / manual, bukan terjadwal
    last = get_state(j["key"]).get("last", 0)
    if j["at_hour"] is not None:
        now = datetime.now(worker.WIB)
        last_day = datetime.fromtimestamp(last, worker.WIB).date() if last else None
        return now.hour >= j["at_hour"] and last_day != now.date()
    return time.time() - last >= j["every"]


def run(key, manual=False):
    """Jalankan satu pekerja di thread sendiri (tidak saling menunggu)."""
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
            if manual and not j["manual"]:
                worker.notify(f"{j['emoji']} {j['nama']}: {msg}")
        except Exception as e:
            db.log_error(j["nama"], e)
            _save_state(key, False, f"Error: {e}")
            worker.notify(f"⚠️ Pekerja {j['emoji']} {j['nama']} error: {e}")
        finally:
            with _lock:
                _running.discard(key)

    threading.Thread(target=go, daemon=True, name="w-" + key).start()
    return True


def loop():
    time.sleep(5)
    while True:
        for j in JOBS.values():
            try:
                if _due(j):
                    run(j["key"])
            except Exception as e:
                db.log_error("pekerja", e)
        time.sleep(20)


def start():
    threading.Thread(target=loop, daemon=True, name="workers").start()


# =====================================================================
#   10 PEKERJA: 4 pekerja AI (Gemini & Groq) + Laporan untuk Claude + 5 pekerja sistem (termasuk 🔥 Pemburu Tren)
# =====================================================================

# ---------- 5 pekerja AI ----------
@job("ai_penyaring", "🛡️", "Penyaring Berita", "Melewati berita duka/sensitif supaya link jualan tidak muncul di bawahnya", ai_task="penyaring")
def w_ai_penyaring():
    return ai.tes("penyaring")


@job("ai_caption", "✍️", "Penulis Caption", "Mengubah judul berita jadi posting Threads yang menarik", ai_task="caption")
def w_ai_caption():
    return ai.tes("caption")


@job("ai_pencocok", "🎯", "Pencocok Produk", "Memilih link affiliate yang paling nyambung dengan berita", ai_task="pencocok")
def w_ai_pencocok():
    return ai.tes("pencocok")


@job("ai_komentar", "💬", "Penulis Komentar", "Menulis kalimat promosi affiliate yang berbeda-beda", ai_task="komentar")
def w_ai_komentar():
    return ai.tes("komentar")


@job("ai_laporan", "📋", "Laporan untuk Claude", "Menyusun laporan lengkap kondisi bot untuk kamu tempel ke aplikasi Claude", manual=True)
def w_ai_laporan():
    teks = buat_laporan()
    worker.send_report(teks)
    return f"Laporan dibuat ({len(teks)} karakter), dikirim sebagai file laporan.txt"


def buat_laporan():
    teks = ai.PROMPT_LAPORAN + "\n" + konteks_laporan()
    db.set_setting("laporan_claude", json.dumps({"time": int(time.time()), "text": teks}))
    return teks


def _fmt(ts):
    return datetime.fromtimestamp(ts, worker.WIB).strftime("%d/%m %H:%M") if ts else "-"


def konteks_laporan():
    """Kumpulkan kondisi bot (tanpa token / API key) untuk dibaca Claude."""
    now = time.time()
    L = [f"Waktu sekarang: {_fmt(now)} WIB", f"Status bot: {'DIJEDA' if db.is_paused() else 'berjalan'}", ""]
    akun = db.list_accounts(with_token=True)
    L.append(f"AKUN THREADS ({len(akun)}):")
    for a in akun:
        L.append(f"- {a['nama']} (@{a['username']}): {'aktif' if a['aktif'] else 'MATI'}, topik '{a['keyword'] or 'umum'}', "
                 f"tiap {a['interval_menit']} menit, jam {a['jam_mulai']}-{a['jam_selesai']}, "
                 f"{db.count_posts_today(a['id'])} post 24 jam, posting berikutnya {_fmt(a['next_post_at'])}, "
                 f"komentar affiliate {'ON' if a['reply_affiliate'] else 'OFF'}, ikut tren {'ON' if a.get('ikut_tren', 1) else 'OFF'} ({db.count_tren_today(a['id'])} tren 24 jam), umur token {int((now - a['token_updated_at']) / 86400)} hari")
    links = db.list_links()
    L += ["", f"LINK AFFILIATE: {sum(1 for l in links if l['aktif'])} aktif, {sum(1 for l in links if not l['aktif'])} nonaktif"]
    for l in links[:15]:
        L.append(f"- {l['nama']}: {'aktif' if l['aktif'] else 'NONAKTIF'}, dipakai {l['dipakai']}x, "
                 f"{'semua akun' if l['account_id'] is None else 'akun id ' + str(l['account_id'])}")
    L += ["", "API KEY AI: " + ", ".join(f"{v['nama']} {'ada' if ai.available(k) else 'KOSONG'}" for k, v in ai.PROVIDERS.items())]
    L += ["", "PEKERJA:"]
    for w in status_list():
        if w["key"] == "ai_laporan":
            continue
        st = "OK" if w["ok"] else ("ERROR" if w["ok"] is False else "belum jalan")
        L.append(f"- {w['nama']} [{w['jadwal']}]: {st}, terakhir {_fmt(w['last'])}, pesan: {w['msg']}")
    since = int(now) - 86400
    cnt = lambda st: db.q("SELECT COUNT(*) n FROM posts WHERE status=? AND created_at > ?", (st, since), one=True)["n"]
    L += ["", f"24 JAM TERAKHIR: {cnt('ok')} berhasil, {cnt('gagal')} gagal, {cnt('skip')} berita dilewati penyaring", "",
          "30 RIWAYAT TERAKHIR:"]
    for p in db.recent_posts(30):
        komen = "komentar OK" if p["reply_id"] not in ("", "gagal", None) else ("komentar GAGAL" if p["reply_id"] == "gagal" else "tanpa komentar")
        L.append(f"- {_fmt(p['created_at'])} {p['akun']}: {p['status']}"
                 + (f", {komen}" if p["status"] == "ok" else "") + (f", error: {p['error']}" if p["error"] else "")
                 + f" | {p['judul'][:60]}")
    L += ["", "SISTEM & KEAMANAN:"] + _cek_sistem()
    errs = db.ERRORS[-15:]
    L += ["", f"CATATAN ERROR TERAKHIR ({len(errs)}):"] + ([f"- {_fmt(t)} [{src}] {msg}" for t, src, msg in errs] or ["- tidak ada"])
    return "\n".join(L)


def _cek_sistem():
    import telegram_bot
    out = []
    up = time.time() - db.START_TIME
    out.append(f"- Server menyala sejak {_fmt(db.START_TIME)} ({int(up // 3600)} jam {int(up % 3600 // 60)} menit). "
               "Jika baru saja menyala padahal tidak ada update, berarti server sempat restart/crash.")
    # Telegram
    if not config.TELEGRAM_TOKEN:
        out.append("- Bot Telegram: TELEGRAM_TOKEN KOSONG, bot Telegram mati")
    else:
        lp = telegram_bot.LAST_POLL[0]
        if time.time() - db.START_TIME < 300 and not lp:
            out.append("- Bot Telegram: server baru menyala, belum bisa dinilai")
        else:
            out.append(f"- Bot Telegram: terakhir terhubung {_fmt(lp)}" + (" (MASALAH: lebih dari 5 menit lalu)" if time.time() - lp > 300 else " (normal)"))
    out.append(f"- Admin Telegram terdaftar: {len(config.TELEGRAM_ADMIN_IDS)} orang" + ("" if config.TELEGRAM_ADMIN_IDS else " (KOSONG, tidak ada yang bisa kontrol bot)"))
    # keamanan
    if config.ADMIN_PASSWORD in ("ganti-password-ini", "") or len(config.ADMIN_PASSWORD) < 8:
        out.append("- KEAMANAN: password dashboard masih bawaan atau terlalu pendek (kurang dari 8 karakter)")
    else:
        out.append("- Password dashboard: sudah diganti (aman)")
    if not os.environ.get("SECRET_KEY"):
        out.append("- KEAMANAN: SECRET_KEY belum diisi")
    # penyimpanan
    on_volume = os.path.abspath(config.DB_PATH).startswith("/data")
    out.append(f"- Database: {config.DB_PATH} ({os.path.getsize(config.DB_PATH) // 1024} KB) "
               + ("di Volume (aman saat restart)" if on_volume else "TIDAK di Volume /data, data bisa hilang saat restart"))
    folder = os.path.join(os.path.dirname(os.path.abspath(config.DB_PATH)), "backups")
    backups = sorted(glob.glob(os.path.join(folder, "bot-*.db")))
    out.append(f"- Cadangan data: {len(backups)} file" + (f", terbaru {os.path.basename(backups[-1])}" if backups else " (belum ada)"))
    out.append(f"- Batas posting per akun per hari: {config.MAX_POST_PER_HARI}")
    for a in db.list_accounts():
        jam = 24 if a["jam_mulai"] == a["jam_selesai"] else (a["jam_selesai"] - a["jam_mulai"]) % 24
        perkiraan = jam * 60 // max(10, a["interval_menit"])
        if perkiraan > config.MAX_POST_PER_HARI:
            out.append(f"- {a['nama']}: jadwal memungkinkan ±{perkiraan} post/hari tapi dibatasi {config.MAX_POST_PER_HARI}")
    # website jualan
    try:
        req = urllib.request.Request(config.WEBSITE_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            out.append(f"- Website jualan {config.WEBSITE_URL}: bisa dibuka (HTTP {r.status})")
    except urllib.error.HTTPError as e:
        out.append(f"- Website jualan {config.WEBSITE_URL}: ERROR HTTP {e.code}")
    except Exception as e:
        out.append(f"- Website jualan {config.WEBSITE_URL}: tidak bisa dicek ({e})")
    # sumber berita
    try:
        n = len(news.fetch(""))
        out.append(f"- Sumber berita (Google News): normal, {n} berita terbaca")
    except Exception as e:
        out.append(f"- Sumber berita (Google News): ERROR {e}")
    return out


# ---------- 5 pekerja sistem ----------
@job("pemosting", "🚀", "Pemosting", "Memposting berita yang sudah waktunya + mengulang komentar affiliate yang gagal", every=30)
def w_pemosting():
    if db.is_paused():
        return "Dijeda, tidak memposting"
    susulan = _komentar_susulan()
    now = int(time.time())
    n = 0
    for acc in db.list_accounts():
        if acc["aktif"] and acc["next_post_at"] <= now and worker._in_active_hours(acc):
            msg = worker.run_account(acc["id"])
            print(msg, flush=True)
            if msg.startswith(("✅", "❌")):
                worker.notify(msg)
            n += 1
            time.sleep(random.randint(30, 90))  # jeda antar akun supaya natural
    teks = f"{n} akun diproses" if n else "Belum ada akun yang waktunya posting"
    return teks + (f", {susulan} komentar susulan" if susulan else "")


@job("tren", "🔥", "Pemburu Tren", "Mencari posting Threads yang sedang ramai lalu ikut mengutipnya dengan komentar AI", every=15 * 60)
def w_tren():
    if db.is_paused():
        return "Dijeda"
    hasil, catatan = [], []
    now = time.time()
    for acc in db.list_accounts(with_token=True):
        if not (acc["aktif"] and acc.get("ikut_tren", 1) and worker._in_active_hours(acc)):
            continue
        if db.count_tren_today(acc["id"]) >= config.TREN_PER_HARI:
            continue
        if now - db.last_tren_at(acc["id"]) < config.TREN_JEDA_MENIT * 60:
            continue
        if db.count_posts_today(acc["id"]) >= config.MAX_POST_PER_HARI:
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
            catatan.append(f"{acc['nama']}: hasil cari baru berisi posting sendiri (pencarian publik perlu persetujuan App Review Meta)")
            continue
        sudah = db.posted_urls_since(3 * 86400)
        kandidat = None
        for d in orang_lain:
            try:
                umur = now - datetime.strptime(d.get("timestamp", ""), "%Y-%m-%dT%H:%M:%S%z").timestamp()
            except ValueError:
                continue
            if umur > config.TREN_UMUR_JAM * 3600 or d.get("is_reply") or not (d.get("text") or "").strip():
                continue
            if "threads:" + d["id"] in sudah:
                continue
            if not ai.aman({"title": d["text"][:300]}):
                db.add_post(acc["id"], "threads:" + d["id"], "🔥 " + d["text"][:80], "", "", "skip", "tren dilewati penyaring")
                continue
            kandidat = d
            break
        if not kandidat:
            catatan.append(f"{acc['nama']}: belum ada tren baru untuk '{kw}'")
            continue
        teks = ai.komentar_tren(kandidat["text"], kw) or f"🔥 Lagi ramai dibahas soal {kw}. Kalian setuju nggak?"
        judul = "🔥 Tren @" + kandidat["username"] + ": " + kandidat["text"][:70]
        try:
            pid = threads_api.publish_text(acc["token"], teks, quote_id=kandidat["id"])
        except threads_api.ThreadsError as e:
            db.add_post(acc["id"], "threads:" + kandidat["id"], judul, "", "", "gagal", str(e))
            db.log_error(f"Tren {acc['nama']}", e)
            worker.notify(f"❌ [{acc['nama']}] Gagal ikut tren: {e}")
            continue
        rid = ""
        link = (ai.pilih_link({"title": kandidat["text"][:200]}, db.links_for(acc["id"])) or db.pick_link(acc["id"])) if acc["reply_affiliate"] else None
        if link:
            time.sleep(random.randint(20, 60))
            try:
                rid = threads_api.publish_text(acc["token"], ai.komentar({"title": kandidat["text"][:200]}, link), reply_to_id=pid)
                db.mark_link_used(link["id"])
            except threads_api.ThreadsError:
                rid = ""
        db.add_post(acc["id"], "threads:" + kandidat["id"], judul, pid, rid, "ok")
        worker.notify(f"🔥 [{acc['nama']}] Ikut tren: mengutip @{kandidat['username']}\n{kandidat.get('permalink', '')}"
                      + (f"\n🛒 Komentar affiliate: {link['nama']}" if rid else ""))
        hasil.append(acc["nama"])
        time.sleep(random.randint(30, 90))
    teks = f"Ikut tren di {len(hasil)} akun" if hasil else "Tidak ada tren baru yang cocok"
    return teks + ("; " + "; ".join(catatan) if catatan else "")


def _komentar_susulan():
    """Ulangi komentar affiliate yang gagal (posting 2 menit - 3 jam lalu)."""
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


@job("akun", "🔑", "Penjaga Akun", "Mengecek tiap akun tersambung & memperpanjang token sebelum kedaluwarsa", every=6 * 3600)
def w_akun():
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
            sakit.append(acc["nama"])
            worker.notify(f"🔑 Akun {acc['nama']} bermasalah: {e}\nGanti token lewat dashboard.")
    return f"{sehat} akun sehat, {diperpanjang} token diperpanjang" + (f", bermasalah: {', '.join(sakit)}" if sakit else "")


@job("satpam", "🚨", "Satpam Error", "Mematikan akun yang gagal posting 3x berturut-turut", every=5 * 60)
def w_satpam():
    dimatikan = []
    for acc in db.list_accounts():
        if not acc["aktif"]:
            continue
        since = int(db.get_setting(f"satpam_{acc['id']}", "0"))  # hanya hitung kegagalan setelah terakhir dimatikan
        last = db.q("""SELECT status FROM posts WHERE account_id=? AND status IN ('ok','gagal') AND created_at > ?
                       ORDER BY id DESC LIMIT 3""", (acc["id"], since))
        if len(last) == 3 and all(p["status"] == "gagal" for p in last):
            db.update_account(acc["id"], aktif=0)
            db.set_setting(f"satpam_{acc['id']}", int(time.time()))
            dimatikan.append(acc["nama"])
            worker.notify(f"🚨 {acc['nama']} gagal 3x berturut-turut, akun dimatikan sementara.\n"
                          f"Cek token/akun, lalu nyalakan lagi lewat ⚙️ Akun On/Off.")
    return f"Mematikan: {', '.join(dimatikan)}" if dimatikan else "Semua akun aman"


@job("harian", "📊", "Pengurus Harian", "Laporan harian, cek link rusak, cadangan data & bersih-bersih", at_hour=21)
def w_harian():
    hasil = [_cek_link(), _cadangan(), _bersih()]
    since = int(time.time()) - 86400
    cnt = lambda st: db.q("SELECT COUNT(*) n FROM posts WHERE status=? AND created_at > ?", (st, since), one=True)["n"]
    kom = db.q("""SELECT COUNT(*) n FROM posts WHERE status='ok' AND reply_id NOT IN ('', 'gagal')
                  AND reply_id IS NOT NULL AND created_at > ?""", (since,), one=True)["n"]
    per_akun = "\n".join(f"• {a['nama']}: {db.count_posts_today(a['id'])} post" for a in db.list_accounts())
    worker.notify(f"📊 Laporan 24 jam terakhir\n\n✅ Berhasil: {cnt('ok')}\n❌ Gagal: {cnt('gagal')}\n"
                  f"🛡️ Berita dilewati: {cnt('skip')}\n🛒 Komentar affiliate: {kom}\n\n{per_akun or 'Belum ada akun.'}\n\n"
                  + "\n".join(hasil))
    return "Laporan terkirim · " + " · ".join(hasil)


def _cek_link():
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
            pass  # koneksi lambat / diblok -> jangan dianggap rusak
    for l in rusak:
        db.run("UPDATE links SET aktif=0 WHERE id=?", (l["id"],))
        worker.notify(f"🔗 Link '{l['nama']}' tidak bisa dibuka lagi (produk dihapus?). Link dinonaktifkan.")
    return f"🔗 {len(links)} link dicek, {len(rusak)} rusak"


def _cadangan():
    folder = os.path.join(os.path.dirname(os.path.abspath(config.DB_PATH)), "backups")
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
