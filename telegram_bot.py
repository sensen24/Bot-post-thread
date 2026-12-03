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
import worker

API = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}"

# ---------- tombol menu utama (selalu tampil di bawah) ----------
B_STATUS, B_POST, B_NEWS, B_LOG = "📊 Status", "🚀 Posting Sekarang", "📰 Intip Berita", "📜 Riwayat"
B_LINK, B_AKUN, B_PAUSE, B_RESUME, B_HELP = "🛒 Link Affiliate", "⚙️ Akun On/Off", "⏸ Jeda Semua", "▶️ Lanjutkan", "❓ Bantuan"

MAIN_MENU = {
    "keyboard": [
        [B_STATUS, B_POST],
        [B_NEWS, B_LOG],
        [B_LINK, B_AKUN],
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
{B_AKUN} – nyalakan / matikan akun
{B_PAUSE} / {B_RESUME} – hentikan / lanjutkan semua posting

➕ Tambah akun Threads lewat dashboard web."""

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
        print("Telegram send error:", e, flush=True)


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
            f"{i + 1}. {l['nama']} · {'🌐 semua akun' if l['account_id'] is None else '👤 ' + names.get(l['account_id'], '?')}"
            f" · dipakai {l['dipakai']}x" for i, l in enumerate(rows))
    else:
        text = "🛒 *Link Affiliate*\n\n📭 Belum ada link. Tekan ➕ untuk menambah."
    kb = [[{"text": f"🗑 Hapus {i + 1}. {l['nama'][:25]}", "callback_data": f"dellink:{l['id']}"}] for i, l in enumerate(rows[:15])]
    kb.insert(0, [{"text": "➕ Tambah link", "callback_data": "addlink"}])
    kb.append([{"text": "❌ Tutup", "callback_data": "close"}])
    return text, {"inline_keyboard": kb}


def _log_text():
    rows = db.recent_posts(10)
    if not rows:
        return "📜 Belum ada posting."
    return "📜 *10 Posting Terakhir*\n\n" + "\n".join(
        f"{'✅' if p['status'] == 'ok' else '❌'} {_fmt_time(p['created_at'])} · {p['akun']}\n"
        f"     {p['judul'][:70]}{' 🛒' if p['reply_id'] else ''}" for p in rows)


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

    if cmd in ("/start", "/help", "/menu") or text == B_HELP:
        return send(chat_id, HELP)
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
    if text == B_AKUN:
        return send(chat_id, "⚙️ Tekan akun untuk menyalakan 🟢 / mematikan ⚪:", _akun_buttons("toggle", show_status=True))
    if text == B_PAUSE or cmd == "/pause":
        db.set_setting("paused", 1)
        return send(chat_id, "⏸ Semua posting *dijeda*.\nTekan ▶️ Lanjutkan untuk mulai lagi.")
    if text == B_RESUME or cmd == "/resume":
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
                    send(chat_id, f"⚠️ Error: {e}")
        except Exception as e:
            print("Telegram error:", e, flush=True)
            time.sleep(5)


def start():
    if not config.TELEGRAM_TOKEN:
        print("TELEGRAM_TOKEN kosong, bot Telegram tidak dijalankan.", flush=True)
        return
    worker.notify = notify
    threading.Thread(target=loop, daemon=True, name="telegram").start()
