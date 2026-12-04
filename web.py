"""Dashboard web + API (bisa dipasang di HP sebagai aplikasi / PWA)."""
import hashlib
import hmac
import json
import os
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ai
import config
import db
import news
import threads_api
import settings
import shopee
import worker
import workers

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
TYPES = {".html": "text/html; charset=utf-8", ".json": "application/manifest+json",
         ".js": "application/javascript", ".svg": "image/svg+xml", ".png": "image/png"}
SESSION = hmac.new(config.SECRET_KEY.encode(), b"admin-session", hashlib.sha256).hexdigest()
# Kode link undangan teman (berubah kalau SECRET_KEY / ADMIN_PASSWORD diganti)
INVITE = hmac.new(config.SECRET_KEY.encode(), b"undang-teman", hashlib.sha256).hexdigest()[:12]

UNDANG_HTML = """<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>AutoPost Bot</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d0d14;color:#fff;
font-family:-apple-system,system-ui,sans-serif;padding:20px;box-sizing:border-box}
.c{max-width:420px;width:100%;background:linear-gradient(135deg,#6d4aff,#c05bd6);border-radius:24px;padding:28px}
h1{margin:0 0 8px;font-size:26px}p{opacity:.9;line-height:1.5}
a.b{display:block;text-align:center;background:#fff;color:#4b2bd1;font-weight:700;padding:16px;border-radius:14px;
text-decoration:none;margin-top:18px;font-size:17px}small{display:block;margin-top:14px;opacity:.8}</style></head>
<body><div class="c">__ISI__</div></body></html>"""

_fails = {}  # anti tebak password


def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _konten(v):
    v = str(v or "berita").lower()
    return v if v in ("berita", "cerita", "campur") else "berita"


def _tema(v):
    return ",".join(t for t in (x.strip().lower() for x in str(v or "").split(",")) if t in ai.TEMA_CERITA)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except Exception as e:  # catat error dashboard supaya ikut dibaca Claude
            db.log_error("Dashboard", e)

    # ---------- helper ----------
    def _send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(min(n, 100_000)).decode())
        except ValueError:
            return {}

    def _authed(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "session" and hmac.compare_digest(v, SESSION):
                return True
        return False

    def _static(self, name):
        path = os.path.join(STATIC, name)
        if not os.path.isfile(path):
            return self._send(404, {"error": "not found"})
        with open(path, "rb") as f:
            self._send(200, f.read(), TYPES.get(os.path.splitext(name)[1], "application/octet-stream"),
                       {"Cache-Control": "no-cache"})

    # ---------- Hubungkan Threads (OAuth) ----------
    def _redirect(self, url):
        self.send_response(302)
        self.send_header("Location", url)
        self.end_headers()

    def _redirect_uri(self):
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host", "")
        base = config.DASHBOARD_URL or f"https://{host}"
        return base.rstrip("/") + "/auth/threads/callback"

    def _state(self, ts, mode="a"):
        # mode a = dari dashboard admin, mode t = dari link undangan teman
        return f"{ts}.{mode}." + hmac.new(config.SECRET_KEY.encode(), f"oauth{ts}{mode}".encode(), hashlib.sha256).hexdigest()[:24]

    def _page(self, isi, code=200):
        self._send(code, UNDANG_HTML.replace("__ISI__", isi).encode(), "text/html; charset=utf-8")

    def _qs(self):
        return urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")

    def _oauth_start(self):
        teman = hmac.compare_digest((self._qs().get("k") or [""])[0], INVITE)
        if not teman and not self._authed():
            return self._redirect("/?oauth=login")
        if not (config.THREADS_APP_ID and config.THREADS_APP_SECRET):
            return self._page("<h1>Belum siap</h1><p>Pemilik bot belum mengaktifkan fitur ini.</p>") if teman \
                else self._redirect("/?oauth=nokey")
        state = self._state(int(time.time()), "t" if teman else "a")
        self._redirect(threads_api.oauth_url(config.THREADS_APP_ID, self._redirect_uri(), state))

    def _undang(self, key):
        if not hmac.compare_digest(key, INVITE):
            return self._page("<h1>Link tidak berlaku</h1><p>Minta link baru ke pemilik bot.</p>", 404)
        self._page(f"""<h1>🚀 AutoPost Bot</h1>
<p>Kamu diundang menghubungkan akun <b>Threads</b> ke AutoPost Bot. Setelah tersambung, akunmu otomatis
memposting berita terbaru.</p>
<p>1. Pastikan di browser ini kamu login Threads dengan akun yang mau disambungkan.<br>
2. Tekan tombol di bawah, lalu <b>Izinkan</b>.</p>
<a class="b" href="/auth/threads?k={INVITE}">🔗 Hubungkan akun Threads</a>
<small>Kamu bisa memutus akses kapan saja di Threads → Pengaturan → Akun → Izin situs web.</small>""")

    def _oauth_callback(self):
        qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        code, state = (qs.get("code") or [""])[0], (qs.get("state") or [""])[0]
        parts = state.split(".")
        ts, mode = parts[0], (parts[1] if len(parts) == 3 else "a")
        teman = mode == "t"
        if qs.get("error"):
            return self._page("<h1>Dibatalkan</h1><p>Akun tidak jadi disambungkan.</p>") if teman else self._redirect("/?oauth=batal")
        if not code or not ts.isdigit() or not hmac.compare_digest(state, self._state(int(ts), mode)) or time.time() - int(ts) > 1800:
            return self._page("<h1>Gagal</h1><p>Link kedaluwarsa. Buka lagi link undangannya.</p>") if teman \
                else self._redirect("/?oauth=gagal")
        try:
            token, _ = threads_api.oauth_exchange(config.THREADS_APP_ID, config.THREADS_APP_SECRET, self._redirect_uri(), code)
            me = threads_api.get_me(token)
        except threads_api.ThreadsError as e:
            db.log_error("Hubungkan Threads", e)
            if teman:
                return self._page("<h1>Gagal menyambung</h1><p>Akun Threads kamu mungkin belum terdaftar sebagai "
                                  "penguji. Hubungi pemilik bot.</p><small>" + urllib.parse.quote(str(e)[:150]) + "</small>")
            return self._redirect("/?oauth=gagal&msg=" + urllib.parse.quote(str(e)[:150]))
        ada = next((a for a in db.list_accounts() if a["user_id"] == me.get("id")), None)
        if ada:  # akun sudah ada -> cukup perbarui token
            db.update_account(ada["id"], token=token, username=me.get("username"), token_updated_at=int(time.time()), aktif=1)
        else:
            db.add_account(nama=me.get("username", "Akun Threads"), token=token, username=me.get("username"), user_id=me.get("id"))
        lewat = "link undangan teman" if teman else "dashboard"
        worker.notify(f"🔗 Akun @{me.get('username')} berhasil dihubungkan lewat {lewat} ✅")
        if teman:
            u = (me.get("username") or "").replace("<", "")
            return self._page(f"<h1>✅ Berhasil!</h1><p>Akun <b>@{u}</b> sudah tersambung ke AutoPost Bot. "
                              "Kamu boleh menutup halaman ini.</p>")
        self._redirect("/?oauth=ok&u=" + urllib.parse.quote(me.get("username", "")))

    # ---------- routing ----------
    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            return self._static("index.html")
        if p in ("/manifest.json", "/sw.js", "/icon.svg", "/apple-touch-icon.png", "/icon-192.png", "/icon-512.png"):
            return self._static(p[1:])
        if p == "/auth/threads":
            return self._oauth_start()
        if p == "/auth/threads/callback":
            return self._oauth_callback()
        if p.startswith("/undang/"):
            return self._undang(p.split("/")[2] if len(p.split("/")) > 2 else "")
        if p == "/health":
            return self._send(200, {"ok": True})
        if not self._authed():
            return self._send(401, {"error": "login dulu"})
        if p == "/api/state":
            return self._send(200, {
                "paused": db.is_paused(),
                "accounts": [dict(a, hari_ini=db.count_posts_today(a["id"])) for a in db.list_accounts()],
                "links": db.list_links(),
                "posts": db.recent_posts(30),
            })
        if p == "/api/laporan":
            try:
                return self._send(200, json.loads(db.get_setting("laporan_claude", "{}")))
            except ValueError:
                return self._send(200, {})
        if p == "/api/settings":
            return self._send(200, {"settings": settings.all_settings(), "server_since": int(db.START_TIME),
                                    "dashboard_url": config.DASHBOARD_URL, "website_url": config.WEBSITE_URL,
                                    "ai_keys": {k: ai.available(k) for k in ai.PROVIDERS},
                                    "shopee_key": shopee.available(),
                                    "oauth_ready": bool(config.THREADS_APP_ID and config.THREADS_APP_SECRET),
                                    "redirect_uri": self._redirect_uri(),
                                    "invite_url": self._redirect_uri().replace("/auth/threads/callback", "/undang/" + INVITE)})
        if p == "/api/shopee":
            qs = dict(x.split("=", 1) for x in (self.path.split("?", 1)[1] if "?" in self.path else "").split("&") if "=" in x)
            kw = urllib.parse.unquote_plus(qs.get("kw", ""))
            sort = shopee.SORT_KOMISI if qs.get("sort") == "komisi" else shopee.SORT_SALES
            try:
                return self._send(200, shopee.cari_produk(kw, sort, limit=20))
            except shopee.ShopeeError as e:
                return self._send(400, {"error": str(e)})
        if p == "/api/workers":
            return self._send(200, workers.status_list())
        if p.startswith("/api/news/"):
            acc = db.get_account(_int(p.rsplit("/", 1)[1], 0))
            if not acc:
                return self._send(404, {"error": "akun tidak ada"})
            try:
                return self._send(200, news.fetch(acc["keyword"], limit=8))
            except Exception as e:
                return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        p = self.path.split("?")[0]
        b = self._body()
        if p == "/api/login":
            ip = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0]
            fails = [t for t in _fails.get(ip, []) if t > time.time() - 900]
            if len(fails) >= 5:
                return self._send(429, {"error": "Terlalu banyak percobaan, tunggu 15 menit"})
            if hmac.compare_digest(str(b.get("password", "")), config.ADMIN_PASSWORD):
                _fails.pop(ip, None)
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self._send(200, {"ok": True}, headers={
                    "Set-Cookie": f"session={SESSION}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}"})
            _fails[ip] = fails + [time.time()]
            return self._send(401, {"error": "Password salah"})
        if not self._authed():
            return self._send(401, {"error": "login dulu"})

        if p == "/api/accounts":
            token = str(b.get("token", "")).strip()
            try:
                me = threads_api.get_me(token)
            except threads_api.ThreadsError as e:
                return self._send(400, {"error": f"Token tidak valid: {e}"})
            acc_id = db.add_account(
                nama=str(b.get("nama") or me.get("username")), token=token,
                username=me.get("username"), user_id=me.get("id"), keyword=str(b.get("keyword", "")),
                interval_menit=max(10, _int(b.get("interval_menit"), 120)),
                jam_mulai=_int(b.get("jam_mulai"), 6) % 24, jam_selesai=_int(b.get("jam_selesai"), 23) % 24,
            )
            db.update_account(acc_id, konten=_konten(b.get("konten")), tema_cerita=_tema(b.get("tema_cerita")))
            return self._send(200, {"ok": True, "id": acc_id, "username": me.get("username")})

        if p == "/api/accounts/bulk":
            ids = [a["id"] for a in db.list_accounts()]
            for i in ids:
                if "interval_menit" in b:
                    db.set_interval(i, _int(b["interval_menit"], 120))
                f = {k: _int(b[k], 0) for k in ("jam_mulai", "jam_selesai", "aktif", "ikut_tren", "reply_affiliate") if k in b}
                if f:
                    db.update_account(i, **f)
            return self._send(200, {"ok": True, "count": len(ids)})
        if p.startswith("/api/accounts/"):
            seg = p.split("/")  # ['', 'api', 'accounts', id, (aksi)]
            acc_id = _int(seg[3], 0)
            if not db.get_account(acc_id):
                return self._send(404, {"error": "akun tidak ada"})
            aksi = seg[4] if len(seg) > 4 else ""
            if aksi == "post":
                worker.post_now_async(acc_id)
                return self._send(200, {"ok": True, "msg": "Sedang memposting..."})
            if aksi == "delete":
                db.delete_account(acc_id)
                return self._send(200, {"ok": True})
            fields = {k: b[k] for k in db.AKUN_EDITABLE if k in b}
            if "token" in fields:
                if not fields["token"]:
                    fields.pop("token")
                else:
                    try:
                        me = threads_api.get_me(fields["token"])
                    except threads_api.ThreadsError as e:
                        return self._send(400, {"error": f"Token tidak valid: {e}"})
                    fields.update(username=me.get("username"), user_id=me.get("id"), token_updated_at=int(time.time()))
            for k in ("interval_menit", "jam_mulai", "jam_selesai", "aktif", "reply_affiliate", "ikut_tren"):
                if k in fields:
                    fields[k] = _int(fields[k], 0)
            if "konten" in fields:
                fields["konten"] = _konten(fields["konten"])
            if "tema_cerita" in fields:
                fields["tema_cerita"] = _tema(fields["tema_cerita"])
            if "interval_menit" in fields:
                db.set_interval(acc_id, fields.pop("interval_menit"))
            db.update_account(acc_id, **fields)
            return self._send(200, {"ok": True})

        if p == "/api/links":
            url = str(b.get("url", "")).strip()
            if not url.startswith("http") or not b.get("nama"):
                return self._send(400, {"error": "Isi nama produk dan link (https://...)"})
            acc = _int(b.get("account_id"), 0) or None
            db.add_link(str(b["nama"]).strip(), url, acc)
            return self._send(200, {"ok": True})
        if p.startswith("/api/links/") and p.endswith("/delete"):
            db.delete_link(_int(p.split("/")[3], 0))
            return self._send(200, {"ok": True})
        if p == "/api/laporan":
            teks = workers.buat_laporan()
            return self._send(200, {"time": int(time.time()), "text": teks})
        if p.startswith("/api/workers/") and p.endswith("/run"):
            key = p.split("/")[3]
            if key not in workers.JOBS or workers.JOBS[key]["kind"] != "pekerja":
                return self._send(404, {"error": "pekerja tidak ada"})
            started = workers.run(key, manual=True)
            return self._send(200, {"ok": True, "msg": "Mulai bekerja" if started else "Sedang bekerja"})
        if p == "/api/shopee/add":
            it = b.get("item") or {}
            if not it.get("offer_link"):
                return self._send(400, {"error": "Produk tidak punya link affiliate"})
            acc = _int(b.get("account_id"), 0) or None
            link = shopee.short_link(it["offer_link"], f"akun{acc or 0}")
            db.add_link(str(it.get("nama", "Produk Shopee"))[:80], link, acc, "shopee", str(it.get("item_id", "")),
                        _int(it.get("sales"), 0), float(it.get("komisi") or 0), str(it.get("harga", "")))
            return self._send(200, {"ok": True, "link": link})
        if p == "/api/shopee/run":
            started = workers.run("shopee", manual=True)
            return self._send(200, {"ok": True, "msg": "Mencari produk laris…" if started else "Sedang berjalan"})
        if p == "/api/settings":
            ubah = settings.set_many(b)
            return self._send(200, {"ok": True, "changed": ubah})
        if p == "/api/pause":
            db.set_setting("paused", 1 if b.get("paused") else 0)
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})


def serve():
    print(f"Dashboard web jalan di port {config.PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler).serve_forever()
