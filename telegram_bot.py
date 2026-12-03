"""Bot Telegram untuk mengontrol & memantau posting dari HP."""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

import config
import db
import news
import worker

API = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}"

HELP = """🤖 *Threads AutoPost*

/status – kondisi bot & semua akun
/post ID – posting sekarang untuk akun ID
/on ID · /off ID – nyalakan/matikan akun
/pause · /resume – hentikan/lanjutkan semua
/berita ID – intip 5 berita yang akan diposting
/link ID|all Nama Produk | https://link – tambah link affiliate
/links – daftar link affiliate
/hapuslink ID – hapus link
/log – 10 posting terakhir

Tambah akun & atur jadwal lewat dashboard web."""


def _api(method, **params):
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(f"{API}/{method}", data=data, timeout=70) as r:
        return json.loads(r.read().decode())


def send(chat_id, text):
    try:
        _api("sendMessage", chat_id=chat_id, text=text[:4000], disable_web_page_preview="true")
    except Exception as e:
        print("Telegram send error:", e, flush=True)


def notify(text):
    for cid in config.TELEGRAM_ADMIN_IDS:
        send(cid, text)


def _fmt_time(ts):
    return datetime.fromtimestamp(ts, worker.WIB).strftime("%d/%m %H:%M") if ts else "-"


def handle(chat_id, text):
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].split("@")[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("/start", "/help"):
        return HELP.replace("*", "")
    if cmd == "/status":
        lines = ["⏸ SEMUA DIJEDA" if db.is_paused() else "▶️ Bot berjalan", ""]
        for a in db.list_accounts():
            st = "🟢" if a["aktif"] else "⚪"
            lines.append(
                f"{st} {a['id']}. {a['nama']} (@{a['username']}) – hari ini {db.count_posts_today(a['id'])} post, "
                f"berikutnya {_fmt_time(a['next_post_at'])}"
            )
        return "\n".join(lines) if len(lines) > 2 else lines[0] + "\nBelum ada akun. Tambah lewat dashboard web."
    if cmd == "/pause":
        db.set_setting("paused", 1)
        return "⏸ Semua posting dijeda."
    if cmd == "/resume":
        db.set_setting("paused", 0)
        return "▶️ Posting dilanjutkan."
    if cmd in ("/on", "/off", "/post", "/berita"):
        if not arg.isdigit() or not db.get_account(int(arg)):
            return f"Format: {cmd} ID_AKUN (lihat /status)"
        acc_id = int(arg)
        if cmd == "/on":
            db.update_account(acc_id, aktif=1)
            return "🟢 Akun dinyalakan."
        if cmd == "/off":
            db.update_account(acc_id, aktif=0)
            return "⚪ Akun dimatikan."
        if cmd == "/post":
            worker.post_now_async(acc_id)
            return "⏳ Sedang memposting... hasilnya dikirim sebentar lagi."
        items = news.fetch(db.get_account(acc_id)["keyword"], limit=5)
        return "\n\n".join(f"• {i['title']} ({i['source']})" for i in items) or "Tidak ada berita."
    if cmd == "/link":
        try:
            target, rest = arg.split(maxsplit=1)
            nama, url = [x.strip() for x in rest.split("|", 1)]
            assert url.startswith("http")
            acc_id = None if target.lower() == "all" else int(target)
        except Exception:
            return "Format: /link 1 Nama Produk | https://link\natau /link all Nama Produk | https://link"
        db.add_link(nama, url, acc_id)
        return f"✅ Link '{nama}' ditambahkan."
    if cmd == "/links":
        rows = db.list_links()
        return "\n".join(
            f"{l['id']}. {l['nama']} [{'semua' if l['account_id'] is None else 'akun ' + str(l['account_id'])}] "
            f"dipakai {l['dipakai']}x" for l in rows
        ) or "Belum ada link affiliate."
    if cmd == "/hapuslink":
        if arg.isdigit():
            db.delete_link(int(arg))
            return "🗑 Link dihapus."
        return "Format: /hapuslink ID"
    if cmd == "/log":
        rows = db.recent_posts(10)
        return "\n".join(
            f"{'✅' if p['status'] == 'ok' else '❌'} {_fmt_time(p['created_at'])} {p['akun']}: {p['judul'][:60]}"
            for p in rows
        ) or "Belum ada posting."
    return "Perintah tidak dikenal. Ketik /help"


def loop():
    offset = 0
    while True:
        try:
            res = _api("getUpdates", offset=offset, timeout=50)
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = msg.get("text", "")
                if not chat_id or not text:
                    continue
                if chat_id not in config.TELEGRAM_ADMIN_IDS:
                    send(chat_id, f"⛔ Kamu bukan admin.\nID Telegram kamu: {chat_id}\n"
                                  f"(Pemilik bot: isi ID ini ke variabel TELEGRAM_ADMIN_ID)")
                    continue
                try:
                    reply = handle(chat_id, text)
                except Exception as e:
                    reply = f"Error: {e}"
                send(chat_id, reply)
        except Exception as e:
            print("Telegram error:", e, flush=True)
            time.sleep(5)


def start():
    if not config.TELEGRAM_TOKEN:
        print("TELEGRAM_TOKEN kosong, bot Telegram tidak dijalankan.", flush=True)
        return
    worker.notify = notify
    threading.Thread(target=loop, daemon=True, name="telegram").start()
