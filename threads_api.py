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
            msg = json.loads(body).get("error", {}).get("message", body)
        except ValueError:
            msg = body
        raise ThreadsError(f"HTTP {e.code}: {msg}") from None
    except urllib.error.URLError as e:
        raise ThreadsError(f"Koneksi gagal: {e.reason}") from None


def get_me(token):
    """Cek token & ambil id + username akun."""
    return _call("GET", f"{BASE}/me", {"fields": "id,username", "access_token": token})


def publish_text(token, text, reply_to_id=None):
    """Buat posting teks (atau balasan/komentar jika reply_to_id diisi). Return id posting."""
    params = {"media_type": "TEXT", "text": text[:500], "access_token": token}
    if reply_to_id:
        params["reply_to_id"] = reply_to_id
    container = _call("POST", f"{BASE}/me/threads", params)
    creation_id = container.get("id")
    if not creation_id:
        raise ThreadsError(f"Gagal membuat container: {container}")
    time.sleep(5)  # beri waktu server Threads memproses
    result = _call("POST", f"{BASE}/me/threads_publish", {"creation_id": creation_id, "access_token": token})
    if not result.get("id"):
        raise ThreadsError(f"Gagal publish: {result}")
    return result["id"]


def refresh_token(token):
    """Perpanjang long-lived token (berlaku 60 hari). Return token baru."""
    r = _call(
        "GET",
        "https://graph.threads.net/refresh_access_token",
        {"grant_type": "th_refresh_token", "access_token": token},
    )
    return r.get("access_token", token)
