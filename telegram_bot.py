"""Bot Telegram dengan menu tombol + emoji. Pengguna cukup tekan tombol, tidak perlu hafal perintah."""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import config
import db
import news
import settings
import shopee
import worker
import workers

API = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}"

# ---------- tombol menu utama (selalu tampil di bawah) ----------
B_STATUS, B_POST, B_NEWS, B_LOG = "📊 Status", "🚀 Posting Sekarang", "📰 Intip Berita", "📜 Riwayat"
B_LINK, B_AKUN, B_PAUSE, B_RESUME, B_HELP = "🛒 Link Affiliate", "⚙️ Pengaturan", "⏸ Jeda Semua", "▶️ Lanjutkan", "❓ Bantuan"
B_WORKERS = "👷 Pekerja"
B_REPORT = "📋 Laporan Claude"

MAIN_MENU = {
    "keyboard": [
        [B_STATUS, B_POST],
        [B_NEWS, B_LOG],
        [B_LINK, B_AKUN],
        [B_WORKERS, B_REPORT],
        [B_PAUSE, B_RESUME],
        [B_HELP],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

HELP = f"""👋 Halo! Ini panel kontrol *Threads AutoPost*.

Tekan tombol di bawah layar:
{B_STATUS} – lihat kondisi semua akun
{B_POST} – posting berita sekarang
{B_NEWS} – lihat berita yang akan diposting
{B_LOG} – 10 posting terakhir
{B_LINK} – tambah / hapus link affiliate
{B_AKUN} – jarak posting, jam aktif, on/off akun, tren & komentar
{B_WORKERS} – 10 pekerja pemantau bug & mesin otomatis
{B_REPORT} – buat laporan kondisi bot untuk ditempel ke Claude
{B_PAUSE} / {B_RESUME} – hentikan / lanjutkan semua posting

☰ Semua perintah juga ada di tombol *Menu* di kiri kolom ketik.
📱 /app membuka dashboard langsung di Telegram.
👥 /undang membuat link supaya teman bisa menyambungkan akun Threads-nya sendiri.
➕ Tambah akun Threads lewat dashboard."""

# Tombol ☰ Menu di kiri kolom ketik (setMyCommands)
COMMANDS = [
    ("start", "🏠 Menu utama"),
    ("status", "📊 Status semua akun"),
    ("undang", "👥 Link undangan teman"),
    ("post", "🚀 Posting sekarang"),
    ("berita", "📰 Intip berita berikutnya"),
    ("log", "📜 Riwayat posting"),
    ("links", "🛒 Link affiliate"),
    ("pengaturan", "⚙️ Jarak posting, jam aktif & on/off akun"),
    ("pekerja", "👷 10 pekerja pemantau bug"),
    ("laporan", "📋 Laporan untuk Claude"),
    ("jeda", "⏸ Jeda semua posting"),
    ("lanjut", "▶️ Lanjutkan posting"),
    ("app", "📱 Buka dashboard"),
    ("bantuan", "❓ Bantuan"),
]
DESKRIPSI = ("🤖 AutoPost Bot — asisten otomatis akun Threads kamu.\n\n"
             "📰 Posting berita terbaru dengan caption AI\n🔥 Ikut tren viral\n🛒 Link affiliate otomatis di komentar\n"
             "🐞 10 pekerja pemantau bug 24 jam\n\nTekan MULAI untuk membuka panel kontrol.")
DESKRIPSI_PENDEK = "Panel kontrol AutoPost Bot: posting Threads otomatis + link affiliate, dipantau 24 jam."


def setup_profile():
    """Pasang tombol Menu, daftar perintah, dan deskripsi bot (sekali saat server menyala)."""
    try:
        _api("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])
        _api("setChatMenuButton", menu_button={"type": "commands"})
        _api("setMyDescription", description=DESKRIPSI)
        _api("setMyShortDescription", short_description=DESKRIPSI_PENDEK)
    except Exception as e:
        db.log_error("Telegram profil", e)


LAST_POLL = [0]  # waktu terakhir berhasil cek pesan Telegram
_state = {}  # chat_id -> {"step": ..., "data": ...} untuk alur tanya-jawab


# ---------- koneksi Telegram ----------
def _api(method, **params):
    for k, v in list(params.items()):
        if isinstance(v, (dict, list)):
            params[k] = json.dumps(v)
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(f"{API}/{method}", data=data, timeout=70) as r:
        return json.loads(r.read().decode())


def send(chat_id, text, markup=None):
    try:
        params = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "Markdown",
                  "disable_web_page_preview": "true", "reply_markup": markup or MAIN_MENU}
        try:
            _api("sendMessage", **params)
        except urllib.error.HTTPError:  # teks berisi karakter yang bikin Markdown error
            params.pop("parse_mode")
            _api("sendMessage", **params)
    except Exception as e:
        db.log_error("Telegram kirim", e)


def edit(chat_id, msg_id, text, markup=None):
    try:
        _api("editMessageText", chat_id=chat_id, message_id=msg_id, text=text[:4000],
             disable_web_page_preview="true", reply_markup=markup or {"inline_keyboard": []})
    except Exception:
        send(chat_id, text, markup)


def notify(text):
    for cid in config.TELEGRAM_ADMIN_IDS:
        send(cid, text)


# ---------- helper tampilan ----------
def _fmt_time(ts):
    return datetime.fromtimestamp(ts, worker.WIB).strftime("%d/%m %H:%M") if ts else "-"


def _akun_buttons(prefix, add_all=False, show_status=False):
    rows = []
    for a in db.list_accounts():
        icon = ("🟢 " if a["aktif"] else "⚪ ") if show_status else ""
        rows.append([{"text": f"{icon}{a['nama']} (@{a['username']})", "callback_data": f"{prefix}:{a['id']}"}])
    if add_all and rows:
        rows.append([{"text": "🌐 Semua akun", "callback_data": f"{prefix}:all"}])
    rows.append([{"text": "❌ Tutup", "callback_data": "close"}])
    return {"inline_keyboard": rows}


def _app_button():
    return {"inline_keyboard": [[{"text": "📱 Buka Dashboard", "web_app": {"url": config.DASHBOARD_URL}}]]}


def _welcome(chat_id):
    akun = db.list_accounts()
    aktif = sum(1 for a in akun if a["aktif"])
    bug = workers.status_list("pekerja")
    aman = sum(1 for w in bug if w["ok"])
    masalah = sum(1 for w in bug if w["ok"] is False)
    post24 = sum(db.count_posts_today(a["id"]) for a in akun)
    garis = "━━━━━━━━━━━━━━━━"
    teks = (f"👋 Selamat datang di *AutoPost Bot*\n{garis}\n"
            f"{'⏸ Posting dijeda' if db.is_paused() else '▶️ Bot berjalan normal'}\n"
            f"👤 Akun aktif: {aktif}/{len(akun)}\n"
            f"📝 Posting 24 jam: {post24}\n"
            f"🐞 Pekerja: {aman}/{len(bug)} aman" + (f" · ⚠️ {masalah} masalah" if masalah else "") +
            f"\n{garis}\nPilih tombol di bawah, atau tekan *☰ Menu* di kiri kolom ketik.")
    send(chat_id, teks)  # kirim keyboard utama
    if config.DASHBOARD_URL:
        send(chat_id, "📱 Atur akun, jadwal & link lebih lengkap di dashboard:", _app_button())


INTERVAL_PILIHAN = [(15, "15m"), (30, "30m"), (60, "1j"), (90, "1,5j"), (120, "2j"), (180, "3j"),
                    (240, "4j"), (360, "6j"), (480, "8j"), (720, "12j"), (1440, "24j")]
JAM_PILIHAN = [("6-23", "06–23"), ("7-22", "07–22"), ("8-21", "08–21"), ("0-0", "24 jam"), ("18-2", "18–02")]


def _durasi(menit):
    return f"{menit} menit" if menit < 60 else (f"{menit / 60:g} jam".replace(".", ","))


def _cfg_view(target):
    """Panel pengaturan satu akun (target = id) atau semua akun (target = 'all')."""
    if target == "all":
        akun = db.list_accounts()
        ref = akun[0] if akun else None
        judul = f"🌐 Semua akun ({len(akun)})"
        info = "Pilihan di bawah akan diterapkan ke SEMUA akun sekaligus."
    else:
        ref = db.get_account(int(target))
        if not ref:
            return "Akun tidak ditemukan.", {"inline_keyboard": []}
        judul = f"👤 {ref['nama']} (@{ref['username']})"
        per_hari = (24 if ref["jam_mulai"] == ref["jam_selesai"] else (ref["jam_selesai"] - ref["jam_mulai"]) % 24) * 60 // max(10, ref["interval_menit"])
        info = (f"{'🟢 Aktif' if ref['aktif'] else '⚪ Mati'}\n"
                f"⏰ Posting tiap: {_durasi(ref['interval_menit'])} (±{min(per_hari, settings.get('max_post_per_hari'))} post/hari)\n"
                f"🕘 Jam aktif: {'24 jam' if ref['jam_mulai'] == ref['jam_selesai'] else f'{ref['jam_mulai']:02d}–{ref['jam_selesai']:02d}'} WIB\n"
                f"⏭ Posting berikutnya: {_fmt_time(ref['next_post_at'])}\n"
                f"🔥 Ikut tren: {'ON' if ref.get('ikut_tren', 1) else 'OFF'} · 🛒 Komentar affiliate: {'ON' if ref['reply_affiliate'] else 'OFF'}")
    cur = ref["interval_menit"] if ref and target != "all" else None
    curjam = f"{ref['jam_mulai']}-{ref['jam_selesai']}" if ref and target != "all" else None
    tick = lambda on, t: ("✅ " if on else "") + t
    kb = [[{"text": "⏰ POSTING SETIAP", "callback_data": "noop"}]]
    row = []
    for m, t in INTERVAL_PILIHAN:
        row.append({"text": tick(cur == m, t), "callback_data": f"set:{target}:int:{m}"})
        if len(row) == 4:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    kb.append([{"text": "🕘 JAM AKTIF (WIB)", "callback_data": "noop"}])
    kb.append([{"text": tick(curjam == v, t), "callback_data": f"set:{target}:jam:{v}"} for v, t in JAM_PILIHAN[:3]])
    kb.append([{"text": tick(curjam == v, t), "callback_data": f"set:{target}:jam:{v}"} for v, t in JAM_PILIHAN[3:]])
    if target != "all":
        kb.append([{"text": ("⚪ Matikan akun" if ref["aktif"] else "🟢 Nyalakan akun"), "callback_data": f"set:{target}:aktif:{0 if ref['aktif'] else 1}"}])
        kb.append([{"text": f"🔥 Tren: {'ON' if ref.get('ikut_tren', 1) else 'OFF'}", "callback_data": f"set:{target}:tren:{0 if ref.get('ikut_tren', 1) else 1}"},
                   {"text": f"🛒 Komentar: {'ON' if ref['reply_affiliate'] else 'OFF'}", "callback_data": f"set:{target}:kom:{0 if ref['reply_affiliate'] else 1}"}])
    kb.append([{"text": "⬅️ Pilih akun lain", "callback_data": "cfglist"}, {"text": "❌ Tutup", "callback_data": "close"}])
    return f"⚙️ Pengaturan\n{judul}\n\n{info}", {"inline_keyboard": kb}


def _status_text():
    head = "⏸ *SEMUA POSTING DIJEDA*" if db.is_paused() else "▶️ *Bot berjalan normal*"
    rows = []
    for a in db.list_accounts():
        st = "🟢" if a["aktif"] else "⚪"
        rows.append(f"{st} *{a['nama']}* (@{a['username']})\n"
                    f"     📝 hari ini: {db.count_posts_today(a['id'])} post · ⏰ berikutnya: {_fmt_time(a['next_post_at'])}")
    if not rows:
        return head + "\n\n📭 Belum ada akun. Tambahkan lewat dashboard web."
    return head + "\n\n" + "\n\n".join(rows)


def _links_view():
    rows = db.list_links()
    names = {a["id"]: a["nama"] for a in db.list_accounts()}
    if rows:
        text = "🛒 *Link Affiliate*\n\n" + "\n".join(
            f"{i + 1}. {'🛍️ ' if l.get('sumber') == 'shopee' else ''}{l['nama'][:50]}{'' if l['aktif'] else ' (nonaktif)'} · "
            f"{'🌐 semua akun' if l['account_id'] is None else '👤 ' + names.get(l['account_id'], '?')}"
            + (f" · terjual {l['sales']} · komisi {l['komisi']:g}%" if l.get('sumber') == 'shopee' else "")
            + f" · dipakai {l['dipakai']}x" for i, l in enumerate(rows[:30]))
    else:
        text = "🛒 *Link Affiliate*\n\n📭 Belum ada link. Tekan ➕ untuk menambah."
    kb = [[{"text": f"🗑 Hapus {i + 1}. {l['nama'][:25]}", "callback_data": f"dellink:{l['id']}"}] for i, l in enumerate(rows[:15])]
    kb.insert(0, [{"text": "➕ Tambah link", "callback_data": "addlink"},
                  {"text": "🛍️ Cari produk laris Shopee", "callback_data": "shopee"}])
    kb.append([{"text": "❌ Tutup", "callback_data": "close"}])
    return text, {"inline_keyboard": kb}


def _workers_view():
    dot = lambda w: "⏳" if w["running"] else ("🟢" if w["ok"] else ("🔴" if w["ok"] is False else "⚪"))
    mesin = workers.status_list("mesin")
    bug = workers.status_list("pekerja")
    lines = ["⚙️ MESIN OTOMATIS"] + [f"{dot(w)} {w['emoji']} {w['nama']}: {w['msg'][:90]}" for w in mesin]
    lines += ["", f"🐞 10 PEKERJA PEMANTAU BUG · {sum(1 for w in bug if w['ok'])}/{len(bug)} aman"]
    for w in bug:
        lines.append(f"{dot(w)} {w['emoji']} *{w['nama']}* · {w['jadwal']}\n     {w['msg'][:160]}\n     🕐 {_fmt_time(w['last'])}")
    kb = [[{"text": f"▶️ {w['emoji']} {w['nama']}", "callback_data": f"wrun:{w['key']}"}] for w in bug]
    kb.append([{"text": "🔄 Segarkan", "callback_data": "wlist"}, {"text": "❌ Tutup", "callback_data": "close"}])
    head = "👷 *Pekerja & Mesin*\n🟢 aman · 🔴 ada masalah · ⏳ sedang cek · ⚪ belum jalan\n▶️ = cek sekarang\n\n"
    return head + "\n".join(lines), {"inline_keyboard": kb}


LAPORAN_INFO = ("📋 Laporan untuk Claude\n\n"
                "Bot akan menyusun laporan lengkap kondisi bot (akun, pekerja, error, keamanan, dll) dalam file laporan.txt.\n\n"
                "Cara pakai:\n1️⃣ Tekan tombol di bawah\n2️⃣ Buka file laporan.txt yang dikirim bot → Salin semua\n"
                "3️⃣ Tempel ke chat Claude → Claude menjelaskan masalah & cara memperbaikinya\n\n"
                "Gratis, tidak memakai API key. Token & API key tidak ikut ditulis di laporan.")


def send_document(chat_id, filename, content, caption=""):
    boundary = "----autopost" + str(int(time.time() * 1000))
    parts = []
    for k, v in (("chat_id", chat_id), ("caption", caption)):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: text/plain; charset=utf-8\r\n\r\n".encode() + content.encode() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{API}/sendDocument", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        urllib.request.urlopen(req, timeout=60).close()
    except Exception as e:
        db.log_error("Telegram kirim file", e)
        send(chat_id, content[:3900])


def send_report(text):
    name = f"laporan-{datetime.now(worker.WIB):%Y%m%d-%H%M}.txt"
    for cid in config.TELEGRAM_ADMIN_IDS:
        send_document(cid, name, text, "📋 Laporan siap! Buka file → Salin semua → tempel ke chat Claude.")


def _log_text():
    rows = db.recent_posts(10)
    if not rows:
        return "📜 Belum ada posting."
    return "📜 *10 Posting Terakhir*\n\n" + "\n".join(
        f"{'✅' if p['status'] == 'ok' else ('🛡️' if p['status'] == 'skip' else '❌')} {_fmt_time(p['created_at'])} · {p['akun']}\n"
        f"     {p['judul'][:70]}{' 🛒' if p['reply_id'] not in ('', 'gagal', None) else ''}" for p in rows)


# ---------- pesan teks ----------
def handle_text(chat_id, text):
    text = text.strip()
    st = _state.get(chat_id)

    # sedang menunggu input link affiliate
    if st and st["step"] == "link_input" and not text.startswith("/") and text not in sum(MAIN_MENU["keyboard"], []):
        if "|" not in text:
            return send(chat_id, "⚠️ Formatnya belum pas.\nContoh:\n`Earbuds TWS Bass | https://s.shopee.co.id/abc`\n\nAtau tekan ❌ Batal.",
                        {"inline_keyboard": [[{"text": "❌ Batal", "callback_data": "cancel"}]]})
        nama, url = [x.strip() for x in text.split("|", 1)]
        if not url.startswith("http"):
            return send(chat_id, "⚠️ Link harus diawali https://  Coba kirim lagi.")
        db.add_link(nama, url, st["data"])
        _state.pop(chat_id, None)
        send(chat_id, f"✅ Link *{nama}* berhasil ditambahkan! 🎉")
        t, kb = _links_view()
        return send(chat_id, t, kb)

    _state.pop(chat_id, None)
    cmd = text.split()[0].split("@")[0].lower()
    arg = text.split(maxsplit=1)[1].strip() if len(text.split()) > 1 else ""

    if cmd in ("/start", "/menu"):
        return _welcome(chat_id)
    if cmd in ("/help", "/bantuan") or text == B_HELP:
        return send(chat_id, HELP)
    if cmd == "/undang":
        if not config.DASHBOARD_URL:
            return send(chat_id, "⚠️ Alamat dashboard belum diketahui. Isi variabel DASHBOARD_URL di Railway.")
        import hashlib, hmac
        kode = hmac.new(config.SECRET_KEY.encode(), b"undang-teman", hashlib.sha256).hexdigest()[:12]
        return send(chat_id, "👥 Link undangan teman (kirim ke teman, mereka cukup login Threads lalu Izinkan):\n\n"
                    + config.DASHBOARD_URL.rstrip("/") + "/undang/" + kode
                    + "\n\nAkun teman harus sudah jadi Penguji Threads di app Meta.")
    if cmd == "/app":
        if not config.DASHBOARD_URL:
            return send(chat_id, "⚠️ Alamat dashboard belum diketahui. Isi variabel DASHBOARD_URL di Railway.")
        return send(chat_id, "📱 Buka dashboard AutoPost langsung di Telegram:", _app_button())
    if text == B_STATUS or cmd == "/status":
        return send(chat_id, _status_text())
    if text == B_POST or cmd == "/post":
        if arg.isdigit() and db.get_account(int(arg)):
            worker.post_now_async(int(arg))
            return send(chat_id, "⏳ Sedang memposting... hasilnya dikirim sebentar lagi.")
        if not db.list_accounts():
            return send(chat_id, "📭 Belum ada akun. Tambahkan lewat dashboard web.")
        return send(chat_id, "🚀 Pilih akun yang mau posting sekarang:", _akun_buttons("post", add_all=True))
    if text == B_NEWS or cmd == "/berita":
        return send(chat_id, "📰 Mau intip berita untuk akun mana?", _akun_buttons("news"))
    if text == B_LOG or cmd == "/log":
        return send(chat_id, _log_text())
    if text == B_LINK or cmd == "/links":
        t, kb = _links_view()
        return send(chat_id, t, kb)
    if text == B_WORKERS or cmd == "/pekerja":
        t, kb = _workers_view()
        return send(chat_id, t, kb)
    if text == B_REPORT or cmd == "/laporan":
        return send(chat_id, LAPORAN_INFO, {"inline_keyboard": [
            [{"text": "📋 Buat laporan sekarang", "callback_data": "laporan"}],
            [{"text": "❌ Tutup", "callback_data": "close"}]]})
    if text == B_AKUN or cmd in ("/akun", "/pengaturan"):
        if not db.list_accounts():
            return send(chat_id, "📭 Belum ada akun. Tambahkan lewat dashboard (/app).")
        return send(chat_id, "⚙️ *Pengaturan*\nPilih akun yang mau diatur:", _akun_buttons("cfg", add_all=True, show_status=True))
    if text == B_PAUSE or cmd in ("/pause", "/jeda"):
        db.set_setting("paused", 1)
        return send(chat_id, "⏸ Semua posting *dijeda*.\nTekan ▶️ Lanjutkan untuk mulai lagi.")
    if text == B_RESUME or cmd in ("/resume", "/lanjut"):
        db.set_setting("paused", 0)
        return send(chat_id, "▶️ Posting *dilanjutkan*! Bot kembali bekerja 💪")
    return send(chat_id, "🤔 Aku belum paham. Pakai tombol di bawah ya 👇")


# ---------- tombol inline ----------
def handle_callback(cq):
    chat_id = str(cq["message"]["chat"]["id"])
    msg_id = cq["message"]["message_id"]
    data = cq.get("data", "")
    action, _, val = data.partition(":")
    toast = ""

    if action == "close":
        edit(chat_id, msg_id, "👌 Ditutup.")
    elif action == "cancel":
        _state.pop(chat_id, None)
        edit(chat_id, msg_id, "❌ Dibatalkan.")
    elif action == "post":
        ids = [a["id"] for a in db.list_accounts() if a["aktif"]] if val == "all" else [int(val)]
        for i in ids:
            worker.post_now_async(i)
        edit(chat_id, msg_id, f"⏳ Memposting untuk {len(ids)} akun... hasilnya dikirim sebentar lagi 🚀")
    elif action == "news":
        acc = db.get_account(int(val))
        try:
            items = news.fetch(acc["keyword"], limit=5)
            body = "\n\n".join(f"{i + 1}️⃣ {x['title']}\n     🗞 {x['source']}" for i, x in enumerate(items)) or "📭 Tidak ada berita."
        except Exception as e:
            body = f"⚠️ Gagal ambil berita: {e}"
        edit(chat_id, msg_id, f"📰 Berita untuk {acc['nama']}:\n\n{body}",
             {"inline_keyboard": [[{"text": "🚀 Posting sekarang", "callback_data": f"post:{acc['id']}"}],
                                  [{"text": "❌ Tutup", "callback_data": "close"}]]})
    elif action == "noop":
        pass
    elif action == "cfglist":
        edit(chat_id, msg_id, "⚙️ Pengaturan\nPilih akun yang mau diatur:", _akun_buttons("cfg", add_all=True, show_status=True))
    elif action == "cfg":
        t, kb = _cfg_view(val)
        edit(chat_id, msg_id, t, kb)
    elif action == "set":
        target, field, v = val.split(":", 2)
        ids = [a["id"] for a in db.list_accounts()] if target == "all" else [int(target)]
        for i in ids:
            if field == "int":
                db.set_interval(i, int(v))
            elif field == "jam":
                m, sel = (int(x) for x in v.split("-"))
                db.update_account(i, jam_mulai=m, jam_selesai=sel)
            elif field == "aktif":
                db.update_account(i, aktif=int(v))
            elif field == "tren":
                db.update_account(i, ikut_tren=int(v))
            elif field == "kom":
                db.update_account(i, reply_affiliate=int(v))
        label = {"int": f"⏰ Posting tiap {_durasi(int(v))}" if field == "int" else "", "jam": "🕘 Jam aktif diubah",
                 "aktif": "🟢 Akun dinyalakan" if v == "1" else "⚪ Akun dimatikan",
                 "tren": "🔥 Tren " + ("ON" if v == "1" else "OFF"), "kom": "🛒 Komentar " + ("ON" if v == "1" else "OFF")}[field]
        toast = label + (f" ({len(ids)} akun)" if target == "all" else "")
        t, kb = _cfg_view(target)
        edit(chat_id, msg_id, t, kb)
    elif action == "toggle":
        acc = db.get_account(int(val))
        db.update_account(acc["id"], aktif=0 if acc["aktif"] else 1)
        toast = f"{acc['nama']} {'dimatikan ⚪' if acc['aktif'] else 'dinyalakan 🟢'}"
        edit(chat_id, msg_id, "⚙️ Tekan akun untuk menyalakan 🟢 / mematikan ⚪:", _akun_buttons("toggle", show_status=True))
    elif action == "addlink":
        kb = _akun_buttons("linkto", add_all=True)
        if len(kb["inline_keyboard"]) == 1:  # belum ada akun -> langsung untuk semua
            kb = {"inline_keyboard": [[{"text": "🌐 Semua akun", "callback_data": "linkto:all"}]]}
        edit(chat_id, msg_id, "🛒 Link ini dipakai di akun mana?", kb)
    elif action == "linkto":
        _state[chat_id] = {"step": "link_input", "data": None if val == "all" else int(val)}
        edit(chat_id, msg_id, "✍️ Kirim nama produk dan link dengan format:\n\n"
                              "Nama Produk | https://link-affiliate\n\n"
                              "Contoh:\nEarbuds TWS Bass | https://s.shopee.co.id/abc",
             {"inline_keyboard": [[{"text": "❌ Batal", "callback_data": "cancel"}]]})
    elif action == "wlist":
        t, kb = _workers_view()
        edit(chat_id, msg_id, t.replace("*", ""), kb)
    elif action == "wrun":
        j = workers.JOBS.get(val)
        toast = f"▶️ {j['nama']} mulai mengecek" if workers.run(val, manual=True) else "⏳ Pekerja ini sedang mengecek"
        t, kb = _workers_view()
        edit(chat_id, msg_id, t.replace("*", ""), kb)
    elif action == "laporan":
        threading.Thread(target=workers.kirim_laporan, daemon=True).start()
        edit(chat_id, msg_id, "📋 Menyusun laporan... file dikirim sebentar lagi.")
    elif action == "shopee":
        if not shopee.available():
            toast = "Isi SHOPEE_APP_ID & SHOPEE_APP_SECRET dulu"
            send(chat_id, "🛍️ Fitur produk laris Shopee butuh API Shopee Affiliate.\n\nIsi di Railway → Variables:\n"
                          "• SHOPEE_APP_ID\n• SHOPEE_APP_SECRET\n\n(dari affiliate.shopee.co.id → Open API)")
        else:
            workers.run("shopee", manual=True)
            toast = "🛍️ Mencari produk laris…"
            edit(chat_id, msg_id, "🛍️ Mencari produk laris Shopee sesuai topik tiap akun… hasilnya dikirim sebentar lagi.")
    elif action == "dellink":
        db.delete_link(int(val))
        toast = "🗑 Link dihapus"
        t, kb = _links_view()
        edit(chat_id, msg_id, t.replace("*", ""), kb)

    try:
        _api("answerCallbackQuery", callback_query_id=cq["id"], text=toast)
    except Exception:
        pass


# ---------- loop utama ----------
def loop():
    offset = 0
    while True:
        try:
            res = _api("getUpdates", offset=offset, timeout=50, allowed_updates=["message", "callback_query"])
            LAST_POLL[0] = time.time()
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                cq = upd.get("callback_query")
                msg = upd.get("message") or {}
                chat_id = str((cq["message"]["chat"] if cq else msg.get("chat", {})).get("id", ""))
                if not chat_id:
                    continue
                if chat_id not in config.TELEGRAM_ADMIN_IDS:
                    send(chat_id, f"⛔ Kamu bukan admin.\n🆔 ID Telegram kamu: {chat_id}\n"
                                  f"(Pemilik bot: isi ID ini ke variabel TELEGRAM_ADMIN_ID)", {"remove_keyboard": True})
                    continue
                try:
                    if cq:
                        handle_callback(cq)
                    elif msg.get("text"):
                        handle_text(chat_id, msg["text"])
                except Exception as e:
                    db.log_error("Telegram perintah", e)
                    send(chat_id, f"⚠️ Error: {e}")
        except Exception as e:
            db.log_error("Telegram", e)
            time.sleep(5)


def start():
    if not config.TELEGRAM_TOKEN:
        print("TELEGRAM_TOKEN kosong, bot Telegram tidak dijalankan.", flush=True)
        return
    worker.notify = notify
    worker.send_report = send_report
    threading.Thread(target=setup_profile, daemon=True).start()
    threading.Thread(target=loop, daemon=True, name="telegram").start()
