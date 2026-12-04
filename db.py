"""Database SQLite sederhana: akun, link affiliate, riwayat posting, pengaturan."""
import sqlite3
import threading
import time

import config

_lock = threading.Lock()
START_TIME = time.time()
ERRORS = []  # catatan error terakhir (di memori) untuk laporan Claude


def log_error(sumber, pesan):
    print(f"[{sumber}] {pesan}", flush=True)
    ERRORS.append((time.time(), sumber, str(pesan)[:300]))
    del ERRORS[:-40]


def _conn():
    c = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nama TEXT NOT NULL,
                username TEXT,
                user_id TEXT,
                token TEXT NOT NULL,
                token_updated_at INTEGER DEFAULT 0,
                keyword TEXT DEFAULT '',
                interval_menit INTEGER DEFAULT 120,
                jam_mulai INTEGER DEFAULT 6,
                jam_selesai INTEGER DEFAULT 23,
                aktif INTEGER DEFAULT 1,
                reply_affiliate INTEGER DEFAULT 1,
                next_post_at INTEGER DEFAULT 0,
                created_at INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER,          -- NULL = dipakai semua akun
                nama TEXT NOT NULL,
                url TEXT NOT NULL,
                aktif INTEGER DEFAULT 1,
                dipakai INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER,
                berita_url TEXT,
                judul TEXT,
                post_id TEXT,
                reply_id TEXT,
                status TEXT,
                error TEXT,
                created_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE INDEX IF NOT EXISTS idx_posts_url ON posts(berita_url);
            """
        )
        cols = {r[1] for r in c.execute("PRAGMA table_info(accounts)")}
        if "ikut_tren" not in cols:  # tambahan fitur Pemburu Tren
            c.execute("ALTER TABLE accounts ADD COLUMN ikut_tren INTEGER DEFAULT 1")
        if "konten" not in cols:  # tambahan fitur Cerita: 'berita' / 'cerita' / 'campur'
            c.execute("ALTER TABLE accounts ADD COLUMN konten TEXT DEFAULT 'berita'")
        if "tema_cerita" not in cols:
            c.execute("ALTER TABLE accounts ADD COLUMN tema_cerita TEXT DEFAULT ''")
        lcols = {r[1] for r in c.execute("PRAGMA table_info(links)")}
        for col, typ in (("sumber", "TEXT DEFAULT 'manual'"), ("item_id", "TEXT DEFAULT ''"), ("sales", "INTEGER DEFAULT 0"),
                         ("komisi", "REAL DEFAULT 0"), ("harga", "TEXT DEFAULT ''"), ("created_at", "INTEGER DEFAULT 0")):
            if col not in lcols:  # tambahan fitur Produk Laris Shopee
                c.execute(f"ALTER TABLE links ADD COLUMN {col} {typ}")


def q(sql, args=(), one=False):
    with _lock, _conn() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    return (rows[0] if rows else None) if one else rows


def run(sql, args=()):
    with _lock, _conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


# ---------- pengaturan ----------
def get_setting(key, default=None):
    r = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
    return r["value"] if r else default


def set_setting(key, value):
    run("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (key, str(value)))


def is_paused():
    return get_setting("paused", "0") == "1"


# ---------- akun ----------
AKUN_EDITABLE = ["nama", "keyword", "interval_menit", "jam_mulai", "jam_selesai", "aktif", "reply_affiliate", "token", "ikut_tren",
                 "konten", "tema_cerita"]


def list_accounts(with_token=False):
    rows = q("SELECT * FROM accounts ORDER BY id")
    if not with_token:
        for r in rows:
            r.pop("token", None)
    return rows


def get_account(acc_id):
    return q("SELECT * FROM accounts WHERE id=?", (acc_id,), one=True)


def add_account(nama, token, username, user_id, keyword="", interval_menit=120, jam_mulai=6, jam_selesai=23):
    now = int(time.time())
    return run(
        """INSERT INTO accounts(nama, token, username, user_id, keyword, interval_menit,
           jam_mulai, jam_selesai, token_updated_at, next_post_at, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (nama, token, username, user_id, keyword, interval_menit, jam_mulai, jam_selesai, now, now + 60, now),
    )


def update_account(acc_id, **fields):
    fields = {k: v for k, v in fields.items() if k in AKUN_EDITABLE + ["username", "user_id", "token_updated_at", "next_post_at"]}
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    run(f"UPDATE accounts SET {sets} WHERE id=?", (*fields.values(), acc_id))


def set_interval(acc_id, menit):
    """Ubah jarak posting. Kalau jadi lebih cepat, jadwal posting berikutnya ikut dimajukan."""
    menit = max(10, int(menit))
    acc = get_account(acc_id)
    if not acc:
        return
    nxt = min(acc["next_post_at"] or 0, int(time.time()) + menit * 60) if acc["next_post_at"] else int(time.time()) + 60
    update_account(acc_id, interval_menit=menit, next_post_at=nxt)


def delete_account(acc_id):
    run("DELETE FROM accounts WHERE id=?", (acc_id,))
    run("DELETE FROM links WHERE account_id=?", (acc_id,))


# ---------- link affiliate ----------
def list_links():
    return q("SELECT * FROM links ORDER BY id DESC")


def add_link(nama, url, account_id=None, sumber="manual", item_id="", sales=0, komisi=0, harga=""):
    return run("""INSERT INTO links(account_id, nama, url, sumber, item_id, sales, komisi, harga, created_at)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
               (account_id, nama, url, sumber, item_id, sales, komisi, harga, int(time.time())))


def shopee_item_ids(account_id):
    return {r["item_id"] for r in q("SELECT item_id FROM links WHERE sumber='shopee' AND (account_id=? OR account_id IS NULL)",
                                    (account_id,))}


def rapikan_shopee(account_id, maks):
    """Nonaktifkan link Shopee otomatis paling lama kalau jumlah link aktif akun ini melebihi batas."""
    rows = q("""SELECT id FROM links WHERE sumber='shopee' AND aktif=1 AND account_id=? ORDER BY created_at DESC, id DESC""", (account_id,))
    for r in rows[maks:]:
        run("UPDATE links SET aktif=0 WHERE id=?", (r["id"],))
    return max(0, len(rows) - maks)


def delete_link(link_id):
    run("DELETE FROM links WHERE id=?", (link_id,))


def pick_link(account_id):
    """Ambil link yang paling jarang dipakai: link khusus akun ini + link umum."""
    return q(
        """SELECT * FROM links WHERE aktif=1 AND (account_id=? OR account_id IS NULL)
           ORDER BY dipakai ASC, RANDOM() LIMIT 1""",
        (account_id,),
        one=True,
    )


def links_for(account_id):
    """Semua link aktif yang boleh dipakai akun ini (khusus akun + umum)."""
    return q("SELECT * FROM links WHERE aktif=1 AND (account_id=? OR account_id IS NULL) ORDER BY dipakai ASC", (account_id,))


def mark_link_used(link_id):
    run("UPDATE links SET dipakai = dipakai + 1 WHERE id=?", (link_id,))


# ---------- riwayat ----------
def add_post(account_id, berita_url, judul, post_id, reply_id, status, error=""):
    run(
        """INSERT INTO posts(account_id, berita_url, judul, post_id, reply_id, status, error, created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (account_id, berita_url, judul, post_id, reply_id, status, error, int(time.time())),
    )


def recent_posts(limit=30):
    return q(
        """SELECT p.*, a.nama AS akun FROM posts p LEFT JOIN accounts a ON a.id = p.account_id
           ORDER BY p.id DESC LIMIT ?""",
        (limit,),
    )


def posted_urls_since(seconds):
    """Semua berita yang sudah diposting (oleh akun mana pun) dalam rentang waktu ini."""
    since = int(time.time()) - seconds
    return {r["berita_url"] for r in q("SELECT berita_url FROM posts WHERE created_at > ? AND status IN ('ok','skip')", (since,))}


def posted_titles_since(seconds):
    """Judul berita yang sudah terposting (huruf kecil) — mencegah berita sama dengan link berbeda."""
    since = int(time.time()) - seconds
    return {(r["judul"] or "").lower() for r in q("SELECT judul FROM posts WHERE created_at > ? AND status='ok'", (since,))}


def recent_cerita(account_id, n=15):
    """Pembuka cerita terakhir akun ini (supaya AI tidak mengulang ide yang sama)."""
    return [r["judul"] for r in q("SELECT judul FROM posts WHERE account_id=? AND berita_url LIKE 'cerita:%' AND status='ok' "
                                  "ORDER BY id DESC LIMIT ?", (account_id, n))]


def last_post_kind(account_id):
    r = q("SELECT berita_url FROM posts WHERE account_id=? AND status='ok' AND berita_url NOT LIKE 'threads:%' "
          "ORDER BY id DESC LIMIT 1", (account_id,), one=True)
    return "cerita" if r and (r["berita_url"] or "").startswith("cerita:") else "berita"


def count_tren_today(account_id):
    since = int(time.time()) - 86400
    r = q("SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='ok' AND berita_url LIKE 'threads:%' AND created_at > ?",
          (account_id, since), one=True)
    return r["n"] if r else 0


def last_tren_at(account_id):
    r = q("SELECT MAX(created_at) t FROM posts WHERE account_id=? AND berita_url LIKE 'threads:%' AND status='ok'", (account_id,), one=True)
    return (r or {}).get("t") or 0


def count_posts_today(account_id):
    since = int(time.time()) - 86400
    r = q("SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='ok' AND created_at > ?", (account_id, since), one=True)
    return r["n"] if r else 0
