"""Koneksi ke Threads API resmi dari Meta (graph.threads.net)."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://graph.threads.net/v1.0"


class ThreadsError(Exception):
    pass


def _call(method, url, params):
    data = urllib.parse.urlencode(params)
    if method == "GET":
        req = urllib.request.Request(url + "?" + data)
    else:
        req = urllib.request.Request(url, data=data.encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")
        try:
            err = json.loads(body).get("error", {})
            msg = err.get("message", body)
            extra = err.get("error_user_msg") or err.get("error_user_title")
            if extra and extra not in msg:
                msg += f" — {extra}"
            if err.get("error_subcode"):
                msg += f" (kode {err.get('error_subcode')})"
        except (ValueError, AttributeError):
            msg = body
        raise ThreadsError(f"HTTP {e.code}: {msg}") from None
    except urllib.error.URLError as e:
        raise ThreadsError(f"Koneksi gagal: {e.reason}") from None


def get_me(token):
    """Cek token & ambil id + username akun."""
    return _call("GET", f"{BASE}/me", {"fields": "id,username", "access_token": token})


def publish_text(token, text, reply_to_id=None, link=None, quote_id=None):
    """Buat posting teks (atau balasan/komentar jika reply_to_id diisi). Return id posting.
    link = ditampilkan sebagai kartu preview (link_attachment), tidak memakan jatah 500 karakter."""
    params = {"media_type": "TEXT", "text": text[:500], "access_token": token}
    if reply_to_id:
        params["reply_to_id"] = reply_to_id
    if link:
        params["link_attachment"] = link
    if quote_id:
        params["quote_post_id"] = quote_id  # kutip posting orang lain (penulis asli tetap tampil)
    try:
        container = _call("POST", f"{BASE}/me/threads", params)
    except ThreadsError as e:
        if not link or "link" not in str(e).lower():
            raise
        # cadangan: taruh link di dalam teks kalau link_attachment ditolak
        params.pop("link_attachment")
        params["text"] = (text[:500 - len(link) - 2] + "\n" + link)
        container = _call("POST", f"{BASE}/me/threads", params)
    creation_id = container.get("id")
    if not creation_id:
        raise ThreadsError(f"Gagal membuat container: {container}")
    _tunggu_siap(token, creation_id)
    try:
        result = _call("POST", f"{BASE}/me/threads_publish", {"creation_id": creation_id, "access_token": token})
    except ThreadsError as e:
        # "Fatal" / error sementara dari Threads: tunggu sebentar lalu coba sekali lagi
        if "HTTP 5" not in str(e) and "fatal" not in str(e).lower() and "unknown" not in str(e).lower():
            raise
        time.sleep(15)
        result = _call("POST", f"{BASE}/me/threads_publish", {"creation_id": creation_id, "access_token": token})
    if not result.get("id"):
        raise ThreadsError(f"Gagal publish: {result}")
    return result["id"]


def _tunggu_siap(token, creation_id, batas=40):
    """Tunggu sampai container selesai diproses Threads (status FINISHED) sebelum dipublish."""
    time.sleep(3)
    mulai = time.time()
    while time.time() - mulai < batas:
        try:
            st = _call("GET", f"{BASE}/{creation_id}", {"fields": "status,error_message", "access_token": token})
        except ThreadsError:
            time.sleep(5)  # cek status gagal -> anggap masih diproses
            continue
        status = (st.get("status") or "").upper()
        if status in ("FINISHED", "PUBLISHED"):
            return
        if status in ("ERROR", "EXPIRED"):
            raise ThreadsError(f"Threads menolak posting ({status}): {st.get('error_message') or 'tanpa keterangan'}")
        time.sleep(4)


def refresh_token(token):
    """Perpanjang long-lived token (berlaku 60 hari). Return token baru."""
    r = _call(
        "GET",
        "https://graph.threads.net/refresh_access_token",
        {"grant_type": "th_refresh_token", "access_token": token},
    )
    return r.get("access_token", token)


def search(token, q, search_type="TOP"):
    """Cari posting publik Threads (butuh izin threads_keyword_search yang disetujui Meta).
    search_type: TOP = paling populer, RECENT = paling baru."""
    r = _call("GET", f"{BASE}/keyword_search", {
        "q": q, "search_type": search_type, "access_token": token,
        "fields": "id,text,media_type,permalink,timestamp,username,is_reply,is_quote_post"})
    return r.get("data", [])


# ---------- Login "Hubungkan Threads" (OAuth, tanpa salin token) ----------
SCOPES = "threads_basic,threads_content_publish,threads_manage_replies,threads_keyword_search"


def oauth_url(app_id, redirect_uri, state):
    return "https://threads.net/oauth/authorize?" + urllib.parse.urlencode({
        "client_id": app_id, "redirect_uri": redirect_uri, "scope": SCOPES,
        "response_type": "code", "state": state})


def oauth_exchange(app_id, app_secret, redirect_uri, code):
    """Tukar kode login -> token jangka panjang (60 hari). Return (token, user_id)."""
    code = code.split("#")[0]
    short = _call("POST", "https://graph.threads.net/oauth/access_token", {
        "client_id": app_id, "client_secret": app_secret, "grant_type": "authorization_code",
        "redirect_uri": redirect_uri, "code": code})
    if not short.get("access_token"):
        raise ThreadsError(f"Gagal menukar kode login: {short}")
    long = _call("GET", "https://graph.threads.net/access_token", {
        "grant_type": "th_exchange_token", "client_secret": app_secret, "access_token": short["access_token"]})
    return long.get("access_token") or short["access_token"], str(short.get("user_id", ""))
