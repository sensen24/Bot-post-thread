"""Dashboard web + API (bisa dipasang di HP sebagai aplikasi / PWA)."""
import hashlib
import hmac
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ai
import config
import db
import news
import threads_api
import settings
import worker
import workers

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
TYPES = {".html": "text/html; charset=utf-8", ".json": "application/manifest+json",
         ".js": "application/javascript", ".svg": "image/svg+xml", ".png": "image/png"}
SESSION = hmac.new(config.SECRET_KEY.encode(), b"admin-session", hashlib.sha256).hexdigest()
_fails = {}  # anti tebak password


def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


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

    # ---------- routing ----------
    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            return self._static("index.html")
        if p in ("/manifest.json", "/sw.js", "/icon.svg", "/apple-touch-icon.png", "/icon-192.png", "/icon-512.png"):
            return self._static(p[1:])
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
                                    "ai_keys": {k: ai.available(k) for k in ai.PROVIDERS}})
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
